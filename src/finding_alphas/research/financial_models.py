"""Dated model-hub research, preregistered and archived independently of orders."""
from datetime import date,datetime,timedelta
from math import isfinite

from finding_alphas.adapters.financial_models import ENGINES,capabilities,run_model,validate_packet
from finding_alphas.adapters.http import ModelBusy, SourceError
from finding_alphas.db import Jsonb,now
from .alphas import digest


KEY="financial_models:current"
VERSION="financial-model-hub-2"
ENGINE_KEY="financial_model_result:"
ENGINE_FEATURES={"qlib":"qlib_return_5","tsfm":"tsfm_return_5","kronos":"kronos_local_change_5",
                 "finbert":"finbert_tone","fingpt":"fingpt_tone","finer":"finer_numeric_candidates"}
MODEL_FEATURES=(*ENGINE_FEATURES.values(),"timesfm_return_5")


def model_context_at(context, clock):
    def available(stamp):
        try:
            at=datetime.fromisoformat(stamp)
            return at.tzinfo is not None and timedelta(0)<=clock-at<=timedelta(days=7)
        except (ValueError,TypeError):
            return False

    if not available(context.get("available_at")):
        return {}
    if "engines" not in context:
        return context  # Older frozen dossiers have a single availability date.
    engines={key:item for key,item in context["engines"].items() if available(item.get("available_at"))}
    signals={}
    for item in engines.values():
        if item.get("status")=="RESEARCH_OUTPUT_AVAILABLE":
            signals.update(item.get("signals") or {item["feature"]:item["value"]})
    return context | dict(engines=engines,signals=signals)


def run_financial_models(db,*,providers=None,history=None,engines=None,symbols=None,as_of=None):
    cutoff=as_of or now();engines=list(ENGINES) if engines is None else list(dict.fromkeys(engines))
    if not engines or len(engines)>6 or set(engines)-set(ENGINES):raise ValueError("Unsupported financial engines")
    if symbols is not None and len(symbols)>8:raise ValueError("Eight-asset research budget")
    if not symbols:
        rows=db.all("""WITH pool AS (
            SELECT symbol,true AS held,max(as_of) AS as_of FROM analysis
                WHERE symbol IN (SELECT symbol FROM paper_lot) AND as_of<=%s GROUP BY symbol
            UNION ALL
            SELECT symbol,false,max(as_of) FROM analysis WHERE as_of BETWEEN %s-interval '26 hours' AND %s
                AND snapshot#>>'{selection_evidence,eligible}'='true'
                AND symbol NOT IN (SELECT symbol FROM paper_lot) GROUP BY symbol
        ), ranked AS (
            SELECT symbol,held,row_number() OVER(PARTITION BY held ORDER BY c.updated_at NULLS FIRST,as_of DESC,symbol) AS rank
            FROM pool LEFT JOIN app_config c ON c.key='financial_model_context:'||symbol AND c.updated_at<=%s
        ) SELECT symbol FROM ranked ORDER BY (rank<=4) DESC,rank,held DESC,symbol LIMIT 8""",(cutoff,cutoff,cutoff,cutoff))
        symbols=[r["symbol"] for r in rows]

    def load_captures(cutoff):
        captures = db.all("""SELECT DISTINCT ON(symbol) symbol,id,at,document FROM evaluation_capture
            WHERE symbol=ANY(%s) AND at<=%s ORDER BY symbol,at DESC,id DESC""",([*symbols,"ACWI"],cutoff))
        histories = {r["symbol"]:{date.fromisoformat(d):v for d,v in r["document"].get("prices",{}).items()
            if d<str(cutoff.date()) and isfinite(v) and v>0} for r in captures if r["document"].get("base_currency")=="EUR"}
        return captures,histories

    captures,histories=load_captures(cutoff)
    acquisition=[]
    if as_of is None and providers and history and set(engines)&{"qlib","tsfm"}:
        from .outcomes import capture_outcomes
        missing=[s for s in dict.fromkeys([*symbols,"ACWI"]) if len(histories.get(s,{}))<300 or
                 max(histories[s])<cutoff.date()-timedelta(days=3)]
        for symbol in missing:
            try:acquisition.append(capture_outcomes(db,providers,history,symbol))
            except (OSError,ValueError,SourceError) as exc:
                acquisition.append(dict(symbol=symbol,status="RETURN_CAPTURE_UNAVAILABLE",reason=type(exc).__name__))
        if missing:
            cutoff=now()
            captures,histories=load_captures(cutoff)
    selected=db.all("""SELECT DISTINCT ON(symbol) symbol,snapshot FROM analysis
        WHERE symbol=ANY(%s) AND as_of<=%s ORDER BY symbol,as_of DESC,created_at DESC""",(symbols,cutoff))
    latest={r["symbol"]:r["snapshot"] for r in selected}
    if as_of is None and providers and set(engines)&{"finbert","fingpt","finer"}:
        from .primary_evidence import collect_primary_evidence
        for symbol,snapshot in latest.items():
            if (snapshot.get("primary_evidence") or {}).get("documents"):continue
            cached=db.one("SELECT value FROM app_config WHERE key=%s",("company_evidence:"+symbol,))
            if cached and cached["value"].get("documents"):
                snapshot["primary_evidence"]=cached["value"]
            elif snapshot.get("filings") or (snapshot.get("company") or {}).get("website"):
                try:snapshot["primary_evidence"]=collect_primary_evidence(db,providers.http,snapshot)
                except (OSError,ValueError,SourceError) as exc:
                    acquisition.append(dict(symbol=symbol,status="DATED_TEXT_UNAVAILABLE",reason=type(exc).__name__))
        cutoff=now()
    reference=histories.get("ACWI",{})
    common_symbols=[s for s in symbols if len(histories.get(s,{}))>=128]
    dates=sorted(set.intersection(set(reference),*(set(histories[s]) for s in common_symbols))) if common_symbols and reference else []
    dates=dates[-512:]
    packet=dict(as_of=cutoff.isoformat(),horizon=5,dates=[str(d) for d in dates],
        prices={s:[histories[s][d] for d in dates] for s in common_symbols},benchmark=[reference[d] for d in dates],texts=[],candles={})
    text_sources=[];candle_sources={};failures=[]
    if set(engines)&{"finbert","fingpt","finer"}:
        documents = [(symbol,(latest.get(symbol,{}).get("primary_evidence") or {}).get("documents",[])) for symbol in symbols]
        for index in range(8):
            for symbol,docs in documents:
                if index>=len(docs):continue
                doc=docs[index]
                try:
                    at=datetime.fromisoformat(doc["retrieved_at"])
                    if at.tzinfo is None or at>cutoff:continue
                    if doc.get("published_on") and doc["published_on"]>=str(cutoff.date()):continue
                except (KeyError,ValueError,TypeError):continue
                excerpt=doc.get("excerpt")
                if excerpt and len(packet["texts"])<8:
                    packet["texts"].append(excerpt[:4000])
                    text_sources.append(dict(symbol=symbol,document_id=doc.get("id"),url=doc.get("url"),
                        retrieved_at=doc["retrieved_at"],scope="BOUNDED_EXTRACT_NOT_FULL_DOCUMENT"))
    if "kronos" in engines:
        for symbol in symbols[:4]:
            snapshot=latest.get(symbol,{})
            rows=[]
            try:
                if history and snapshot.get("history_ref"):rows=history.read(snapshot["history_ref"])
                complete=bool(rows and all(all(r.get(k) is not None for k in ("open","high","low","close")) for r in rows[-128:]))
                if not complete and providers:
                    rows,source=providers.history(symbol,"2y",as_of=cutoff)
                    ref=history.write(symbol,source["retrieved_at"],rows) if history else None
                    candle_sources[symbol]=dict(source=source,history_ref=ref)
                else:candle_sources[symbol]=dict(history_ref=snapshot.get("history_ref"),source="IMMUTABLE_DOSSIER_HISTORY")
                candles=[dict(at=r["at"].isoformat(),**{k:float(r[k]) for k in ("open","high","low","close")},
                    **({"volume":float(r["volume"])} if r.get("volume") is not None else {})) for r in rows
                    if r["at"].date()<cutoff.date() and all(r.get(k) is not None for k in ("open","high","low","close"))][-128:]
                validate_packet(dict(as_of=packet["as_of"],candles={symbol:candles}))
                if len(candles)>=64:
                    packet["candles"][symbol]=candles
            except (OSError,ValueError,KeyError,TypeError,SourceError) as exc:
                failures.append(dict(symbol=symbol,status="OHLCV_UNAVAILABLE",reason=type(exc).__name__))
    identity=digest(dict(version=VERSION,packet=packet,engines=sorted(engines),models=capabilities()["engines"]))
    db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT DO NOTHING",
        ("quant_method_trial:financial-models:"+identity,Jsonb(dict(state="REGISTERED",registered_at=cutoff.isoformat(),
            engines=engines,dataset_id=identity,input_basis="DATED_ARCHIVED_RESEARCH_ONLY",execution_eligible=False))))
    results={}
    for engine in engines:
        enough_input = (bool(packet["candles"]) if engine=="kronos" else bool(packet["texts"])
                        if engine in {"finbert","fingpt","finer"} else len(dates)>=128)
        results[engine]=run_model(engine,packet,timeout=600 if engine=="fingpt" else 120) if enough_input else {
            "engine":engine,"status":"MODEL_INPUT_UNAVAILABLE","execution_eligible":False}
        if results[engine]["status"]=="MODEL_WORKER_BUSY":
            raise ModelBusy()
    report=dict(version=VERSION,as_of=cutoff.isoformat(),dataset_id=identity,status="RESEARCH_ONLY",
        execution_eligible=False,symbols=symbols,observations=len(dates),horizon_sessions=5,results=results,available_at=now().isoformat(),
        text_sources=text_sources,candle_sources=candle_sources,source_failures=failures,data_acquisition=acquisition,
        captures={r["symbol"]:r["id"] for r in captures if r["symbol"] in common_symbols+["ACWI"]},
        limitations=["Los modelos preentrenados pueden haber visto parte del pasado: la evaluación retrospectiva no demuestra ausencia de contaminación.",
            "Tono financiero, extracción numérica y retorno esperado son tareas diferentes.",
            "Ninguna salida externa modifica los pesos de cartera sin validación cronológica, costes y replay del libro.",
            "FiNER incluye encoder SEC-BERT; el clasificador supervisado de 139 etiquetas requiere su propio entrenamiento."])
    with db.transaction() as conn:
        conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT DO NOTHING",
            ("financial_models:archive:"+identity,Jsonb(report)))
        conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()",
            (KEY,Jsonb(report)))
        for engine,result in results.items():
            summary={k:result[k] for k in ("status","elapsed_seconds","outer_mse","zero_active_baseline_mse",
                                            "error","interpretation") if k in result}
            summary.update(available_at=report["available_at"],dataset_id=identity)
            conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()""",(ENGINE_KEY+engine,Jsonb(summary)))
        conn.execute("UPDATE app_config SET value=value||%s::jsonb WHERE key=%s",(Jsonb(dict(state="EVALUATED",
            results={k:v["status"] for k,v in results.items()})),"quant_method_trial:financial-models:"+identity))
        # Dated context can inform future dossiers and train on their eventual
        # outcomes. It cannot set approval_state in the operational forecaster.
        for symbol in symbols:
            signals={}
            qlib=results.get("qlib",{})
            if qlib.get("status")=="QLIB_RESEARCH_EVALUATED" and symbol in qlib.get("latest_active_return",{}):
                signals["qlib_return_5"]=qlib["latest_active_return"][symbol]
            tsfm=results.get("tsfm",{}).get("forecasts",{}).get(symbol,{})
            if tsfm:
                signals["tsfm_return_5"]=tsfm.get("chronos_sample_mean")
                signals["timesfm_return_5"]=tsfm.get("timesfm_cumulative_point")
            kronos=results.get("kronos",{}).get("forecasts",{}).get(symbol,{})
            if kronos:signals["kronos_local_change_5"]=kronos["implied_local_price_change"]
            tones=[]
            for source,prediction in zip(text_sources,results.get("finbert",{}).get("predictions",[])):
                if source["symbol"]==symbol:
                    scores=prediction["scores"];tones.append(scores.get("positive",0)-scores.get("negative",0))
            if tones:signals["finbert_tone"]=sum(tones)/len(tones)
            labels={"negative":-1,"neutral":0,"positive":1}
            answers=[labels[p["answer"].lower()] for source,p in zip(text_sources,results.get("fingpt",{}).get("predictions",[]))
                     if source["symbol"]==symbol and p.get("classification_verified") and p["answer"].lower() in labels]
            if answers:signals["fingpt_tone"]=sum(answers)/len(answers)
            numbers=[len(values) for source,values in zip(text_sources,results.get("finer",{}).get("numeric_candidates",[]))
                     if source["symbol"]==symbol]
            if numbers:signals["finer_numeric_candidates"]=sum(numbers)
            evidence={}
            for engine,result in results.items():
                feature=ENGINE_FEATURES[engine]
                value=signals.get(feature)
                features=(feature,"timesfm_return_5") if engine=="tsfm" else (feature,)
                valid={name:signals[name] for name in features if signals.get(name) is not None and
                       isfinite(signals[name]) and (name=="finer_numeric_candidates" or abs(signals[name])<=1)}
                evidence[engine]=dict(status="RESEARCH_OUTPUT_AVAILABLE" if valid else
                    "MODEL_OUTPUT_OUT_OF_RANGE" if value is not None else "NO_SYMBOL_OUTPUT",
                    engine_status=result["status"],available_at=report["available_at"],
                    source_as_of=cutoff.isoformat(),dataset_id=identity,feature=feature,value=valid.get(feature),
                    signals=valid)
                if engine in {"finbert","fingpt","finer"}:
                    evidence[engine]["source_documents"]=[s for s in text_sources if s["symbol"]==symbol]
            context=dict(version=VERSION,dataset_id=identity,available_at=report["available_at"],source_as_of=cutoff.isoformat(),
                engines=evidence,execution_eligible=False,approval_state="RESEARCH_ONLY",
                source_documents=[s for s in text_sources if s["symbol"]==symbol],
                interpretation="Características de investigación fechadas; tono y predicciones externas pendientes de calibración local")
            conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE
                SET value=jsonb_set(excluded.value,'{engines}',
                    coalesce(app_config.value->'engines','{}'::jsonb)||(excluded.value->'engines')),updated_at=now()
                WHERE coalesce((app_config.value->>'source_as_of')::timestamptz,'-infinity')<=%s""",
                         ("financial_model_context:"+symbol,Jsonb(context),cutoff))
    return report
