'''Online, per-listing random-feature network and prospective loss ledger.'''
import logging
from math import isfinite, prod, sqrt
from statistics import mean, stdev
from hashlib import sha256

import numpy as np
from scipy.stats import t as student_t

from ..db import Jsonb, now
from .hub_committee import H
from .service import canonical

VERSION = "online-elm-63-v1"
WIDTH = 12
DECAY = .5**(1/504)  # two trading years
PRIOR = H            # adjacent labels overlap by H-1 sessions


def features(x):
    # At origin t the last known return is x[t-1].
    windows = np.lib.stride_tricks.sliding_window_view(np.asarray(x,float),H)
    vol = np.maximum(.001,windows.std(axis=1))
    inputs = np.column_stack([windows[:,-n:].sum(axis=1)/(vol*sqrt(n)) for n in (5,21,H)]
                            + [np.log(vol/.015),windows[:,-21:].std(axis=1)/vol-1])
    rng = np.random.default_rng(763)
    hidden = np.tanh(np.clip(inputs,-4,4)@rng.normal(0,.45,(5,WIDTH))+rng.normal(0,.3,WIDTH))
    return np.column_stack([np.ones(len(hidden)),hidden])


def committee_forecast(vote):
    raw, se = vote["gross"], vote["penalty"]/2
    return raw*raw**2/max(1e-12,raw**2+se**2)


def evidence(losses):
    '''Lower bound on reduction in squared loss against both alternative forecasts.'''
    if len(losses)<2:
        return 0.,None
    critical = float(student_t.ppf(.975,len(losses)-1))
    gains = []
    for key in ("committee","zero"):
        differences = [row[key]-row["network"] for row in losses]
        lower = mean(differences)-critical*stdev(differences)/sqrt(len(losses))
        gains.append(lower/max(1e-12,mean(row[key] for row in losses)))
    gain = min(gains)
    return max(0.,min(1.,gain)),gain


def fit(s, previous=None, recorded=None):
    '''Update once per newly matured label. Score only frozen prospective forecasts.'''
    trace = s["filter_trace"]
    dates = trace["dates"]
    raw = [r["value"] for r in trace["raw_points"]]
    if (len(dates)<2*H or dates!=sorted(set(dates)) or len(raw)!=len(dates)
            or dates!=[p["date"] for p in trace["raw_points"]]
            or len(trace["model_values"])!=len(raw)
            or any(type(x) not in (int,float) or not isfinite(x) or x<=-1
                   for series in (raw,trace["model_values"]) for x in series)):
        raise ValueError("Serie de aprendizaje inválida")
    key = [VERSION,s["isin"],s["company"]["listing_id"],s["reporting_currency"]]
    last = dates[-1]
    same = previous and previous["key"]==key
    def fingerprint(stop):
        start = stop-2*H
        return sha256(canonical([dates[start:stop],raw[start:stop],trace["model_values"][start:stop]]).encode()).hexdigest()
    digest = fingerprint(len(raw))
    if same and (previous["through"]>last or
                 previous["through"]==last and previous.get("digest")==digest):
        return previous
    resume = same and previous["through"] in dates and dates.index(previous["through"])>=2*H-1
    ledger = previous if same else {}
    if resume:
        resume = previous.get("digest")==fingerprint(dates.index(previous["through"])+1)
    old = previous if resume else {}
    first = dates.index(old["through"])+1 if resume else 2*H-1
    x = features(trace["model_values"])
    windows = np.lib.stride_tricks.sliding_window_view(np.asarray(raw,float),H)
    paths = np.cumprod(1+windows,axis=1)
    peaks = np.maximum(1.,np.maximum.accumulate(paths,axis=1))
    # Three outputs share the same hidden representation and training clock.
    targets = np.column_stack((paths[:,-1]-1,windows.std(axis=1,ddof=1)*sqrt(252),
                               (1-paths/peaks).max(axis=1)))
    if not np.isfinite(targets).all():
        raise ValueError("Objetivos neuronales no finitos")
    # Vectorised exponentially weighted ridge sufficient statistics.
    end = np.arange(first,len(raw))
    train = x[end-2*H+1]
    y = targets[end-H+1]
    weights = DECAY**(len(raw)-1-end)
    gram = (train.T*weights)@train
    rhs = (train.T*weights)@y
    if resume:
        gram += np.asarray(old["gram"])*DECAY**len(end)
        rhs += np.asarray(old["rhs"])*DECAY**len(end)
    coef = np.linalg.solve(gram+PRIOR*np.eye(WIDTH+1),rhs)
    predictions = x[-1]@coef
    estimate = float(predictions[0])
    tasks = dict(volatility=max(0.,float(predictions[1])),drawdown=float(np.clip(predictions[2],0,1)))
    if not np.isfinite(coef).all() or not np.isfinite(predictions).all():
        raise ValueError("Ajuste neuronal no finito")
    frozen = ledger.get("forecast")
    losses = list(ledger.get("losses",[]))
    if frozen and frozen["origin"] not in dates:
        frozen = None
    if frozen:
        start = dates.index(frozen["origin"])+1
        if start<len(dates) and dates[start]<frozen.get("recorded",frozen["origin"]):
            # A backfilled bar already predating the forecast would leak future performance.
            frozen = None
        elif start+H<=len(dates):
            realized = prod(1+r for r in raw[start:start+H])-1
            losses.append(dict(origin=frozen["origin"],through=dates[start+H-1],
                analysis=frozen["analysis"],observed=realized,zero=realized**2,
                committee=(realized-frozen["committee"])**2,network=(realized-frozen["network"])**2,
                predicted=frozen["network"],baseline=frozen["committee"]))
            if "tasks" in frozen:
                outcomes = dict(zip(("volatility","drawdown"),targets[start,1:].tolist()))
                losses[-1]["task_errors"] = {k:(v-frozen["tasks"][k])**2 for k,v in outcomes.items()}
            frozen = None
    if not frozen:
        frozen = dict(origin=last,recorded=recorded or last,analysis=s["id"],network=estimate,tasks=tasks,
                      committee=committee_forecast(s["pre_delivery_audit"]["agent_synthesis"]))
    weight,edge = evidence(losses)
    if len(losses)>len(ledger.get("losses",[])):
        losses[-1]["weight"] = weight
    return dict(key=key,through=last,tasks=tasks,digest=digest,examples=old.get("examples",0)+len(end),gram=gram.tolist(),
                rhs=rhs.tolist(),coef=coef[:,0].tolist(),estimate=estimate,forecast=frozen,losses=losses,
                remaining=H-(len(dates)-1-dates.index(frozen["origin"])),weight=weight,edge=edge,
                source=s["id"],updates=ledger.get("updates",0)+1)


def learn(conn,s):
    try:
        with np.errstate(over="raise",invalid="raise",divide="raise"):
            return _learn(conn,s)
    except (ValueError,TypeError,KeyError,IndexError,ArithmeticError,np.linalg.LinAlgError) as exc:
        logging.getLogger(__name__).exception("Aprendizaje omitido para %s",s.get("isin"))
        return dict(error=type(exc).__name__,through=s["filter_trace"]["dates"][-1],
                    examples=0,weight=0.,estimate=0.,blocks=0,remaining=H,rmse={})


def _learn(conn,s):
    key = "hub_learner:"+str(s["company"]["listing_id"])
    row = conn.execute("SELECT value FROM app_config WHERE key=%s FOR UPDATE",(key,)).fetchone()
    previous = None
    if row:
        packet = row["value"]
        if packet.get("model") and sha256(canonical(packet["model"]).encode()).hexdigest()==packet.get("checksum"):
            previous = packet["model"]
    state = fit(s,previous,now().date().isoformat())
    if state is not previous:
        packet = dict(model=state,checksum=sha256(canonical(state).encode()).hexdigest())
        conn.execute('''INSERT INTO app_config(key,value) VALUES(%s,%s)
          ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()''',
          (key,Jsonb(packet,dumps=canonical)))
    losses = state["losses"]
    return {k:state[k] for k in ("estimate","weight","edge","examples","through","updates","remaining")} | dict(
        tasks=state.get("tasks"),task_rmse={k:sqrt(mean(row["task_errors"][k] for row in losses
            if "task_errors" in row)) for k in ("volatility","drawdown") if any("task_errors" in r for r in losses)},
        blocks=len(losses),last=losses[-1] if losses else None,origin=state["forecast"]["origin"],
        rmse={k:sqrt(mean(row[k] for row in losses)) for k in ("network","committee","zero")} if losses else {})
