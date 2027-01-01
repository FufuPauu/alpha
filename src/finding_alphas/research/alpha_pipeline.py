"""Four-layer causal alpha research pipeline with a paper-only execution boundary."""
from datetime import datetime,time,timezone

import numpy as np

from finding_alphas.db import Jsonb,now
from .alphas import digest
from .autonomy import load_archive, publish_current_research
from .alpha_mining import causal_terminals,discover_formulas,evaluate_formula,rank_ic
from .mining_validation import orthogonalize,maximum_correlation,cpcv_formula_diagnostic,fit_convex_meta,outer_test_gate
from .quant_neural import _torch
from .validation import selection_statistics


PIPELINE_VERSION="causal-four-layer-alpha-3"
PIPELINE_KEY="alpha_pipeline:current"


def run_alpha_pipeline(db, *, budget=128,graph=True,as_of=None):
    cutoff=as_of or now()
    snapshots,histories,market,_=load_archive(db,as_of=cutoff)
    benchmark=histories.get("ACWI",{})
    eligible={s:h for s,h in histories.items() if s!="ACWI" and len(h)>=320}
    symbols=sorted(eligible,key=lambda s:(-len(eligible[s]),s))[:16]
    dates=sorted(set.intersection(set(benchmark),*(set(eligible[s]) for s in symbols))) if symbols else []
    dates=[d for d in dates if d<cutoff.date()]
    graph_available = _torch() is not None if graph and len(dates)>=340 and len(symbols)>=5 else False
    identity=digest(dict(version=PIPELINE_VERSION,budget=budget,graph=graph,graph_available=graph_available,
        data={s:{str(d):eligible[s][d] for d in dates} for s in symbols},benchmark={str(d):benchmark[d] for d in dates}))
    old=db.one("SELECT value FROM app_config WHERE key=%s",("alpha_pipeline:archive:"+identity,))
    if old:
        with db.transaction() as conn:
            publish_current_research(conn, PIPELINE_KEY, old["value"])
        return old["value"]
    base=dict(version=PIPELINE_VERSION,as_of=cutoff.isoformat(),dataset_id=identity,status="RESEARCH_ONLY",
        observations=len(dates),symbols=symbols,formula_budget=budget,operational=False,
        limitations=["Universo observado retrospectivamente; no se afirma cobertura de deslistados ni alpha acreditado.",
            "Residuos y filtros son transformaciones estadísticas, no señal limpia garantizada.",
            "CPCV es un diagnóstico de desarrollo; el test cronológico exterior no se usa para buscar fórmulas.",
            "No se activa un bróker externo ni operativa real; cada compra operativa conserva la validación del gestor."])
    from .qualitative import qualitative_context
    base["qualitative_context"]={s["symbol"]:qualitative_context(s,as_of=cutoff) for s in snapshots if s["symbol"] in symbols}
    if len(dates)<340 or len(symbols)<5:
        report=base|dict(status="INSUFFICIENT_CAUSAL_PANEL",layers={})
        _save(db,identity,report);return report
    p=np.array([[eligible[s][d] for s in symbols] for d in dates],dtype=float)
    reference=np.array([benchmark[d] for d in dates],dtype=float)
    horizon=21
    target=np.full_like(p,np.nan);target[:-horizon]=p[horizon:]/p[:-horizon]-reference[horizon:,None]/reference[:-horizon,None]
    terminals=causal_terminals(p)
    bank=terminals["terminals"]
    ready=np.isfinite(np.stack(list(bank.values()),axis=-1)).all(axis=(1,2))&np.isfinite(target).all(axis=1)
    indices=np.flatnonzero(ready)
    first=int(.60*len(p));second=int(.80*len(p))
    train=indices[indices+horizon+5<first]
    validation=indices[(indices>=first+5)&(indices+horizon+5<second)]
    test=indices[indices>=second+5]
    if min(len(train),len(validation),len(test))<25:
        report=base|dict(status="INSUFFICIENT_PURGED_PIPELINE_SPLIT",layers={},
            split=dict(train=len(train),validation=len(validation),test=len(test)))
        _save(db,identity,report);return report
    def register(formula_id,tree,method):
        spec=dict(id=digest([identity,formula_id,method]),dataset=identity,expression=tree,method=method,
            registered_at=cutoff.isoformat(),state="REGISTERED",training_last_feature=str(dates[int(train[-1])]),
            training_last_label=str(dates[int(train[-1])+horizon]),version=PIPELINE_VERSION)
        db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
            ("alpha_formula_trial:"+spec["id"],Jsonb(spec)))
    from finding_alphas.portfolio.execution_feedback import execution_cost_feedback
    cost_cutoff=datetime.combine(dates[int(train[-1])+horizon],time.max,tzinfo=timezone.utc)
    fills=db.all("SELECT at,symbol,kind,payload FROM paper_event WHERE at<=%s AND kind IN ('BUY','SELL') ORDER BY at,id",(cost_cutoff,))
    cost_feedback=execution_cost_feedback(fills,as_of=cost_cutoff)
    roundtrip=cost_feedback["roundtrip_fraction"]
    discovery=discover_formulas(bank,target,train,budget=budget,register=register)
    count=db.one("""SELECT count(*) AS n FROM app_config WHERE key LIKE 'quant_trial:%%'
        OR key LIKE 'quant_method_trial:%%' OR key LIKE 'alpha_formula_trial:%%'""")["n"]
    accepted=[];signals=[];prior_signals=[];diagnostics=[];cache={}
    bases=[*terminals["factor_bases"],terminals["market_basis"]]
    for candidate in discovery["candidates"][:20]:
        if candidate["training_ic"] is None:continue
        raw=evaluate_formula(candidate["tree"],bank,cache)*candidate["polarity"]
        active_bases=[*bases,*signals]
        variant=digest([candidate["id"],"ORTHOGONAL",[c["id"] for c in accepted]])
        register(variant,candidate["tree"],"TRAIN_ONLY_ORTHOGONAL_VARIANT")
        orthogonal=orthogonalize(raw,active_bases,train)
        if orthogonal is None:continue
        signal=orthogonal["signal"]
        correlation=maximum_correlation(signal,active_bases,validation)
        validation_ic=rank_ic(signal,target,validation)
        cv=cpcv_formula_diagnostic(raw,target,bases,train,horizon=horizon,roundtrip_cost=roundtrip,
            trials=count+24,prior_signals=prior_signals)
        supported=bool(correlation<=.3 and validation_ic is not None and validation_ic>0
                       and cv.get("mean_oof_loss_improvement") is not None and cv["mean_oof_loss_improvement"]>0)
        diagnostics.append(dict(id=candidate["id"],maximum_validation_correlation=correlation,
            validation_ic=validation_ic,research_survivor=supported,cpcv=cv))
        if supported and len(accepted)<6:
            accepted.append(candidate|dict(orthogonal_coefficients=orthogonal["coefficients"],
                prior_signal_ids=[c["id"] for c in accepted],orthogonal_variant=variant))
            signals.append(signal)
            prior_signals.append(raw)
    layers={"features":dict(status="CAUSAL_TERMINALS_AVAILABLE",terminals=list(bank),
        factor_fit_audit=terminals["factor_fit_audit"],hawkes_status="TIMESTAMPED_ORDER_FLOW_REQUIRED"),
        "discovery":dict(status="RESEARCH_SEARCH_COMPLETE",evaluated=discovery["evaluated"],methods=discovery["methods"],
            survivors=len(accepted),correlation_limit=.3,diagnostics=diagnostics),
        "allocation":dict(status="NO_META_ALPHA_TO_ALLOCATE"),
        "execution":dict(status="NO_OPERATIONAL_AUTHORIZATION",broker="EXISTING_PAPER_LEDGER_ONLY",cost_feedback=cost_feedback,
            reinforcement_status="ON_POLICY_EXECUTION_ROLLOUTS_REQUIRED")}
    graph_result=dict(status="PYTORCH_REQUIRED" if graph else "GRAPH_NOT_REQUESTED")
    if graph_available:
        register(digest([identity,"GNN"]),["GRAPH_MODEL",*bank],"GNN_PARALLEL_MODEL")
        from .quant_neural import train_graph_candidate
        graph_result=train_graph_candidate(np.stack(list(bank.values()),axis=-1),bank["return1"],target,train,validation,test,epochs=4)
        artifact=graph_result.pop("artifact",None)
        if artifact:
            artifact_id=digest(dict(dataset=identity,graph=artifact))
            db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                ("alpha_pipeline_model:"+artifact_id,Jsonb(dict(dataset=identity,graph=artifact,
                    symbols=symbols,features=list(bank)))))
            graph_result["artifact_id"]=artifact_id
    layers["discovery"]["graph_candidate"]=graph_result
    if signals:register(digest([identity,"META",[c["id"] for c in accepted]]),["CONVEX_META",*[c["id"] for c in accepted]],"CONVEX_META")
    count=db.one("""SELECT count(*) AS n FROM app_config WHERE key LIKE 'quant_trial:%%'
        OR key LIKE 'quant_method_trial:%%' OR key LIKE 'alpha_formula_trial:%%'""")["n"]
    meta=fit_convex_meta(signals,target,train,costs=[roundtrip]*len(signals))
    if meta["status"]=="FITTED_RESEARCH_META":
        prediction=meta.pop("prediction")
        observed=target[test];estimated=prediction[test]
        mse=float(np.mean((observed-estimated)**2));baseline=float(np.mean(observed**2))
        blocks=[];last=-horizon-1
        for t in test:
            if t<=last+horizon:continue
            positive=np.maximum(0,prediction[t]);weights=positive/max(1e-12,positive.sum()) if positive.sum() else np.zeros(len(symbols))
            blocks.append(float(weights@target[t]-roundtrip*weights.sum()));last=t
        statistic=selection_statistics(blocks,trials=max(1,count))
        outer=outer_test_gate(mse,baseline,blocks,trials=max(1,count))
        # Modulate individual alpha families before ensembling; momentum's
        # relative share can grow when reversal components are attenuated.
        from .quant_regimes import hmm_research
        regime=hmm_research(np.diff(np.log(p),axis=0).mean(axis=1))
        panic=(regime.get("current_probabilities") or {}).get("HIGH_VARIANCE",0.)
        latest=np.stack([s[-1] for s in signals],axis=-1)
        modifiers=[]
        for candidate in accepted:
            expression=str(candidate["tree"])
            reversal=any(name in expression for name in ("reversal5","residual_rank21","haar_short"))
            modifiers.append(max(.1,1-panic) if reversal else 1.)
        scaled=np.clip((latest-meta["center"])/meta["scale"],-5,5)
        mu=scaled@(np.asarray(meta["weights"])*modifiers)
        residual_sd=float(np.std(observed-estimated))
        from finding_alphas.portfolio.allocation import Candidate
        from finding_alphas.portfolio.planning import plan_sequence
        from finding_alphas.portfolio.policy import region_of
        latest_snapshots={s["symbol"]:s for s in snapshots}
        assets=[Candidate(s,region_of((latest_snapshots.get(s) or {}).get("country")) or "UNKNOWN","VALUE",0,
            .1 if region_of((latest_snapshots.get(s) or {}).get("country")) else 0,0) for s in symbols]
        reference_mean=float(np.mean(reference[train+horizon]/reference[train]-1))
        forecasts={s:dict(horizons={"21":dict(approval_state="SHADOW",mean_total_return=float(v+reference_mean),
            mean_active_return=float(v),parameter_standard_error=residual_sd/np.sqrt(max(1,len(test)/horizon)))}) for s,v in zip(symbols,mu)}
        if outer["passed"]:
            allocation=plan_sequence(assets,p[1:]/p[:-1]-1,forecasts,research_only=True,regime=dict(change_probability=panic))
            layers["allocation"]=allocation|dict(meta_alpha={s:float(v) for s,v in zip(symbols,mu)},
                regime_modifiers=modifiers,hmm_probabilities=regime.get("current_probabilities"),
                timing_status="OU_AND_COINTEGRATION_REQUIRE_VALIDATED_SPREAD_AND_PAIRED_EXECUTION")
        else:
            layers["allocation"]=dict(status="META_ALPHA_REJECTED_OUTER_TEST",reasons=outer["reasons"],weights={})
        layers["discovery"]["meta_alpha"]=meta|dict(test_mse=mse,zero_active_return_test_mse=baseline,
            untouched_test_blocks=blocks,selection_statistics=statistic,outer_test=outer)
        artifact=dict(dataset=identity,formulas=accepted,meta=meta,terminal_version=PIPELINE_VERSION,
            training_last_label=str(dates[int(train[-1])+horizon]),test_start=str(dates[int(test[0])]),status="RESEARCH_ONLY")
        artifact_id=digest(artifact)
        db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
            ("alpha_pipeline_model:"+artifact_id,Jsonb(artifact)))
        layers["discovery"]["meta_artifact_id"]=artifact_id
    else:
        layers["discovery"]["meta_alpha"]=meta
    report=base|dict(layers=layers,trials_counted=count,split=dict(train=len(train),validation=len(validation),test=len(test),
        training_last_label=str(dates[int(train[-1])+horizon]),validation_first_feature=str(dates[int(validation[0])]),
        validation_last_label=str(dates[int(validation[-1])+horizon]),
        untouched_test_first_feature=str(dates[int(test[0])])),
        promotion_blockers=["HISTORICAL_UNIVERSE_AND_FULL_LEDGER_POLICY_NOT_VERIFIED", "BROKER_AND_INTRADAY_EVENT_FEED_NOT_CONFIGURED"])
    with db.transaction() as conn:
        conn.execute("""UPDATE app_config SET value=value||%s::jsonb,updated_at=now()
            WHERE key LIKE 'alpha_formula_trial:%%' AND value->>'dataset'=%s AND value->>'state'='REGISTERED'""",
            (Jsonb(dict(state="EVALUATED")),identity))
    _save(db,identity,report)
    return report


def _save(db,identity,report):
    with db.transaction() as conn:
        conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
            ("alpha_pipeline:archive:"+identity,Jsonb(report)))
        publish_current_research(conn, PIPELINE_KEY, report)
