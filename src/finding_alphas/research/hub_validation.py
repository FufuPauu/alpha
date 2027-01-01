"""Read-only, paired price forecast audit. No portfolio or model writes."""
from datetime import datetime
from hashlib import sha256
from math import isclose, isfinite, prod, sqrt
from statistics import mean
from threading import Lock
from time import monotonic

from .hub_committee import H, MODELS, consensus
from . import hub_challengers as candidate
from .hub_inputs import decode
from .hub_neural import calibrated, error_patterns
from .hub_online import committee_forecast, fit
from .service import RESEARCH_VERSION, canonical

VOTERS = ("quantitative", "heuristic", "stochastic", "probabilistic")


def replay(view,prepared=None):
    """Expand training window, score each future raw return exactly once."""
    from statistics import stdev
    net = calibrated(view)
    shadow = error_patterns(net)
    raw = [p["value"] for p in view["raw_points"]]
    original,clipped,_ = prepared if prepared is not None else candidate.prepare(view)
    hidden = [candidate.features(x) for x in (clipped,original,view["model_values"])]
    rows, state = [], None
    for index, fold in enumerate(net["folds"]):
        end = (5+index)*H
        realized = prod(1+x for x in raw[end:end+H])-1
        if (view["dates"][end-1] != fold["origin"] or view["dates"][end+H-1] != fold["through"]
                or not isclose(realized,fold["realized"],abs_tol=1e-12)):
            raise ValueError("Horizonte o retorno observado incoherente")
        past = dict(model_values=view["model_values"][:end])
        votes = {k:MODELS[k](past)["estimate"] for k in VOTERS}
        gross = consensus(votes)
        history = [prod(1+r for r in raw[j-H:j])-1 for j in range(H,end+1,H)]
        vote = dict(gross=gross,penalty=2*stdev(history)/sqrt(len(history)))
        adjusted = committee_forecast(vote)
        # Isolated recurrence. Never load the production network or its future weights.
        trace = past | dict(dates=view["dates"][:end],raw_points=view["raw_points"][:end])
        state = fit(dict(id=fold["origin"],isin="replay",company=dict(listing_id=0),
                         reporting_currency="local",filter_trace=trace,
                         pre_delivery_audit=dict(agent_synthesis=vote)),state)
        forecasts = dict(zero=0.,historical=mean(history),committee=gross,adjusted=adjusted,
                         shadow=shadow["folds"][index]["published"],online=state["estimate"],**votes)
        for k in votes:
            forecasts["without_"+k] = consensus({name:v for name,v in votes.items() if name!=k})
        forecasts.update(candidate.forecast(original[:end],hidden[0]))
        for label,x in zip(("raw","legacy"),hidden[1:]):
            alternative = candidate.forecast(original[:end],x)
            for model in ("online_v2","shadow_v2"):
                forecasts[label+"_"+model] = alternative[model]
        if not all(isfinite(x) and abs(x)<1e100 for x in [realized,*forecasts.values()]):
            raise ValueError("Retorno fuera del rango numérico")
        rows.append(dict(origin=fold["origin"],through=fold["through"],observed=realized,forecasts=forecasts))
    return rows


def metrics(rows):
    result = {}
    for key in rows[0]["forecasts"]:
        errors = [r["forecasts"][key]-r["observed"] for r in rows]
        result[key] = dict(mse=mean(x*x for x in errors),mae=mean(map(abs,errors)),bias=mean(errors))
    return result


def summarize(series):
    """Equal listing weights, including in the leave-one-vote-out comparison."""
    if not series:
        return {}
    def avg(key,field="mse"):
        return mean(s["metrics"][key][field] for s in series)
    reference = min(avg("zero"),avg("historical"))
    summary = {}
    for key in series[0]["metrics"]:
        if key.startswith(("without_","raw_","legacy_")):
            continue
        mse = avg(key)
        summary[key] = dict(rmse=sqrt(mse),mae=avg(key,"mae"),bias=avg(key,"bias"),
                            skill=1-mse/reference if reference else None,
                            wins=sum(s["metrics"][key]["mse"] < min(s["metrics"][b]["mse"]
                                     for b in ("zero","historical")) for s in series),
                            contribution=sqrt(avg("without_"+key))-sqrt(avg("committee")) if key in VOTERS else None)
    for key,prior in (("shadow_v2","shadow"),("online_v2","online"),("heuristic_v2","heuristic")):
        if key not in summary or prior not in summary:
            continue
        summary[key]["vs_prior"] = 1-avg(key)/avg(prior) if avg(prior) else None
        if key!="heuristic_v2":
            summary[key]["filters"] = dict(raw=sqrt(avg("raw_"+key)),legacy=sqrt(avg("legacy_"+key)),
                                            clipped=sqrt(avg(key)))
    return summary


def evaluate(row):
    doc = row["doc"]
    partial = row["partial"]
    if not partial and sha256(canonical(doc).encode()).hexdigest()!=row["digest"]:
        raise ValueError("Huella del informe incorrecta")
    source = doc if partial else doc["financial_hub_mcp"]
    stamp = datetime.fromisoformat(source["as_of" if partial else "captured_at"])
    profile,_,_,_,_,view = decode(source["captures"],row["symbol"],stamp,modern=True,
                                   allow_partial=True,sector_models=True,forward_inputs=True)
    if not partial and (doc["filter_trace"]!=view or profile["listing_id"]!=doc["company"]["listing_id"]):
        raise ValueError("El histórico difiere de las capturas MCP")
    return profile["listing_id"],view


def audit(db):
    from ..db import now
    # Select one report per symbol before loading the large JSON documents.
    rows = db.all("""WITH candidates AS (
        SELECT symbol,id,as_of AS stamp,false AS partial FROM analysis
        WHERE snapshot->>'version'=%s AND as_of<=now()
        UNION ALL
        SELECT result->>'symbol',id,created_at,true FROM job WHERE kind='research' AND state='DONE'
          AND result->>'status'='PRICE_ONLY' AND created_at<=now())
        SELECT DISTINCT ON(symbol) * FROM candidates ORDER BY symbol,stamp DESC,id DESC""",(RESEARCH_VERSION,))
    series,excluded,seen = [],[],set()
    for row in sorted(rows,key=lambda r:r["stamp"],reverse=True):
        symbol = row["symbol"]
        sql = ("SELECT result AS doc FROM job WHERE id=%s" if row["partial"] else
               "SELECT snapshot AS doc,snapshot_hash AS digest FROM analysis WHERE id=%s")
        try:
            listing,view = evaluate(row | db.one(sql,(row["id"],)))
            if not listing or listing in seen:
                raise ValueError("Cotización repetida o sin identidad")
            prepared = candidate.prepare(view)
            blocks = replay(view,prepared)
            series.append(dict(symbol=symbol,listing=listing,partial=row["partial"],id=str(row["id"]),
                               quality=prepared[2],candidate=candidate.current(view),
                               flagged=view["outlier_count"],sessions=len(view["dates"]),
                               metrics=metrics(blocks),blocks=blocks))
            seen.add(listing)
        except (ValueError,TypeError,KeyError,IndexError,ArithmeticError,OSError) as exc:
            excluded.append(dict(symbol=symbol,reason=str(exc)[:160] if isinstance(exc,ValueError)
                                 else "Archivo incompleto o cálculo inválido"))
    recent = [dict(metrics=metrics(s["blocks"][-4:])) for s in series]
    trials = db.all("SELECT value FROM app_config WHERE key LIKE %s",("hub_trial:"+candidate.VERSION+":%",))
    matured = [t["value"]["results"] for t in trials if t["value"]["results"]]
    live = dict(tracked=len(trials),blocks=sum(map(len,matured)),
                models=summarize([dict(metrics=metrics(rows)) for rows in matured]))
    return dict(at=now().isoformat(),version=RESEARCH_VERSION,candidate_version=candidate.VERSION,
                live=live,
                horizon=H,series=series,excluded=excluded,
                recent=summarize(recent),full=summarize([s for s in series if not s["partial"]]),
                models=summarize(series),blocks=sum(len(s["blocks"]) for s in series),
                partial=sum(s["partial"] for s in series))


def cached_audit(db):
    lock = Lock()
    result, until = None, 0.
    def read():
        nonlocal result,until
        with lock:
            if monotonic()>=until:
                result = audit(db)
                until = monotonic()+900
            return result
    return read
