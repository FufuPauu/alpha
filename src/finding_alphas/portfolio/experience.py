"""Learning from executed buys, kept separate from research-selection outcomes."""
from copy import deepcopy
from collections import defaultdict
from finding_alphas.db import Jsonb,now
from .learning import CALIBRATION_MAX_AGE, LEARNING_VERSION, MAX_ADJUSTMENT, MODEL_KEY, REQUIREMENTS
from .learning import cohort_key,train_calibration,apply_calibration,FEATURES

KEY="trade_learning:current"
SCOPE="EXECUTED_PAPER_BUYS_WORLD_PROXY_V1"
SALE_KEY="sale_learning:current"
SALE_SCOPES={"ROTATE":"EXECUTED_ROTATION_VS_HOLD_V1","CASH":"EXECUTED_CASH_EXIT_VS_HOLD_V1"}


def lineage(snapshot,filters,scope=SCOPE):
    from .policy import POLICY_VERSION
    from .allocation import POLICY
    version=snapshot["version"]+"@"+scope
    key=cohort_key(version,POLICY_VERSION,POLICY,filters)
    model,policy,signal,filters_hash=key.split("|")
    return dict(model_version=model,policy_version=policy,signal_version=signal,filters_hash=filters_hash,
        scope=scope,cohort=key)


def refresh_trade_learning(db, *, as_of=None):
    stamp=as_of or now();groups={};skipped=defaultdict(int)
    rows=db.all("""SELECT DISTINCT ON (j.event_id) j.event_id,j.symbol,j.document,o.document AS outcome
        FROM trade_journal j JOIN trade_outcome o USING(event_id) WHERE j.side='BUY' AND o.horizon=63
        AND o.version IN ('trade-followup-2','trade-followup-3') AND o.observed_at<=%s AND j.at<=%s
        ORDER BY j.event_id,o.version DESC""",(stamp,stamp))
    for row in rows:
        doc=row["document"];outcome=row["outcome"];origin=doc.get("experience_lineage") or {}
        metrics=(doc.get("decision_context") or {}).get("metrics") or {}
        signal=(metrics.get("trade_learning") or {}).get("input_signal") or metrics
        if origin.get("scope")!=SCOPE or not signal:
            skipped["UNFROZEN_EXPERIENCE_LINEAGE"]+=1;continue
        if doc.get("fees_cents") is None or not doc.get("amount_cents") or outcome.get("benchmark_return") is None:
            skipped["COST_OR_BENCHMARK_NOT_RECORDED"]+=1;continue
        key=origin["cohort"]
        group=groups.setdefault(key,{k:origin[k] for k in ("model_version","policy_version","signal_version","filters_hash")}|dict(outcomes=[]))
        gross=outcome["gross_total_return"]
        cost=min(.05,2*doc["fees_cents"]/doc["amount_cents"]+.002)
        group["outcomes"].append(dict(analysis_id=row["event_id"],issuer_key=doc.get("issuer_key") or row["symbol"],
            entry=outcome["entry"],exit=outcome["exit"],base_currency="EUR",frozen_signal=signal,
            net_return=(1+gross)*(1-cost)-1,benchmark_return=outcome["benchmark_return"]))
    bundle=train_calibration(dict(cohorts=list(groups.values()),horizon_sessions=63),as_of=stamp)
    bundle.update(source=SCOPE,input_trades=len(rows),skipped=dict(skipped),
        interpretation="Calibración separada de operaciones ejecutadas. Coste de salida supuesto, selección de fills y proxy World limitan la generalización; no acredita alpha.")
    with db.transaction() as conn:
        for model in bundle["models"].values():
            conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                         ("trade_learning:model:"+model["id"],Jsonb(model)))
        conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE
            SET value=excluded.value,updated_at=now()""",(KEY,Jsonb(bundle)))
    return bundle


def refresh_sale_learning(db, *, as_of=None):
    from .journal import FOLLOWUP_VERSION

    stamp=as_of or now()
    rows=db.all("""SELECT j.event_id,j.symbol,j.document,o.document AS outcome FROM trade_journal j
        JOIN trade_outcome o USING(event_id) WHERE j.side='SELL' AND o.horizon=63 AND o.version=%s
        AND o.observed_at<=%s AND j.at<=%s ORDER BY j.at,j.event_id""",(FOLLOWUP_VERSION,stamp,stamp))
    groups={}
    for row in rows:
        doc,outcome=row["document"],row["outcome"]
        origin=doc.get("experience_lineage") or {}
        comparison=outcome.get("decision_comparison") or {}
        strategy={"LINKED_ROTATION_VS_HOLD":"ROTATE","SELL_TO_CASH_VS_HOLD":"CASH"}.get(comparison.get("comparison"))
        if not strategy or origin.get("scope") != SALE_SCOPES[strategy] or comparison.get("basis")!="DECISION_MARK":
            continue
        metrics=(doc.get("decision_context") or {}).get("metrics") or {}
        group=groups.setdefault(origin["cohort"],{key:origin[key] for key in
            ("model_version","policy_version","signal_version","filters_hash")}|dict(outcomes=[]))
        group["outcomes"].append(dict(analysis_id=row["event_id"],issuer_key=doc.get("issuer_key") or row["symbol"],
            entry=outcome["entry"],exit=outcome["exit"],base_currency="EUR",
            frozen_signal=metrics,net_return=comparison["advantage_fraction"],benchmark_return=0.))
    bundle=train_calibration(dict(cohorts=list(groups.values()),horizon_sessions=63),as_of=stamp)
    bundle.update(input_sales=sum(len(group["outcomes"]) for group in groups.values()))
    with db.transaction() as conn:
        for model in bundle["models"].values():
            conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                         ("sale_learning:model:"+model["id"],Jsonb(model)))
        conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE
            SET value=excluded.value,updated_at=now()""",(SALE_KEY,Jsonb(bundle)))
    return bundle


def learning_readout(db, filters, *, clock):
    from datetime import datetime
    from finding_alphas.research.service import RESEARCH_VERSION
    from .allocation import POLICY
    from .policy import POLICY_VERSION

    bundles = {row["key"]:row["value"] for row in db.all(
        "SELECT key,value FROM app_config WHERE key=ANY(%s)",([MODEL_KEY,KEY,SALE_KEY],))}
    tracks = []
    for name,key,scope in (("SELECTION",MODEL_KEY,None),("BUY",KEY,SCOPE),
                           ("CASH",SALE_KEY,SALE_SCOPES["CASH"]),("ROTATE",SALE_KEY,SALE_SCOPES["ROTATE"])):
        bundle = bundles.get(key,{})
        model_version = RESEARCH_VERSION if scope is None else RESEARCH_VERSION+"@"+scope
        cohort = cohort_key(model_version,POLICY_VERSION,POLICY,filters)
        models,rejected = bundle.get("models",{}),bundle.get("rejected_cohorts",{})
        model = models.get(cohort)
        rejected_fit = rejected.get(cohort,{})
        fitted = bundle.get("fitted_at")
        status = "AWAITING_EVALUATION"
        if fitted:
            elapsed = clock-datetime.fromisoformat(fitted)
            if bundle.get("version")!=LEARNING_VERSION:
                status = "AWAITING_REEVALUATION"
            elif not 0<=elapsed.total_seconds()<=CALIBRATION_MAX_AGE.total_seconds():
                status = "CALIBRATION_EXPIRED_OR_FUTURE"
            else:
                status = "ACTIVE" if model else rejected_fit.get("status","NO_COMPATIBLE_OUTCOMES")
        fields = ("observations","issuers","entry_months","input_observations","training","validation",
                  "purged_observations","validation_start","validation_baseline_mse","validation_model_mse",
                  "relative_mse_gain","validation_entry_months","validation_hac_lags","month_gain_floor")
        evidence = model or rejected_fit
        tracks.append(dict(name=name,status=status,fitted_at=fitted,metrics={k:evidence.get(k) for k in fields},
                           previous_cohorts=len((models.keys()|rejected.keys())-{cohort})))
    coverage = db.all("""SELECT j.side,count(DISTINCT j.event_id) AS recorded,
        count(DISTINCT j.event_id) FILTER(WHERE o.horizon=21) AS at_21,
        count(DISTINCT j.event_id) FILTER(WHERE o.horizon=63) AS at_63,
        count(DISTINCT j.event_id) FILTER(WHERE o.horizon=252) AS at_252
        FROM trade_journal j LEFT JOIN trade_outcome o ON o.event_id=j.event_id AND o.observed_at<=%s
        WHERE j.at<=%s GROUP BY j.side ORDER BY j.side""",(clock,clock))
    return dict(as_of=clock.isoformat(),version=LEARNING_VERSION,horizon_sessions=63,requirements=REQUIREMENTS,
                max_score_adjustment=MAX_ADJUSTMENT,tracks=tracks,outcome_coverage=coverage)


def sale_feedback(snapshot,signal,filters,bundle,strategy, *, clock):
    adapted=dict(snapshot,version=snapshot["version"]+"@"+SALE_SCOPES[strategy])
    applied=apply_calibration(signal,adapted,filters,bundle,clock=clock)["learning"]
    penalty=max(0.,min(.01,-applied["adjustment"]))
    return dict(status=applied["status"],model_id=applied.get("model_id"),additional_hurdle=penalty)


def apply_experience(signal,snapshot,filters,bundle, *, clock):
    result=deepcopy(signal)
    inputs={k:signal.get(k) for k in FEATURES[1:]}
    provenance=dict(status="NO_VALIDATED_EXECUTED_TRADE_MODEL",adjustment=0.,input_signal=inputs,source=SCOPE)
    result["trade_learning"]=provenance
    if not bundle or bundle.get("source")!=SCOPE:return result
    adapted=dict(snapshot,version=snapshot["version"]+"@"+SCOPE)
    predicted=apply_calibration(signal,adapted,filters,bundle,clock=clock)
    applied=predicted.get("learning") or {}
    if applied.get("status")!="APPLIED":
        provenance["status"]=applied.get("status",provenance["status"]);return result
    proposed=max(-.01,min(.01,applied["adjustment"]))
    research=(signal.get("learning") or {}).get("adjustment",0)
    total=max(-.025,min(.025,research+proposed));effective=total-research
    result["score"]=float(max(-.45,min(.30,signal["score"]+effective)))
    effective=result["score"]-signal["score"]
    provenance.update(status="APPLIED",adjustment=effective,model_id=applied.get("model_id"),observations=applied.get("observations"))
    return result
