"""Persistent research lifecycle: register every trial, evaluate, archive, promote."""
from collections import defaultdict

import numpy as np

from finding_alphas.db import Jsonb,now
from .alphas import ALPHA_VERSION,HYPOTHESES,alpha_manifest,digest,neutralized_signals
from .evaluation import dated_price_history, evaluate_frozen
from .forecasts import FORECAST_VERSION,HORIZONS,FAMILIES,fit_horizon
from .validation import nonoverlapping_interval_count, selection_statistics, benjamini_hochberg
from .cross_section import MODEL_KEY as CROSS_SECTION_KEY, PENALTIES, VERSION as CROSS_SECTION_VERSION, fit_cross_section


LAB_KEY="quant_lab:current"
FORECAST_KEY="quant_forecast:current"
LAB_VERSION="autonomous-research-2"


def publish_current_research(conn, key, report):
    cutoff = report.get("as_of") or report["fitted_at"]
    conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
        DO UPDATE SET value=excluded.value,updated_at=now()
        WHERE coalesce(app_config.value->>'as_of', app_config.value->>'fitted_at')::timestamptz
            <= %s::timestamptz
           OR coalesce(app_config.value->>'as_of', app_config.value->>'fitted_at') IS NULL""",
        (key, Jsonb(report), cutoff))


def load_archive(db, *, as_of, include_decisions=True):
    from .financial_hub_pipeline import MODEL_PIPELINE_READY
    if not MODEL_PIPELINE_READY and not db.settings.offline_replay:
        raise RuntimeError("Quant research paused until Financial Hub MCP inputs are mapped and audited.")
    with db.transaction() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        snapshots=conn.execute("""SELECT snapshot FROM analysis WHERE as_of<=%s
            AND snapshot->'selection_evidence'->>'eligible'='true' ORDER BY as_of,id""",(as_of,)).fetchall()
        captures=conn.execute("""SELECT DISTINCT ON(symbol) symbol,id,at,document FROM evaluation_capture
            WHERE at<=%s AND document->>'base_currency'='EUR'
            ORDER BY symbol,at DESC,id DESC""",(as_of,)).fetchall()
        decisions=conn.execute("""SELECT d.*,r.at FROM manager_decision d JOIN manager_run r ON r.id=d.run_id
            WHERE r.at<=%s ORDER BY r.at,d.symbol""",(as_of,)).fetchall() if include_decisions else []
    histories,market={},{}
    for row in captures:
        doc=row["document"]
        prices=dated_price_history(doc.get("prices"),through=as_of.date())
        execution=dated_price_history(doc.get("execution_prices"),through=as_of.date())
        histories[row["symbol"]]=prices
        market[row["symbol"]]=dict(execution_prices={str(d):p for d,p in execution.items()},
            research_prices={str(d):p for d,p in prices.items()},
            execution_fx=doc.get("execution_fx",{}),
            quotation_currency=doc.get("quotation_currency"),
            actions=doc.get("corporate_actions",[]),execution_basis=doc.get("execution_basis","UNVERIFIED"),
            corporate_actions_complete=doc.get("corporate_actions_complete",False))
    return [r["snapshot"] for r in snapshots],histories,market,decisions


def _hypothesis_trials(rows):
    groups=defaultdict(list)
    for row in rows:
        groups[row["entry"]].append(row)
    returns=defaultdict(list)
    intervals=defaultdict(list)
    for entry,group in sorted(groups.items()):
        manifest={r["analysis_id"]:r["alpha"] for r in group if r.get("alpha")}
        cross=neutralized_signals(list(manifest.values()))
        for name in HYPOTHESES:
            available=[(cross[r["analysis_id"]]["hypotheses"][name],r) for r in group
                       if r["analysis_id"] in cross and cross[r["analysis_id"]]["hypotheses"][name] is not None
                       and r.get("benchmark_return") is not None]
            if len(available)<5:
                continue
            ranked=sorted(available,key=lambda p:(-p[0],p[1]["analysis_id"]))
            chosen=[r for _,r in ranked[:max(1,len(ranked)//5)]]
            returns[name].append(float(np.mean([r["net_return"]-r["benchmark_return"] for r in chosen])))
            intervals[name].append((entry, max(row["exit"] for row in chosen)))
    return {name:dict(block_returns=values,statistics=selection_statistics(values,trials=len(HYPOTHESES),
                      independent_blocks=nonoverlapping_interval_count(intervals[name])))
            for name,values in returns.items()}


def run_research(db, *, as_of=None,run_replay=True):
    cutoff=as_of or now()
    snapshots,histories,market,decisions=load_archive(db,as_of=cutoff)
    from .data_evidence import journal_signals,forward_evidence_status
    provenance=journal_signals(db,snapshots,as_of=cutoff)
    benchmark=histories.get("ACWI",{})
    manifests={s["id"]:alpha_manifest(s,s["selection_evidence"]["available_at"]) for s in snapshots}
    # The application's catalog is not a historical delisting/universe database.
    # A flag from an arbitrary request must never certify this evidence.
    universe_verified=False
    evidence_by_cohort={}
    datasets=[]
    for horizon in HORIZONS:
        evaluation=evaluate_frozen(snapshots,histories,as_of=cutoff,horizon=horizon,
                                   benchmark=benchmark,base_currency="EUR")
        for cohort in evaluation["cohorts"]:
            key="|".join(str(cohort[k]) for k in ("model_version","policy_version","signal_version","filters_hash"))
            rows=[r|dict(alpha=manifests.get(r["analysis_id"])) for r in cohort["outcomes"]]
            datasets.append((key,horizon,rows))
            evidence_by_cohort[(key,horizon)]=forward_evidence_status(cohort)
    dataset_id=digest(dict(version=LAB_VERSION,features=ALPHA_VERSION,
        inputs=[dict(cohort=k,horizon=h,rows=[(r["analysis_id"],r["entry"],r["exit"],r["gross_return"],
            r.get("benchmark_return"),(r.get("alpha") or {}).get("hash")) for r in rows]) for k,h,rows in datasets],
        captures={s:digest({str(d):v for d,v in p.items()}) for s,p in histories.items()}))
    results=[]
    registered=[]
    for key,horizon,rows in datasets:
        for family in (*FAMILIES,*HYPOTHESES):
            identity=digest(dict(dataset=dataset_id,cohort=key,horizon=horizon,hypothesis=family,version=LAB_VERSION))
            trial_key="quant_trial:"+identity
            specification=dict(id=identity,dataset_id=dataset_id,cohort=key,horizon_sessions=horizon,
                hypothesis=family,registered_at=cutoff.isoformat(),state="REGISTERED",observations=len(rows),version=LAB_VERSION)
            db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",(trial_key,Jsonb(specification)))
            registered.append((trial_key,specification))
    cross_rows = {}
    for _, horizon, rows in datasets:
        if horizon != 21:
            continue
        for row in rows:
            if row.get("alpha") and row.get("symbol"):
                day = row["alpha"]["available_at"][:10]
                key = day, row["symbol"]
                cross_rows.setdefault(key, row | dict(entry=day))
    if cross_rows:
        for penalty in PENALTIES:
            spec = dict(dataset_id=dataset_id,version=CROSS_SECTION_VERSION,horizon_sessions=21,
                hypothesis="SECTOR_RIDGE_AND_PLATT", penalty=penalty)
            trial = digest(spec)
            db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                ("quant_trial:cross:"+trial,Jsonb(spec|dict(id=trial, observations=len(cross_rows), state="REGISTERED",
                    registered_at=cutoff.isoformat()))))
    count=db.one("""SELECT count(*) AS n FROM app_config WHERE key LIKE 'quant_trial:%%'
        OR key LIKE 'quant_method_trial:%%' OR key LIKE 'alpha_formula_trial:%%'""")["n"]
    cross_section = fit_cross_section(list(cross_rows.values()), as_of=cutoff, other_trials=max(0,count-len(PENALTIES)))
    for key,horizon,rows in datasets:
        evidence=evidence_by_cohort[(key,horizon)]
        fitted=fit_horizon(rows,horizon=horizon,as_of=cutoff,total_trials=max(1,count),universe_verified=universe_verified,
            conditional_scope_verified=evidence["verified"])
        fitted["data_evidence"]=evidence
        fitted.update(cohort=key,hypotheses=_hypothesis_trials(rows))
        results.append(fitted)
    pvalues=[r.get("selection_statistics",{}).get("one_sided_p",1.) for r in results]
    qvalues=benjamini_hochberg(pvalues)
    approved={}
    for result,qvalue in zip(results,qvalues):
        result["multiple_testing_qvalue"]=qvalue
        if result.get("model"):
            if qvalue>.05:
                result["model"]["status"]="SHADOW";result["status"]="SHADOW_VALIDATED"
                result.setdefault("rejection_reasons",[]).append("MULTIPLE_TESTING_GATE")
            if result["model"]["status"]=="APPROVED":
                approved[f"{result['cohort']}|{result['horizon_sessions']}"]=result["model"]
    from finding_alphas.portfolio.attribution import decision_feedback
    feedback_by_horizon={str(h):decision_feedback(decisions,histories,benchmark,as_of=cutoff,horizon=h) for h in HORIZONS}
    feedback=feedback_by_horizon["21"]
    replay=None
    shadow_replays={}
    if run_replay:
        from finding_alphas.portfolio.replay import replay_manager
        eligible_market={s:p for s,p in market.items() if s!="ACWI" and p["execution_prices"]}
        scope_verified=bool(evidence_by_cohort and all(e["verified"] for e in evidence_by_cohort.values()))
        replay=replay_manager(snapshots,eligible_market,benchmark=benchmark,end=cutoff.date(),universe_verified=scope_verified)
        if any(rows for _,_,rows in datasets) and replay["curve"]:
            from .forecasts import rolling_shadow_forecaster
            by_cohort={(key,horizon):rows for key,horizon,rows in datasets}
            for family in FAMILIES:
                shadow=replay_manager(snapshots,eligible_market,benchmark=benchmark,end=cutoff.date(),
                    universe_verified=scope_verified,
                    forecast_provider=rolling_shadow_forecaster(by_cohort,family=family))
                shadow_replays[family]={k:shadow[k] for k in ("status","total_return","forecast_driven_decisions",
                    "forecast_usage","execution_inputs_verified","curve","blocked")}
                shadow_replays[family]["incremental_return_vs_base"]=shadow["total_return"]-replay["total_return"]
    # Signal statistics alone cannot authorize a full-manager forecast policy.
    # The present catalog lacks a point-in-time universe, and the ledger replay
    # must also be complete before any future approval route can publish models.
    for result in results:
        key = f"{result['cohort']}|{result['horizon_sessions']}"
        model = approved.get(key)
        if not model:
            continue
        candidate_replay = shadow_replays.get(model["family"], {})
        if not replay or replay["status"] != "COMPLETE_VERIFIED_INPUTS":
            reason = "FULL_MANAGER_REPLAY_NOT_VERIFIED"
        elif result["horizon_sessions"] not in (21, 63):
            # The current decision replay consumes only these horizons.
            reason = "FORECAST_HORIZON_NOT_REPLAYED"
        elif (not candidate_replay.get("execution_inputs_verified")
              or not candidate_replay.get("forecast_usage", {}).get(key)):
            reason = "FORECAST_REPLAY_WITH_DECISIONS_NOT_VERIFIED"
        else:
            continue
        del approved[key]
        model["status"]="SHADOW"
        result["status"]="SHADOW_VALIDATED"
        result.setdefault("rejection_reasons",[]).append(reason)
    for result in results:
        if result.get("model"):
            model=result["model"]
            model["id"]=digest({k:v for k,v in model.items() if k!="id"})
    document=dict(version=LAB_VERSION,as_of=cutoff.isoformat(),dataset_id=dataset_id,
        status="APPROVED_MODELS_AVAILABLE" if approved else "RESEARCH_WITHOUT_APPROVED_MODELS",
        archived_eligible_dossiers=len(snapshots),outcome_captures=len(histories),trials_registered=len(registered),
        total_trials_counted=count,results=results,feedback=feedback,feedback_by_horizon=feedback_by_horizon,
        replay=replay,shadow_replays=shadow_replays,
        universe_verified=False,signal_provenance=provenance,approved_models=len(approved),
        cross_section={k:v for k,v in cross_section.items() if k!="model"},
        promotion_policy="Outer test + purga/embargo + DSR + FDR + universo y replay certificados; caducidad siete días",
        capabilities=dict(hypotheses=list(HYPOTHESES),families=list(FAMILIES),horizons=list(HORIZONS)))
    monitoring={key:value for feedback in feedback_by_horizon.values() for key,value in feedback["monitoring"].items()}
    forecast=dict(version=FORECAST_VERSION,fitted_at=cutoff.isoformat(),approved_models=approved,dataset_id=dataset_id,
                  monitoring=monitoring)
    lookup={(r["cohort"],r["horizon_sessions"]):r for r in results}
    with db.transaction() as conn:
        conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE
            SET value=excluded.value,updated_at=now() WHERE app_config.value->>'input_kind' IS DISTINCT FROM 'HISTORICAL_PIT'
            AND app_config.value->>'fitted_at' <= excluded.value->>'fitted_at'""", (CROSS_SECTION_KEY, Jsonb(cross_section)))
        for key,specification in registered:
            result=lookup.get((specification["cohort"],specification["horizon_sessions"]),{})
            # Specifications are fixed; reruns of the same dataset keep their original record.
            completed=specification|dict(state="EVALUATED",status=result.get("status"),
                multiple_testing_qvalue=result.get("multiple_testing_qvalue"))
            conn.execute("UPDATE app_config SET value=%s,updated_at=now() WHERE key=%s AND value->>'state'='REGISTERED'",
                         (Jsonb(completed),key))
        for result in results:
            model=result.get("model")
            if model:
                conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                             ("quant_model:"+model["id"],Jsonb(model)))
        for key,value in (("quant_lab:archive:"+dataset_id,document),(LAB_KEY,document),(FORECAST_KEY,forecast)):
            if key.startswith("quant_lab:archive:"):
                conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",(key,Jsonb(value)))
            else:
                publish_current_research(conn,key,value)
    return document
