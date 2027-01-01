"""Challengers for 63-session returns. Strictly observational, never order inputs."""
from datetime import date
from math import isfinite
import numpy as np

from .hub_committee import H
from .hub_online import features

VERSION = "paired-ridge-1"


def prepare(view):
    """Clip innovations in log space with a lagged robust scale. Never alter labels."""
    points = view["raw_points"]
    dates = view["dates"]
    if (len(points)<5*H or [p["date"] for p in points]!=dates or
            any(type(p["value"]) not in (int,float) or not isfinite(p["value"]) or
                p["value"]<=-1 for p in points)):
        raise ValueError("Serie incompleta o retornos inválidos")
    days = [date.fromisoformat(d) for d in dates]
    if any(not 0<(b-a).days<=10 for a,b in zip(days,days[1:])):
        raise ValueError("Calendario discontinuo o desordenado")
    raw = np.array([p["value"] for p in points],float)
    log = np.log1p(raw)
    lag = np.lib.stride_tricks.sliding_window_view(log,31)[:-1]
    center = np.median(lag,axis=1)
    scale = 1.4826*np.median(np.abs(lag-center[:,None]),axis=1)
    # No reliable outlier test in a flat window. Preserve the first new price.
    flagged = (scale>0) & (np.abs(log[31:]-center)>4*scale)
    clipped = raw.copy()
    limited = np.expm1(np.clip(log[31:],center-4*scale,center+4*scale))
    # Never reverse the direction of a move in a trending window.
    flagged &= (np.sign(limited)==np.sign(raw[31:])) & (np.abs(limited)<np.abs(raw[31:]))
    clipped[31:] = np.where(flagged,limited,raw[31:])
    if not np.isfinite(clipped).all() or min(clipped)<=-1:
        raise ValueError("Filtro fuera de rango")
    return raw,clipped,dict(clipped=int(flagged.sum()),flat=int((scale==0).sum()),
                            largest=float(max(abs(raw))),sessions=len(raw))


def predict(x,y,adaptive):
    """Centered ridge readout on disjoint labels with bounded residual influence."""
    weights = .5**(np.arange(len(y)-1,-1,-1)/8) if adaptive else np.ones(len(y))
    # Four neutral pseudo-blocks on the intercept, L2 penalty on hidden features.
    design = x[:-1]
    center = np.average(design,axis=0,weights=weights)
    z = design-center
    drift = float(weights@y/(weights.sum()+4))
    gram = (z.T*weights)@z
    penalty = np.eye(z.shape[1])*z.shape[1]
    try:
        beta = np.linalg.solve(gram+penalty,(z.T*weights)@y)
    except np.linalg.LinAlgError as exc:
        raise ValueError("Ajuste regularizado inestable") from exc
    estimate = float((x[-1]-center)@beta)
    se = float(np.sqrt(np.average((y-drift)**2,weights=weights)/weights.sum()))
    return drift+float(np.clip(estimate,-se,se))


def forecast(raw,hidden):
    # Align origins backwards so the newest fully observed label ends today.
    offset = len(raw)%H
    y = np.prod((1+raw[offset:]).reshape(-1,H),axis=1)-1
    x = hidden[offset:len(raw)-H+1:H,1:]
    # A recent median has only four observations. Shrink toward the full drift.
    drift = float(y.sum()/(len(y)+4))
    recent = float(np.median(y[-4:]))
    result = dict(heuristic_v2=drift+(recent-drift)/(1+len(y)**.5),
                  shadow_v2=predict(x,y[1:],False),online_v2=predict(x,y[1:],True),
                  drift=drift)
    if not all(isfinite(v) and v>-1 for v in result.values()):
        raise ValueError("Predicción fuera de rango")
    return result


def current(view):
    raw,filtered,quality = prepare(view)
    return dict(version=VERSION,origin=view["dates"][-1],horizon=H,quality=quality,
                estimates=forecast(raw,features(filtered)),weight=0)


def forward(view, previous, stamp):
    """Freeze paired estimates. Start at a close strictly after the recording date."""
    from math import prod
    dates = view["dates"]
    if previous and previous["through"]>=dates[-1]:
        return previous
    pending = previous["pending"] if previous else None
    results = previous["results"] if previous else []
    if pending:
        if pending["origin"] not in dates:
            pending = None  # The price window no longer covers the original forecast.
        else:
            start = next((i for i,d in enumerate(dates) if d>pending["recorded"]),len(dates))
            if start+H<len(dates):
                realized = prod(1+p["value"] for p in view["raw_points"][start+1:start+H+1])-1
                results = results+[pending | dict(start=dates[start],through=dates[start+H],observed=realized)]
                pending = None
    if not pending:
        report = current(view)
        raw = [p["value"] for p in view["raw_points"]]
        history = [prod(1+r for r in raw[j-H:j])-1 for j in range(len(raw),H-1,-H)]
        pending = dict(origin=dates[-1],recorded=stamp.date().isoformat(),
                       forecasts=report["estimates"] | dict(zero=0.,historical=sum(history)/len(history)))
    return dict(version=VERSION,through=dates[-1],pending=pending,results=results)
