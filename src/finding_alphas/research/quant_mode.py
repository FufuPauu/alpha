"""Registered quant experiments on observed EUR data, isolated from live orders."""
from datetime import date, datetime, timedelta

import numpy as np

from finding_alphas.db import Jsonb,now
from finding_alphas.adapters.http import Http,SourceError
from .alphas import digest
from .autonomy import load_archive, publish_current_research
from .quant_statistics import scan_cointegration,rmt_covariance,svd_residuals,spectral_features
from .quant_regimes import hmm_research
from .quant_execution import fractional_kelly,almgren_chriss,hawkes_exponential
from .quant_neural import TEMPORAL_FAMILIES, _torch
from .quant_panel import common_panel
from .quant_benchmarks import BENCHMARK_METHODS, numerical_packages, technical_indicators, time_series_models, compare_allocations
from .intelligence import catalyst_records, catalyst_study


QUANT_MODE_VERSION="registered-quant-mode-5"
QUANT_MODE_KEY="quant_mode:current"
NUMERICAL_MODE_KEY="quant_mode:numerical:current"
METHODS=("COINTEGRATION_OU","HMM","FRACTIONAL_KELLY","SVD_PCA","ALMGREN_CHRISS",
         "HAWKES","FFT_HAAR",*TEMPORAL_FAMILIES,"DQN","RMT",*BENCHMARK_METHODS)
NEURAL_METHODS=(*TEMPORAL_FAMILIES,"DQN")


def run_quant_mode(db, *, neural=True,event_packet=None,as_of=None):
    cutoff=as_of or now()
    current_key=QUANT_MODE_KEY if neural else NUMERICAL_MODE_KEY
    snapshots,histories,market,_=load_archive(db,as_of=cutoff,include_decisions=False)
    symbols,dates,values,panel_engine=common_panel({s:h for s,h in histories.items() if s!="ACWI"},through=cutoff.date())
    pool = {symbol:dict(zip(dates,values[:,i])) for i,symbol in enumerate(symbols)}
    packages = numerical_packages()
    events=catalyst_records(snapshots,as_of=cutoff)
    catalysts=catalyst_study(events,histories,histories.get("ACWI",{}),as_of=cutoff)
    neural_available = _torch() is not None if neural and len(dates) >= 320 else False
    identity=digest(dict(version=QUANT_MODE_VERSION,neural=neural,
        neural_available=neural_available,as_of_day=str(cutoff.date()),packages=packages,catalysts=digest(catalysts),
        sessions=[str(day) for day in dates],symbols=symbols,values=values.tolist(),event_packet=event_packet))
    existing=db.one("SELECT value FROM app_config WHERE key=%s",("quant_mode:archive:"+identity,))
    if existing and datetime.fromisoformat(existing["value"]["as_of"])<=cutoff:
        with db.transaction() as conn:
            publish_current_research(conn, current_key, existing["value"])
        return existing["value"]
    registered = [method for method in METHODS if neural_available or method not in NEURAL_METHODS]
    for method in registered:
        specification=dict(id=digest([identity,method]),dataset=identity,method=method,
            version=QUANT_MODE_VERSION,state="REGISTERED",registered_at=cutoff.isoformat())
        db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
            ("quant_method_trial:"+specification["id"],Jsonb(specification)))
    methods={name:dict(status="INSUFFICIENT_COMMON_DAILY_HISTORY") for name in METHODS}
    if not neural:
        for name in NEURAL_METHODS:
            methods[name] = dict(status="NEURAL_RESEARCH_NOT_REQUESTED")
    elif len(dates) < 320:
        for name in NEURAL_METHODS:
            methods[name] = dict(status="INSUFFICIENT_TEMPORAL_DATA", required_sessions=320)
    elif not neural_available:
        for name in NEURAL_METHODS:
            methods[name] = dict(status="PYTORCH_REQUIRED")
    if len(dates)>=240 and symbols:
        returns=values[1:]/values[:-1]-1
        if not np.isfinite(values).all() or (values<=0).any() or not np.isfinite(returns).all():
            raise ValueError("Histórico quant inválido.")
        methods["COINTEGRATION_OU"]=scan_cointegration({s:pool[s] for s in symbols})
        train_end = len(returns)-min(63,len(returns)//4)
        basket = returns.mean(axis=1)
        methods["TA_LIB"] = technical_indicators(symbols,values,dates[-1])
        methods.update(time_series_models(basket[:train_end],basket[train_end:]))
        count = min(16,len(symbols))
        methods.update(compare_allocations(symbols[:count],returns[:train_end,:count],values[train_end:,:count]))
        for name in ("ARIMA","GARCH","PYPFOPT","RISKFOLIO"):
            methods[name].update(train_end=str(dates[train_end]),test_start=str(dates[train_end+1]),
                                 test_end=str(dates[-1]),test_intervals=len(returns)-train_end)
        methods["HMM"]=hmm_research(returns.mean(axis=1))
        methods["FRACTIONAL_KELLY"]=fractional_kelly(returns)
        methods["SVD_PCA"]=svd_residuals(returns,components=min(3,max(1,len(symbols)-1)))
        # Keep residual vectors in the archived model; the UI needs summaries.
        residuals=methods["SVD_PCA"].pop("residuals",[])
        residual_id=digest(dict(dataset=identity,residuals=residuals))
        db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
            ("quant_mode_model:"+residual_id,Jsonb(dict(dataset=identity,residuals=residuals))))
        methods["SVD_PCA"]["artifact_id"]=residual_id
        methods["RMT"]=rmt_covariance(returns)
        methods["FFT_HAAR"]=dict(status="RESEARCH_FEATURES",assets={s:spectral_features(np.log(values[:,i])) for i,s in enumerate(symbols)})
        methods["ALMGREN_CHRISS"]=almgren_chriss(1000,intervals=12,unit_eur=100)
        methods["ALMGREN_CHRISS"]["example_only"]=True
        if neural_available:
            from .quant_neural import train_temporal_quantiles,train_dqn
            temporal_symbols = symbols[:12]
            sequence=train_temporal_quantiles(values[:,:len(temporal_symbols)],dates,epochs=4,max_train=2048)
            artifacts=sequence.pop("artifacts",{})
            manifest=sequence.pop("train_sample_manifest",[])
            for family in TEMPORAL_FAMILIES:
                family_result=next((r for r in sequence.get("models",[]) if r["family"]==family),{})
                record={k:v for k,v in sequence.items() if k != "models"} | family_result
                record.update(status=family_result.get("state", sequence["status"]), symbols=temporal_symbols)
                if family in artifacts:
                    artifact=dict(dataset=identity,model=artifacts[family],sample_manifest=manifest,
                                  symbols=temporal_symbols,diagnostics=record)
                    artifact_id=digest(artifact)
                    db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                        ("quant_mode_model:"+artifact_id,Jsonb(artifact)))
                    record["artifact_id"] = artifact_id
                methods[family]=record
            reinforcement=train_dqn(returns.mean(axis=1),epochs=2,steps_limit=1200)
            artifact=reinforcement.pop("artifact",None)
            if artifact:
                artifact_id=digest(dict(dataset=identity,model=artifact))
                db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                    ("quant_mode_model:"+artifact_id,Jsonb(dict(dataset=identity,model=artifact))))
                reinforcement["artifact_id"]=artifact_id
            methods["DQN"]=reinforcement
    methods["HAWKES"]=hawkes_exponential((event_packet or {}).get("times",[]),
        end_time=(event_packet or {}).get("end_time"),provenance=(event_packet or {}).get("provenance"))
    from .factor_sources import french_factors,macro_vintage,economic_factor_exposures
    http=Http(db)
    try:
        packet=french_factors(http,as_of=cutoff)
        fx=next(({date.fromisoformat(d):v for d,v in m.get("execution_fx",{}).items()} for s,m in market.items()
            if m.get("quotation_currency")=="USD" and m.get("execution_fx")),None)
        economic=economic_factor_exposures(pool,packet,fx=fx)
    except (SourceError,ValueError,ImportError) as exc:
        economic=dict(status="ECONOMIC_FACTOR_INPUT_UNAVAILABLE",reason=type(exc).__name__)
    macro={}
    vintage_day = cutoff.date()-timedelta(days=1)
    for series in ("DGS10","BAMLH0A0HYM2"):
        try:
            capture=macro_vintage(http,series,vintage=vintage_day)
            rows=capture.pop("rows",{})
            if rows:
                vintage_id=digest(dict(series=series,vintage=str(vintage_day),rows={str(d):v for d,v in rows.items()}))
                db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                    ("macro_vintage:"+vintage_id,Jsonb(capture|dict(rows={str(d):v for d,v in rows.items()}))))
                capture["artifact_id"]=vintage_id;capture["observations"]=len(rows)
            macro[series]=capture
        except SourceError as exc:
            macro[series]=dict(status="VINTAGE_INPUT_UNAVAILABLE",reason=type(exc).__name__)
    report=dict(version=QUANT_MODE_VERSION,dataset_id=identity,as_of=cutoff.isoformat(),status="RESEARCH_ONLY",
        observations=len(dates),symbols=symbols,panel_engine=panel_engine,packages=packages,neural_requested=neural,
        methods=methods,economic_factors=economic,macro_vintages=macro,
        catalysts=catalysts,
        operating_policy="LONG_ONLY_NO_LEVERAGE_UNCHANGED; quant experiments cannot authorize orders",
        limitations=["Cierres diarios; sin datos de ticks, libro Level 2 ni préstamo de títulos verificado.",
            "No se infiere una rentabilidad objetivo a partir de complejidad matemática."])
    with db.transaction() as conn:
        for method in registered:
            key="quant_method_trial:"+digest([identity,method])
            conn.execute("""UPDATE app_config SET value=value||%s::jsonb,updated_at=now()
                WHERE key=%s AND value->>'state'='REGISTERED'""",
                (Jsonb(dict(state="EVALUATED",status=methods[method].get("status"))),key))
        conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
            ("quant_mode:archive:"+identity,Jsonb(report)))
        publish_current_research(conn, current_key, report)
    return report
