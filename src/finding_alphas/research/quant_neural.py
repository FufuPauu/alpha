"""Small CPU-bounded temporal neural and DQN research experiments.

These models never publish forecasts or place orders. Neural forecasts require
their own dated validation and a full-ledger replay before any promotion route.
"""
import importlib.util
from datetime import date
from threading import Lock

import numpy as np


TEMPORAL_FAMILIES = ("GRU", "CAUSAL_ATTENTION", "LSTM", "TCN")
_TORCH_INITIALIZATION = Lock()


def _torch():
    if importlib.util.find_spec("torch") is None:
        return None
    try:
        import torch
    except (ImportError, OSError):
        return None
    from finding_alphas.runtime import runtime_profile
    torch.set_num_threads(runtime_profile()["numeric_threads"])
    return torch


def seeded_cpu_model(torch, factory, seed):
    with _TORCH_INITIALIZATION, torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(seed)
        return factory()


def _return_features(returns):
    variance=np.full(returns.shape[1],1e-4)
    trend=np.zeros(returns.shape[1])
    rows=[]
    for r in returns:
        variance=.94*variance+.06*r*r
        trend=.8*trend+.2*r
        rows.append(np.c_[r,np.sqrt(variance),trend])
    return np.asarray(rows)


def _model(torch,family,features=3,hidden=16):
    nn=torch.nn
    class SequenceModel(nn.Module):
        def __init__(self):
            super().__init__()
            self.projection=nn.Linear(features,hidden)
            if family=="GRU":
                self.temporal=nn.GRU(hidden,hidden,batch_first=True)
            elif family=="LSTM":
                self.temporal=nn.LSTM(hidden,hidden,batch_first=True)
            elif family=="TCN":
                layers = []
                for dilation in (1, 2, 4, 8):
                    layers.extend([nn.ConstantPad1d((2*dilation,0),0),
                                   nn.Conv1d(hidden,hidden,3,dilation=dilation),nn.GELU()])
                self.temporal=nn.Sequential(*layers)
            elif family=="CAUSAL_ATTENTION":
                layer=nn.TransformerEncoderLayer(hidden,nhead=2,dim_feedforward=32,dropout=.0,batch_first=True)
                self.temporal=nn.TransformerEncoder(layer,num_layers=1,enable_nested_tensor=False)
            else:
                raise ValueError(f"Familia temporal desconocida: {family}")
            self.output=nn.Linear(hidden,3)
            nn.init.zeros_(self.output.weight)
            nn.init.zeros_(self.output.bias)
        def forward(self,x,anchor):
            z=self.projection(x)
            if family in {"GRU","LSTM"}:
                z,_=self.temporal(z)
            elif family=="TCN":
                z=z+self.temporal(z.transpose(1,2)).transpose(1,2)
            else:
                positions=torch.arange(z.shape[1],device=z.device,dtype=z.dtype)
                frequencies=torch.exp(torch.arange(0,z.shape[2],2,device=z.device,dtype=z.dtype)*(-np.log(10000)/z.shape[2]))
                encoding=torch.zeros((z.shape[1],z.shape[2]),device=z.device,dtype=z.dtype)
                encoding[:,0::2]=torch.sin(positions[:,None]*frequencies)
                encoding[:,1::2]=torch.cos(positions[:,None]*frequencies)
                mask=torch.triu(torch.full((z.shape[1],z.shape[1]),float("-inf"),device=z.device),diagonal=1)
                z=self.temporal(z+encoding,mask=mask)
            adjustment=self.output(z[:,-1])
            median=anchor[:,1]+.03*adjustment[:,1]
            lower_width=(anchor[:,1]-anchor[:,0]).clamp_min(1e-6)
            upper_width=(anchor[:,2]-anchor[:,1]).clamp_min(1e-6)
            return torch.stack([median-lower_width*adjustment[:,0].clamp(-3,3).exp(),median,
                                median+upper_width*adjustment[:,2].clamp(-3,3).exp()],dim=1)
    return SequenceModel()


def train_temporal_quantiles(prices,dates, *, lookback=32,horizon=5,epochs=6,max_train=4096,seed=29):
    p=np.asarray(prices,dtype=float)
    if (p.ndim!=2 or len(p)<320 or not p.shape[1] or not np.isfinite(p).all() or (p<=0).any()
            or len(dates)!=len(p)):
        return dict(status="INSUFFICIENT_TEMPORAL_DATA")
    if not 1<=epochs<=12 or not 8<=lookback<=64 or not 1<=horizon<=21 or not 1<=max_train<=4096:
        raise ValueError("Presupuesto temporal fuera de dominio.")
    try:
        dates = [date.fromisoformat(str(day)) for day in dates]
    except ValueError:
        return dict(status="INVALID_TEMPORAL_DATES")
    if any(left >= right for left, right in zip(dates, dates[1:])):
        return dict(status="INVALID_TEMPORAL_DATES")
    with np.errstate(over="ignore"):
        returns = p[1:] / p[:-1] - 1
        forward = p[horizon:] / p[:-horizon] - 1
    if not np.isfinite(returns).all() or not np.isfinite(forward).all():
        return dict(status="INVALID_TEMPORAL_RETURNS")
    torch=_torch()
    if torch is None:
        return dict(status="PYTORCH_REQUIRED")
    feature=_return_features(returns)
    if not np.isfinite(feature).all() or np.max(np.abs(forward)) > np.sqrt(np.finfo(np.float32).max):
        return dict(status="INVALID_TEMPORAL_RETURNS")
    ends=np.arange(lookback-1,len(feature)-horizon)
    split1=int(.65*len(feature));split2=int(.80*len(feature))
    partitions={"train":ends[ends+horizon<split1],"validation":ends[(ends>=split1+horizon)&(ends+horizon<split2)],
                "test":ends[ends>=split2+horizon]}
    if min(len(v) for v in partitions.values())<20:
        return dict(status="INSUFFICIENT_PURGED_TEMPORAL_SPLIT")
    # Fit scaling exclusively on the training prefix, across recorded assets.
    mean=feature[:split1].reshape(-1,3).mean(axis=0)
    scale=np.maximum(feature[:split1].reshape(-1,3).std(axis=0),1e-6)
    normalized=np.clip((feature-mean)/scale,-6,6).astype(np.float32)
    rng=np.random.default_rng(seed)
    assets = p.shape[1]
    offsets = np.arange(1-lookback, 1)

    def pairs(indices, limit=None):
        size = len(indices) * assets
        sample = (np.sort(rng.choice(size, limit, replace=False))
                  if limit is not None and size > limit else np.arange(size))
        return indices[sample // assets], sample % assets

    def batch(end, asset):
        return torch.from_numpy(normalized[end[:, None] + offsets, asset[:, None]])

    train_end, train_asset = pairs(partitions["train"], max_train)
    tx = batch(train_end, train_asset)
    ty = torch.from_numpy(forward[train_end+1, train_asset].astype(np.float32))
    quantiles=torch.tensor([.05,.5,.95])
    def pinball(prediction,y):
        error=y[:,None]-prediction
        return torch.maximum(quantiles*error,(quantiles-1)*error).mean()

    baseline = torch.from_numpy(
        np.quantile(forward[partitions["train"]+1], [.05, .5, .95], axis=0).T.astype(np.float32))
    train_anchor = baseline[train_asset]
    partitions_eval = {key: pairs(partitions[key]) for key in ("validation", "test")}

    def evaluate(end, asset, model=None):
        model_predictions = []
        with torch.no_grad():
            for start in range(0, len(end), 512):
                selected = slice(start, start+512)
                anchor = baseline[asset[selected]]
                values = model(batch(end[selected], asset[selected]), anchor) if model is not None else anchor
                model_predictions.append(values)
        prediction = torch.cat(model_predictions)
        actual = torch.from_numpy(forward[end+1, asset].astype(np.float32))
        coverage = (actual >= prediction[:,0]) & (actual <= prediction[:,2])
        return float(pinball(prediction, actual)), prediction, actual, coverage

    baseline_validation, _, _, _ = evaluate(*partitions_eval["validation"])
    baseline_loss, _, _, baseline_coverage = evaluate(*partitions_eval["test"])
    test_end, _ = partitions_eval["test"]
    nonoverlapping = (test_end-test_end[0]) % (horizon+1) == 0
    results=[]
    artifacts={}
    for family in TEMPORAL_FAMILIES:
        model=seeded_cpu_model(torch, lambda family=family: _model(torch, family), seed)
        generator = torch.Generator().manual_seed(seed)
        optimizer=torch.optim.Adam(model.parameters(),lr=.002)
        best_loss=float("inf");best_state=None
        for _ in range(epochs):
            model.train()
            order=torch.randperm(len(tx), generator=generator)
            for start in range(0,len(order),64):
                indices=order[start:start+64]
                loss=pinball(model(tx[indices],train_anchor[indices]),ty[indices])
                optimizer.zero_grad();loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(),1.)
                optimizer.step()
            model.eval()
            validation, _, _, _ = evaluate(*partitions_eval["validation"], model=model)
            if validation<best_loss:
                best_loss=validation
                best_state={k:v.detach().clone() for k,v in model.state_dict().items()}
        if best_state is None:
            results.append(dict(family=family, state="NONFINITE_NEURAL_FIT"))
            continue
        model.load_state_dict(best_state)
        model.eval()
        test_loss, prediction, actual, covered = evaluate(*partitions_eval["test"], model=model)
        if not np.isfinite(test_loss) or not torch.isfinite(prediction).all():
            results.append(dict(family=family, state="NONFINITE_NEURAL_TEST", validation_pinball=best_loss))
            continue
        coverage=float(covered.float().mean())
        median_error=float((actual.double()-prediction[:,1].double()).square().mean())
        results.append(dict(family=family,state="RESEARCH_ONLY",validation_pinball=best_loss,test_pinball=test_loss,
            baseline_validation_pinball=baseline_validation,baseline_test_pinball=baseline_loss,
            baseline_test_interval_coverage=float(baseline_coverage.float().mean()),
            test_median_mse=median_error,test_interval_coverage=coverage,
            nonoverlapping_test_interval_coverage=float(covered[nonoverlapping].float().mean()),
            nonoverlapping_test_dates=int(np.count_nonzero(nonoverlapping)//assets),
            nominal_interval_coverage=.90,epochs=epochs,training_samples=len(tx),test_samples=len(actual)))
        artifacts[family]=dict(state={k:v.cpu().numpy().tolist() for k,v in best_state.items()},
            version="historical-quantile-residual-1",asset_training_quantiles=baseline.tolist(),
            scaling_mean=mean.tolist(),scaling_std=scale.tolist(),lookback=lookback,horizon=horizon)
    validated = [record for record in results if "validation_pinball" in record]
    winner = min(validated, key=lambda r: r["validation_pinball"]) if validated else None
    preferred = (winner["family"] if winner and winner["validation_pinball"] < baseline_validation
                 else "TRAINING_EMPIRICAL_QUANTILES_PER_ASSET")
    return dict(version="bounded-temporal-quantiles-3",status="RESEARCH_ONLY" if artifacts else "NONFINITE_NEURAL_FIT",
        models=results,baseline_kind="TRAINING_EMPIRICAL_QUANTILES_PER_ASSET",
        chosen_on_validation=winner["family"] if winner else None,preferred_on_validation=preferred,
        training_last_label=str(dates[int(partitions["train"][-1])+1+horizon]),
        validation_first_feature=str(dates[int(partitions["validation"][0])+1]),
        validation_last_label=str(dates[int(partitions["validation"][-1])+1+horizon]),
        test_first_feature=str(dates[int(partitions["test"][0])+1]),
        train_sample_manifest=[[str(dates[t+1]),int(asset)] for t,asset in zip(train_end,train_asset)],
        artifacts=artifacts,
        limitations=["Redes temporales pequeñas para comparar arquitecturas con un presupuesto de CPU acotado.",
            "Muestra de activos disponible actualmente; no acredita universo histórico, ejecución intradía ni alpha del gestor.",
            "Sin publicación automática de órdenes o previsiones operativas."])


def train_dqn(returns, *, epochs=2,seed=31,steps_limit=4000):
    x=np.asarray(returns,dtype=float)
    if x.ndim!=1 or len(x)<320 or not np.isfinite(x).all() or (x<=-1).any():
        return dict(status="INSUFFICIENT_RL_DATA")
    if not 1<=epochs<=5 or not 500<=steps_limit<=10000:
        raise ValueError("Presupuesto DQN fuera de dominio.")
    torch=_torch()
    if torch is None:
        return dict(status="PYTORCH_REQUIRED")
    rng=np.random.default_rng(seed)
    # Flat, 10%, and mandate maximum. There is no leveraged or short action.
    positions=np.array([0.,.10,.155])
    feature=_return_features(x[:,None])[:,0]
    split1=int(.65*len(x));split2=int(.80*len(x))
    mean=feature[:split1].mean(axis=0);scale=np.maximum(1e-6,feature[:split1].std(axis=0))
    feature=np.clip((feature-mean)/scale,-6,6).astype(np.float32)
    nn=torch.nn
    def network():
        return nn.Sequential(nn.Linear(5,32),nn.ReLU(),nn.Linear(32,32),nn.ReLU(),nn.Linear(32,3))
    policy,target=seeded_cpu_model(torch, lambda: (network(), network()), seed)
    target.load_state_dict(policy.state_dict())
    optimizer=torch.optim.Adam(policy.parameters(),lr=.001)
    memory=[];updates=0
    def state(t,position,drawdown):
        return np.r_[feature[t],position,drawdown].astype(np.float32)
    def transition(t,position,equity,peak,action):
        weight=positions[action]
        friction=.002*abs(weight-position)
        growth=1+weight*x[t+1]-friction
        new_equity=equity*max(1e-8,growth);new_peak=max(peak,new_equity)
        drawdown=1-new_equity/new_peak
        reward=np.log(max(1e-8,growth))-2*max(0,drawdown-.08)**2
        return float(weight),float(new_equity),float(new_peak),float(reward),float(drawdown)
    for epoch in range(epochs):
        position=0.;equity=peak=1.;drawdown=0.
        for t in range(20,split1-1):
            if updates>=steps_limit:
                break
            current=state(t,position,drawdown)
            if rng.random()<max(.05,.3*(1-epoch/max(1,epochs))):
                action=int(rng.integers(3))
            else:
                with torch.no_grad():action=int(policy(torch.from_numpy(current)).argmax())
            position,equity,peak,reward,drawdown=transition(t,position,equity,peak,action)
            following=state(t+1,position,drawdown)
            terminal=t==split1-2
            memory.append((current,action,reward,following,float(terminal)))
            if len(memory)>4096:memory.pop(0)
            if len(memory)>=64:
                batch=[memory[i] for i in rng.choice(len(memory),64,replace=False)]
                s,a,r,n,d=zip(*batch)
                states=torch.from_numpy(np.asarray(s));following_states=torch.from_numpy(np.asarray(n))
                actual=policy(states).gather(1,torch.tensor(a)[:,None]).squeeze(1)
                with torch.no_grad():
                    expected=torch.tensor(r,dtype=torch.float32)+.95*target(following_states).max(dim=1).values*(1-torch.tensor(d,dtype=torch.float32))
                loss=nn.functional.smooth_l1_loss(actual,expected)
                optimizer.zero_grad();loss.backward();nn.utils.clip_grad_norm_(policy.parameters(),1.);optimizer.step()
            updates+=1
            if updates%100==0:target.load_state_dict(policy.state_dict())
    def evaluate(start,end):
        policy.eval();position=0.;equity=peak=1.;drawdown=0.;turnover=0.
        benchmark_position=0.;benchmark_equity=benchmark_peak=1.
        for t in range(start,end-1):
            with torch.no_grad():action=int(policy(torch.from_numpy(state(t,position,drawdown))).argmax())
            old=position
            position,equity,peak,_,drawdown=transition(t,position,equity,peak,action);turnover+=abs(position-old)
            benchmark_position,benchmark_equity,benchmark_peak,_,_=transition(
                t,benchmark_position,benchmark_equity,benchmark_peak,1)
        return dict(total_return=equity-1,benchmark_ten_percent_return=benchmark_equity-1,final_drawdown=drawdown,turnover=turnover)
    return dict(version="long-only-bounded-dqn-2",status="RESEARCH_ONLY",updates=updates,
        action_weights=positions.tolist(),validation=evaluate(split1+1,split2),test=evaluate(split2+1,len(x)),
        artifact=dict(state={k:v.detach().cpu().numpy().tolist() for k,v in policy.state_dict().items()},
                      scaling_mean=mean.tolist(),scaling_std=scale.tolist()),
        limitations=["Entorno diario proxy con costes proporcionales y penalización de drawdown; no es el libro FIFO/fiscal.",
            "El agente DQN no se conecta a ejecución ni sustituye los límites o la validación del gestor."])


def train_graph_candidate(features,returns,target,train_indices,validation_indices,test_indices, *, epochs=6,seed=47):
    """A graph predictor is a competing model, not a generator of symbolic formulas."""
    x=np.asarray(features,dtype=np.float32);y=np.asarray(target,dtype=np.float32)
    train=np.asarray(train_indices);validation=np.asarray(validation_indices);test=np.asarray(test_indices)
    partitions = (train, validation, test)
    if (x.ndim!=3 or min(x.shape[1:]) < 1 or y.shape!=x.shape[:2]
            or any(v.ndim != 1 or len(v)<20 for v in partitions)):
        return dict(status="INSUFFICIENT_PURGED_GRAPH_DATA")
    indices = np.concatenate(partitions)
    if (not np.issubdtype(indices.dtype, np.integer) or indices[0] < 0 or indices[-1] >= len(x)
            or np.any(np.diff(indices) <= 0)):
        return dict(status="INVALID_GRAPH_SPLITS")
    market_returns = np.asarray(returns, dtype=float)
    if (market_returns.shape != y.shape or not np.isfinite(x[indices]).all()
            or not np.isfinite(y[indices]).all()):
        return dict(status="INVALID_GRAPH_INPUTS")
    if not 1 <= epochs <= 12:
        raise ValueError("Presupuesto de grafo fuera de dominio.")
    torch=_torch()
    if torch is None:return dict(status="PYTORCH_REQUIRED")
    observed=market_returns[:train[-1]+1]
    observed=observed[np.isfinite(observed).all(axis=1)]
    if len(observed) < 20 or np.max(np.abs(observed)) > np.sqrt(np.finfo(np.float64).max / len(observed)):
        return dict(status="INVALID_GRAPH_RETURNS")
    centered = observed - observed.mean(axis=0)
    norms = np.linalg.norm(centered, axis=0)
    unit = np.divide(centered, norms, out=np.zeros_like(centered), where=norms > 0)
    correlation = np.clip(unit.T @ unit, -1, 1)
    adjacency = np.where(np.abs(correlation) >= .3, correlation, 0.)
    np.fill_diagonal(adjacency, 1.)
    degree = np.abs(adjacency).sum(axis=1)
    normalized = adjacency / np.sqrt(np.outer(degree, degree))
    matrix=torch.from_numpy(normalized.astype(np.float32))
    mean=x[train].mean(axis=(0,1),dtype=np.float64)
    scale=np.maximum(1e-6,x[train].std(axis=(0,1),dtype=np.float64))
    inputs=torch.from_numpy(np.clip((x-mean)/scale,-6,6).astype(np.float32));labels=torch.from_numpy(y)
    nn=torch.nn
    class GraphModel(nn.Module):
        def __init__(self):
            super().__init__()
            self.first=nn.Linear(2*x.shape[2],16)
            self.last=nn.Linear(16,1)
        def forward(self,values):
            latent=torch.relu(self.first(torch.cat((values, matrix @ values), dim=-1)))
            return self.last(latent).squeeze(-1)*.03
    model=seeded_cpu_model(torch, GraphModel, seed)
    optimizer=torch.optim.Adam(model.parameters(),lr=.003)
    best=float("inf");state=None
    for _ in range(epochs):
        for start in range(0,len(train),16):
            selected=train[start:start+16]
            loss=nn.functional.mse_loss(model(inputs[selected]),labels[selected])
            optimizer.zero_grad();loss.backward();nn.utils.clip_grad_norm_(model.parameters(),1.);optimizer.step()
        with torch.no_grad():
            error=float((model(inputs[validation]).double()-labels[validation]).square().mean())
        if error<best:best=error;state={k:v.detach().clone() for k,v in model.state_dict().items()}
    if state is None:
        return dict(status="NONFINITE_GRAPH_FIT")
    model.load_state_dict(state)
    with torch.no_grad():
        prediction=model(inputs[test])
        mse=float((prediction.double()-labels[test]).square().mean())
    if not np.isfinite(mse):
        return dict(status="NONFINITE_GRAPH_TEST",validation_mse=best)
    return dict(status="PARALLEL_NON_FORMULA_RESEARCH_CANDIDATE",validation_mse=best,test_mse=mse,
        zero_active_return_mse=float(np.mean(y[test].astype(float)**2)),graph_last_observation_index=int(train[-1]),
        positive_edges=int(np.count_nonzero(np.triu(adjacency, 1)>0)),
        negative_edges=int(np.count_nonzero(np.triu(adjacency, 1)<0)),
        training_observations=len(train),test_observations=len(test),
        artifact=dict(version="signed-correlation-gnn-2",state={k:v.cpu().numpy().tolist() for k,v in state.items()},adjacency=normalized.tolist(),
            scaling_mean=mean.tolist(),scaling_std=scale.tolist()),
        interpretation="Grafo de correlaciones con signo y escalado ajustados en entrenamiento. Cada activo conserva sus variables propias junto con los mensajes de sus vecinos.")
