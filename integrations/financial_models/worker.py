"""Isolated inference/training adapters. JSON in/out; no ledger or broker imports."""
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
WEIGHTS=ROOT/".runtime/financial-model-weights"
VENDOR=ROOT/".runtime/vendor"
CATALOG=json.loads((Path(__file__).parent/"catalog.json").read_text(encoding="utf-8"))


def local_model(key):
    path=WEIGHTS/key
    receipt=json.loads((path/"download-manifest.json").read_text(encoding="utf-8"))
    if receipt["revision"]!=CATALOG["models"][key]["revision"]:raise ValueError("Unpinned model receipt")
    return str(path)


def load_source(path,name):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def finbert(packet):
    import torch
    from transformers import AutoTokenizer,AutoModelForSequenceClassification
    path=local_model("finbert")
    tokenizer=AutoTokenizer.from_pretrained(path,local_files_only=True)
    model=AutoModelForSequenceClassification.from_pretrained(path,local_files_only=True,use_safetensors=True).eval()
    texts=packet.get("texts",[])
    if not texts:return dict(status="NO_DATED_TEXT")
    encoded=tokenizer(texts,padding=True,truncation=True,max_length=256,return_tensors="pt")
    with torch.inference_mode():probability=model(**encoded).logits.softmax(-1).numpy()
    return dict(status="FINANCIAL_SENTIMENT_COMPUTED",language="ENGLISH_MODEL",predictions=[
        dict(text_sha256=hashlib.sha256(text.encode()).hexdigest(),label=model.config.id2label[int(row.argmax())],
            scores={model.config.id2label[i]:float(value) for i,value in enumerate(row)}) for text,row in zip(texts,probability)],
        interpretation="Clasifica tono del texto; no verifica hechos, causalidad ni rentabilidad esperada")


def finer(packet):
    import torch
    import numpy as np
    from transformers import AutoTokenizer,AutoModel
    path=local_model("finer")
    tokenizer=AutoTokenizer.from_pretrained(path,local_files_only=True)
    model=AutoModel.from_pretrained(path,local_files_only=True,use_safetensors=False).eval()
    texts=packet.get("texts",[])
    if not texts:return dict(status="NO_DATED_TEXT")
    shapes=set((VENDOR/"finer/data/shape_special_tokens.txt").read_text(encoding="utf-8").splitlines())
    normalized=[];numbers=[]
    for text in texts:
        findings=[]
        def replace(match):
            value=match.group();shape="["+re.sub(r"\d","X",value)+"]"
            findings.append(dict(start=match.start(),end=match.end(),value=value,shape=shape if shape in shapes else "[NUM]"))
            return findings[-1]["shape"]
        normalized.append(re.sub(r"(?<!\w)[+-]?\d[\d,]*(?:\.\d+)?",replace,text));numbers.append(findings)
    encoded=tokenizer(normalized,padding=True,truncation=True,max_length=256,return_tensors="pt")
    with torch.inference_mode():
        output=model(**encoded).last_hidden_state
        mask=encoded["attention_mask"].unsqueeze(-1)
        embeddings=(output*mask).sum(1)/mask.sum(1)
        embeddings=torch.nn.functional.normalize(embeddings,dim=1).numpy()
    return dict(status="SEC_BERT_ENCODED_NO_XBRL_HEAD",encoder="nlpaueb/sec-bert-shape",
        numeric_candidates=numbers,embedding_dimensions=int(embeddings.shape[1]),
        document_cosine_similarity=(embeddings@embeddings.T).tolist(),
        xbrl_tagging_ready=False,required="FiNER-139 supervised tagging head training/checkpoint",
        interpretation="Representación SEC-BERT y candidatos numéricos; no asigna etiquetas XBRL sin un clasificador entrenado")


def kronos(packet):
    import numpy as np
    import pandas as pd
    import torch
    sys.path.insert(0,str(VENDOR/"Kronos"))
    from model import Kronos,KronosTokenizer,KronosPredictor
    tokenizer=KronosTokenizer.from_pretrained(local_model("kronos_tokenizer"))
    model=Kronos.from_pretrained(local_model("kronos")).eval()
    predictor=KronosPredictor(model,tokenizer,device="cpu",max_context=256)
    forecasts={}
    for symbol,rows in packet.get("candles",{}).items():
        frame=pd.DataFrame(rows).tail(128)
        if len(frame)<64:continue
        timestamps=pd.Series(pd.to_datetime(frame.pop("at"),utc=True).dt.tz_localize(None).to_numpy())
        horizon=int(packet.get("horizon",5))
        future=pd.Series(pd.bdate_range(timestamps.iloc[-1]+pd.offsets.BDay(),periods=horizon))
        torch.manual_seed(37)
        predicted=predictor.predict(df=frame,x_timestamp=timestamps,y_timestamp=future,pred_len=horizon,
                                    T=1.,top_p=.9,sample_count=3,verbose=False)
        close=predicted["close"].to_numpy()
        if not np.isfinite(predicted.to_numpy()).all() or (close<=0).any():raise ValueError("Invalid Kronos output")
        forecasts[symbol]=dict(dates=[str(d.date()) for d in future],predicted_close=close.tolist(),
            implied_local_price_change=float(close[-1]/frame["close"].iloc[-1]-1),
            context_last_date=str(timestamps.iloc[-1].date()),context_observations=len(frame),sample_paths=3,
            calendar="WEEKDAY_APPROXIMATION_NOT_EXCHANGE_CALENDAR",return_basis="LOCAL_QUOTATION_PRICE_NOT_EUR_TOTAL_RETURN")
    return dict(status="KRONOS_FORECAST_COMPUTED" if forecasts else "OHLCV_HISTORY_REQUIRED",forecasts=forecasts,
                interpretation="Trayectorias generadas, sin cobertura calibrada; no constituyen un valor esperado aprobado")


def tsfm(packet):
    import numpy as np
    import torch
    from chronos import ChronosPipeline
    panel=packet.get("prices",{})
    symbols=list(panel)
    if not symbols:return dict(status="EUR_RETURN_HISTORY_REQUIRED")
    values=np.array([panel[s][-256:] for s in symbols],dtype=float)
    returns=values[:,1:]/values[:,:-1]-1
    horizon=int(packet.get("horizon",5))
    torch.manual_seed(37)
    chronos=ChronosPipeline.from_pretrained(local_model("chronos"),device_map="cpu",torch_dtype=torch.float32,
                                           local_files_only=True)
    with torch.inference_mode():paths=chronos.predict(torch.tensor(returns,dtype=torch.float32),prediction_length=horizon,num_samples=20).numpy()
    # The upstream loader first downloads a 500M model before replacing its
    # decoder. Reuse its exact 8M config/state-dict helpers and initialise the
    # inference shell without any unrelated model download.
    sys.path.insert(0,str(VENDOR/"TSFM_Finance"))
    from tsfm_finance.timesfm_loader import MODEL_CONFIGS,_load_state_dict,_finalize_model
    from timesfm import TimesFm,TimesFmHparams
    class LocalTimesFm(TimesFm):
        def load_from_checkpoint(self,checkpoint):
            # _finalize_model below strictly loads the pinned 8M state dict.
            pass
    small=MODEL_CONFIGS["8M"]
    wrapper=LocalTimesFm(hparams=TimesFmHparams(backend="cpu",context_len=256,horizon_len=horizon,
        num_layers=small["num_layers"],num_heads=small["num_heads"],model_dims=small["hidden_size"],per_core_batch_size=1),checkpoint=None)
    for key,value in small.items():setattr(wrapper._model_config,key,value)
    wrapper=_finalize_model(wrapper,wrapper._model_config,
        _load_state_dict(Path(local_model("timesfm"))/"model.safetensors"),torch.device("cpu"))
    with torch.inference_mode():point,quantiles=wrapper.forecast([r for r in returns],freq=[0]*len(symbols))
    cumulative=np.prod(1+np.clip(paths,-.99,None),axis=-1)-1
    if not np.isfinite(point).all() or not np.isfinite(cumulative).all():raise ValueError("Invalid TSFM output")
    return dict(status="TSFM_FORECAST_COMPUTED",return_basis=packet.get("return_basis","EUR_TOTAL_RESEARCH_RETURN"),forecasts={s:dict(
        chronos_sample_mean=float(cumulative[i].mean()),chronos_empirical_quantiles=np.quantile(cumulative[i],[.1,.5,.9]).tolist(),
        timesfm_cumulative_point=float(np.prod(1+np.maximum(-.99,point[i,:horizon]))-1),
        timesfm_daily_quantiles=np.asarray(quantiles[i,:horizon]).tolist()) for i,s in enumerate(symbols)},
        interpretation="Modelos fundacionales FinText; cuantiles generados sin calibración local ni aprobación operativa")


def qlib_model(packet):
    import numpy as np
    import pandas as pd
    import qlib
    from qlib.contrib.model.gbdt import LGBModel
    from qlib.data.dataset import DatasetH
    from qlib.data.dataset.handler import DataHandlerLP
    from qlib.data.dataset.loader import StaticDataLoader
    prices=packet.get("prices",{});dates=pd.to_datetime(packet.get("dates",[]))
    if len(dates)<300 or not prices:return dict(status="INSUFFICIENT_QLIB_HISTORY")
    horizon=5;frames=[]
    benchmark=pd.Series(packet["benchmark"],index=dates)
    reference=benchmark.shift(-horizon)/benchmark-1
    for symbol,raw in prices.items():
        close=pd.Series(raw,index=dates,dtype=float);r=close.pct_change()
        feature=pd.DataFrame({"momentum_5":close.pct_change(5),"momentum_21":close.pct_change(21),
            "momentum_63":close.pct_change(63),"volatility_21":r.rolling(21).std(),
            "volatility_63":r.rolling(63).std(),"mean_reversion":close/close.rolling(21).mean()-1,
            "downside_21":r.clip(upper=0).rolling(21).std(),"daily_return":r})
        label=(close.shift(-horizon)/close-1-reference).rename("active_return_5")
        frame=pd.concat({"feature":feature,"label":label.to_frame()},axis=1)
        frame["instrument"]=symbol;frame=frame.set_index("instrument",append=True)
        frame.index.names=["datetime","instrument"]
        frames.append(frame)
    frame=pd.concat(frames).sort_index()
    frame=frame.loc[frame["feature"].notna().all(axis=1)]
    observed=sorted(frame.index.get_level_values("datetime").unique())
    first=int(.60*len(observed));second=int(.80*len(observed))
    if first<90 or second-first<25:return dict(status="INSUFFICIENT_PURGED_QLIB_SPLIT")
    segments={"train":(observed[0],observed[first-horizon-1]),
              "valid":(observed[first],observed[second-horizon-1]),
              "test":(observed[second],observed[-horizon-1]),"latest":(observed[-1],observed[-1])}
    work=ROOT/".runtime/financial-model-workspace";work.mkdir(exist_ok=True)
    qlib.init(provider_uri=str(work/"data"),expression_cache=None,dataset_cache=None,
              exp_manager={"class":"MLflowExpManager","module_path":"qlib.workflow.expm","kwargs":
                  {"uri":(work/"mlruns").as_uri(),"default_exp_name":"financial-model-research"}})
    handler=DataHandlerLP(data_loader=StaticDataLoader(frame),infer_processors=[],learn_processors=[])
    dataset=DatasetH(handler=handler,segments=segments)
    model=LGBModel(num_boost_round=64,early_stopping_rounds=8,num_threads=1,num_leaves=7,
                   max_depth=3,min_data_in_leaf=30,learning_rate=.03,feature_fraction=.9,seed=37,verbosity=-1)
    model.fit(dataset,verbose_eval=False)
    prediction=model.predict(dataset,segment="test")
    actual=dataset.prepare("test",col_set="label").iloc[:,0].reindex(prediction.index)
    mask=actual.notna();mse=float(np.mean((prediction[mask]-actual[mask])**2));baseline=float(np.mean(actual[mask]**2))
    latest=model.predict(dataset,segment="latest")
    return dict(status="QLIB_RESEARCH_EVALUATED",runtime_version=qlib.__version__,horizon_sessions=horizon,
        observations=int(mask.sum()),outer_mse=mse,zero_active_baseline_mse=baseline,
        improved_over_baseline=mse<baseline,latest_active_return={str(index[1]):float(value) for index,value in latest.items()},
        segments={k:[str(v[0].date()),str(v[1].date())] for k,v in segments.items()},purge_sessions=horizon,
        feature_importance={str(k):float(v) for k,v in model.get_feature_importance().items()},
        model_artifact=model.model.model_to_string(),return_basis=packet.get("active_basis","EUR_ACTIVE_GROSS_RESEARCH_RETURN"),
        interpretation="Qlib y LightGBM reales con separación temporal y purga; diagnóstico sin aprobación de órdenes")


def fingpt(packet):
    import psutil
    texts=packet.get("texts",[])
    if not texts:return dict(status="NO_DATED_TEXT")
    if psutil.virtual_memory().available<6*1024**3:
        return dict(status="FINGPT_MEMORY_BUDGET",required_available_gib=6)
    import torch
    from transformers import AutoTokenizer,AutoModelForCausalLM
    from peft import PeftModel
    base=local_model("fingpt_base");adapter=local_model("fingpt")
    utility=load_source(VENDOR/"FinGPT/fingpt/FinGPT_Benchmark/utils.py","fingpt_prompt_utils")
    tokenizer=AutoTokenizer.from_pretrained(base,local_files_only=True)
    # Keep immutable FP16 base tensors file-backed. Avoid a 14 GB dtype conversion
    # and generating logits for the full 250880-word vocabulary at every position.
    from accelerate import init_empty_weights
    from transformers import AutoConfig
    from safetensors.torch import load_file
    with init_empty_weights():
        model=AutoModelForCausalLM.from_config(AutoConfig.from_pretrained(base,local_files_only=True))
    for shard in sorted(Path(base).glob("model-*.safetensors")):
        model.transformer.load_state_dict(load_file(str(shard)),strict=False,assign=True)
    model.tie_weights()
    if any(p.is_meta for p in model.parameters()):
        raise ValueError("Incomplete BLOOM shards")
    model=PeftModel.from_pretrained(model,adapter,local_files_only=True).eval()
    labels=["negative","neutral","positive"]
    tokens=[tokenizer.encode(prefix+word,add_special_tokens=False) for prefix in (""," ") for word in labels]
    if any(len(ids)!=1 for ids in tokens):
        raise ValueError("FinGPT answer tokenizer changed")
    prompts=[utility.get_prompt("default","What is the sentiment of this news? Please choose an answer from {negative/neutral/positive}.",text)
             for text in texts[:2]]
    encoded=tokenizer(prompts,return_tensors="pt",padding=True,truncation=True,max_length=160)
    with torch.inference_mode():
        bloom=model.get_base_model()
        hidden=bloom.transformer(**encoded,use_cache=False).last_hidden_state
        positions=torch.arange(hidden.shape[1]).expand_as(encoded["attention_mask"])
        last=positions.masked_fill(encoded["attention_mask"]==0,-1).max(dim=1).values
        final=hidden[torch.arange(len(prompts)),last].float()
        output=bloom.lm_head.weight[[ids[0] for ids in tokens]].float()
        scores=(final@output.T).softmax(-1).reshape(len(prompts),2,3).sum(1)
        if not torch.isfinite(scores).all():
            raise ValueError("Non-finite FinGPT scores")
    results=[dict(text_sha256=hashlib.sha256(text.encode()).hexdigest(),answer=labels[int(row.argmax())],
                  scores=dict(zip(labels,row.tolist())),classification_verified=True,
                  method="CONDITIONAL_LABEL_LOGITS_FP16") for text,row in zip(texts,scores)]
    return dict(status="FINGPT_INFERENCE_COMPUTED",predictions=results,
        interpretation="FinGPT LoRA sobre BLOOM-7b1; salida lingüística, sin verdad factual ni ventaja bursátil garantizadas")


ENGINES={"kronos":kronos,"finbert":finbert,"tsfm":tsfm,"qlib":qlib_model,"fingpt":fingpt,"finer":finer}


def main():
    started=time.monotonic();raw=sys.stdin.read(2_000_001)
    if len(raw)>2_000_000:raise ValueError("Input size budget")
    packet=json.loads(raw);engine=packet["engine"]
    if engine not in ENGINES:raise ValueError("Unsupported engine")
    try:
        with contextlib.redirect_stdout(sys.stderr):
            import torch
            torch.set_num_threads(1);torch.set_num_interop_threads(1)
            result=ENGINES[engine](packet)
    except Exception as exc:
        result=dict(status="MODEL_EXECUTION_UNAVAILABLE",error=type(exc).__name__+": "+str(exc)[:500])
    result.update(engine=engine,execution_eligible=False,approval_state="RESEARCH_ONLY",elapsed_seconds=time.monotonic()-started,
                  source_revision=CATALOG["repositories"][engine]["commit"])
    json.dump(result,sys.stdout,allow_nan=False,separators=(",",":"))


if __name__=="__main__":main()
