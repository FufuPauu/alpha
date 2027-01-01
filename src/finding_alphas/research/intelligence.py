"""Information-value queues, evolving business parameters and disclosed-event studies."""
from bisect import bisect_right
from collections import Counter,defaultdict
from datetime import datetime

import numpy as np
from scipy.stats import norm


def information_value(snapshot, *, deployable_cents=55_000,threshold=.30):
    v=(snapshot or {}).get("valuation") or {}
    mean=v.get("upside")
    width=(v.get("uncertainty") or {}).get("relative_interval_width")
    if mean is None or not np.isfinite(mean) or width is None or not np.isfinite(width) or width<=0:
        return dict(status="UNCERTAINTY_NOT_IDENTIFIED",score=0.,value_proxy_cents=0)
    mean=float(np.clip(mean,-.65,.70));prior_sd=float(np.clip(width/2.5631,.02,1.))
    # A hypothetical independent review has observation noise equal to prior sd.
    # This is an information-acquisition proxy, not a predicted stock return.
    posterior_mean_sd=prior_sd/np.sqrt(2)
    distance=mean-threshold
    z=distance/posterior_mean_sd
    expected_positive=posterior_mean_sd*norm.pdf(z)+distance*norm.cdf(z)
    value=max(0,float(expected_positive-max(0,distance)))
    integrity=(snapshot.get("controls") or {}).get("conflicting_fields")
    score=float(np.clip(value/.10,0,1))*(.25 if integrity else 1)
    return dict(status="MODEL_BASED_QUEUE_PROXY",score=score,value_proxy_cents=int(max(0,deployable_cents)*min(.1,value)),
        assumed_information_noise=prior_sd,
        interpretation="Valor esperado de resolver incertidumbre de valoración cerca de una decisión, con ruido supuesto; no beneficio esperado")


def business_state(snapshot, *, peers=()):
    if (snapshot.get("valuation") or {}).get("method")=="RESIDUAL_INCOME":
        return dict(status="INDUSTRIAL_STATE_NOT_APPLICABLE")
    annual=[]
    for raw in snapshot.get("annual") or []:
        values=raw.get("values") or raw
        period=raw.get("period_end") or raw.get("fiscal_end")
        if not period or str(period)[:10]>snapshot["as_of"][:10] or raw.get("balance") in {"FAIL","CONFLICT"}:
            continue
        annual.append(dict(revenue=values.get("revenue"),
            operating_income=values.get("ebit",values.get("operating_income")),fiscal_end=str(period),
            currency=raw.get("currency") or snapshot.get("reporting_currency")))
    annual.sort(key=lambda r:r["fiscal_end"])
    observed=[]
    previous=None
    for row in annual:
        revenue=row.get("revenue");operating=row.get("operating_income")
        if revenue is None or operating is None or not np.isfinite([revenue,operating]).all() or revenue<=0:
            continue
        if previous and previous.get("revenue",0)>0:
            try:
                gap=(datetime.fromisoformat(str(row["fiscal_end"]))-datetime.fromisoformat(str(previous["fiscal_end"]))).days/365.25
            except (ValueError,KeyError,TypeError):
                previous=row;continue
            if .8<=gap<=1.2 and row.get("currency")==previous.get("currency"):
                observed.append([float(np.clip(revenue/previous["revenue"]-1,-.8,.8)),float(np.clip(operating/revenue,-.5,.8))])
        previous=row
    if len(observed)<3:
        return dict(status="INSUFFICIENT_COMPARABLE_BUSINESS_YEARS",observations=len(observed))
    x=np.asarray(observed)
    as_of=datetime.fromisoformat(snapshot["as_of"])
    peer_states=[p["business_state"] for p in peers if (p.get("business_state") or {}).get("status")=="FILTERED"
        and p.get("sector")==snapshot.get("sector") and datetime.fromisoformat(p["as_of"])<=as_of]
    mean=np.median(x,axis=0)
    if len(peer_states)>=8:
        shared=np.mean([[p["growth"],p["operating_margin"]] for p in peer_states],axis=0)
        mean=.5*mean+.5*shared
    covariance=np.diag([.10**2,.08**2])
    empirical=np.atleast_2d(np.cov(x,rowvar=False))
    noise=.5*empirical+.5*np.diag(np.diag(empirical))+np.diag([.02**2,.01**2])
    process=np.diag([.02**2,.01**2])
    for observation in x:
        predicted=covariance+process
        gain=np.linalg.solve((predicted+noise).T,predicted.T).T
        mean=mean+gain@(observation-mean)
        covariance=(np.eye(2)-gain)@predicted
        covariance=(covariance+covariance.T)/2
    return dict(version="hierarchical-business-state-1",status="FILTERED",growth=float(mean[0]),
        operating_margin=float(mean[1]),growth_sd=float(np.sqrt(max(0,covariance[0,0]))),
        covariance=covariance.tolist(),observations=len(x),peer_observations=len(peer_states),
        interpretation="Filtro lineal de crecimiento y margen con covarianza regularizada; candidato de investigación, sin alterar el DCF operativo")


def catalyst_records(snapshots, *, as_of):
    records={}
    for snapshot in sorted(snapshots,key=lambda s:s["as_of"]):
        available=datetime.fromisoformat(snapshot["as_of"])
        if available>as_of:
            continue
        for filing in snapshot.get("filings") or []:
            source=filing.get("url")
            if not source or not filing.get("date") or filing["date"]>str(as_of.date()):
                continue
            key=(snapshot["symbol"],source)
            records.setdefault(key,dict(symbol=snapshot["symbol"],source=source,form=filing.get("form"),
                date=filing["date"],observed_at=available.isoformat(),items=filing.get("items"),
                classification="CORPORATE_DISCLOSURE_CONTENT_NOT_VERIFIED"))
    return list(records.values())


def catalyst_study(events,histories,benchmark, *, as_of,horizon=126,active_threshold=.10):
    outcomes=[];skipped=Counter();next_available={}
    for event in sorted(events,key=lambda e:(e["observed_at"],e["symbol"],e["source"])):
        symbol=event["symbol"]
        # Use the time the system actually obtained the disclosure, rather than
        # pretending a late-downloaded report was available to an earlier policy.
        day=datetime.fromisoformat(event["observed_at"]).date()
        prices=histories.get(symbol,{})
        days=sorted(d for d,p in prices.items() if d<=as_of.date() and p>0 and benchmark.get(d,0)>0)
        first=bisect_right(days,day)
        if first>=len(days) or (days[first]-day).days>7:
            skipped["MISSING_ENTRY"]+=1;continue
        if days[first]<=next_available.get(symbol,day):
            skipped["OVERLAPPING_ISSUER_EVENT"]+=1;continue
        stop=min(len(days)-1,first+horizon)
        if stop-first<5:
            skipped["INSUFFICIENT_FOLLOWUP"]+=1;continue
        active=np.array([prices[d]/prices[days[first]]-benchmark[d]/benchmark[days[first]] for d in days[first:stop+1]])
        hit=np.flatnonzero(active>=active_threshold)
        duration=int(hit[0]) if len(hit) else stop-first
        outcomes.append(dict(symbol=symbol,source=event["source"],form=event["form"],
            duration_intervals=duration,event_observed=bool(len(hit)),followup_intervals=stop-first,
            terminal_active_return=float(active[-1])))
        next_available[symbol]=days[stop]
    survival=1.;curve=[]
    for duration in sorted({r["duration_intervals"] for r in outcomes}):
        at_risk=sum(r["duration_intervals"]>=duration for r in outcomes)
        hits=sum(r["duration_intervals"]==duration and r["event_observed"] for r in outcomes)
        survival*=1-hits/at_risk if at_risk else 1
        curve.append(dict(interval=duration,at_risk=at_risk,hits=hits,survival=float(survival)))
    return dict(status="DESCRIPTIVE_CENSORED_EVENT_STUDY" if outcomes else "INSUFFICIENT_FOLLOWUP",
        events=len(events),observations=len(outcomes),active_threshold=active_threshold,horizon=horizon,
        survival_curve=curve,outcomes=outcomes,skipped=dict(skipped),
        interpretation="Kaplan-Meier del tiempo hasta superar un umbral relativo, con censura; no identifica causalidad ni tiempo hasta valor intrínseco")
