"""Horizon-specific conditional forecasts with independent temporal validation."""
from collections import Counter,defaultdict
from datetime import datetime,timedelta

import numpy as np

from .alphas import FEATURE_NAMES,digest
from .validation import nonoverlapping_interval_count, purged_split, selection_statistics


FORECAST_VERSION = "conditional-horizon-4"
HORIZONS = (21,63,252)
FAMILIES = ("LINEAR", "INTERACTIONS", "RESIDUAL_MLP")


def _matrix(rows, transform=None, *, family="LINEAR"):
    raw = np.asarray([[r["alpha"]["values"].get(k) if r["alpha"]["values"].get(k) is not None else np.nan
                       for k in FEATURE_NAMES] for r in rows],dtype=float)
    missing = ~np.isfinite(raw)
    if transform is None:
        medians,scales = [],[]
        for j in range(raw.shape[1]):
            values = raw[np.isfinite(raw[:,j]),j]
            median = float(np.median(values)) if len(values) else 0.
            scale = max(float(np.std(values)) if len(values) else 0.,1e-6)
            medians.append(median)
            scales.append(scale)
        transform = dict(medians=medians,scales=scales)
    clean = np.where(missing,np.asarray(transform["medians"]),raw)
    z = np.clip((clean-transform["medians"])/transform["scales"],-4,4)
    columns = [np.ones((len(rows),1)),z,missing.astype(float)]
    if family == "INTERACTIONS":
        names = {k:i for i,k in enumerate(FEATURE_NAMES)}
        pairs = [("valuation_upside","roic"),("drawdown","cash_margin"),
                 ("momentum_63","volatility"),("earnings_yield","operating_margin")]
        columns.append(np.column_stack([z[:,names[a]]*z[:,names[b]] for a,b in pairs]))
    return np.concatenate(columns,axis=1),transform


def _fit(rows,family):
    x, transform = _matrix(rows,family=family)
    target = np.clip([r["gross_return"]-r["benchmark_return"] for r in rows],-.8,.8)
    counts = Counter(r["entry"][:7] for r in rows)
    weights = np.array([1/counts[r["entry"][:7]] for r in rows])
    weights *= len(rows)/weights.sum()
    penalty = 30*np.eye(x.shape[1])
    precision = x.T@(weights[:,None]*x)+penalty
    beta = np.linalg.solve(precision,x.T@(weights*target))
    inverse = np.linalg.solve(precision,np.eye(len(beta)))
    residual = target-x@beta
    noise = max(1e-6,float(np.average(residual**2,weights=weights)))
    groups = defaultdict(lambda: np.zeros(len(beta)))
    for r,row,e,w in zip(rows,x,residual,weights):
        groups[r["entry"][:7]] += row*e*w
    scores = np.asarray(list(groups.values()))
    uncertainty = inverse*noise+inverse@(scores.T@scores)@inverse
    model = dict(family=family,coefficients=beta.tolist(),transform=transform,
        parameter_covariance=uncertainty.tolist(),benchmark_mean=float(np.mean([r["benchmark_return"] for r in rows])),
        training_last_exit=max(r["exit"] for r in rows),training_observations=len(rows))
    if family == "RESIDUAL_MLP":
        from .neural_forecast import fit_residuals
        model["neural"] = fit_residuals(x[:,1:],residual,weights,[r["entry"][:7] for r in rows])
    return model


def _predict(model,rows):
    x,_ = _matrix(rows,model["transform"],family=model["family"])
    prediction=x@np.asarray(model["coefficients"])
    if model["family"] == "RESIDUAL_MLP":
        from .neural_forecast import predict_residuals
        correction,_=predict_residuals(model["neural"],x[:,1:])
        prediction+=correction
    return prediction


def _standard_error(model,rows):
    x,_=_matrix(rows,model["transform"],family=model["family"])
    variance=np.maximum(0,np.einsum("ij,jk,ik->i",x,np.asarray(model["parameter_covariance"]),x))
    if model["family"] == "RESIDUAL_MLP":
        from .neural_forecast import predict_residuals
        _,dispersion=predict_residuals(model["neural"],x[:,1:])
        variance+=dispersion**2
    return np.sqrt(variance)


def _eligible_rows(rows, cutoff):
    eligible = []
    next_exit = {}
    for row in sorted(rows,key=lambda r:(r["entry"],r["analysis_id"])):
        issuer = row["issuer_key"]
        values = [row.get(key) for key in ("gross_return", "net_return", "benchmark_return")]
        if (not row["entry"] < row["exit"] < cutoff or row.get("base_currency") != "EUR"
                or not row.get("alpha")
                or row["alpha"].get("coverage",0) < .5
                or row["entry"] <= next_exit.get(issuer,"")
                or any(value is None for value in values) or not np.isfinite(values).all()):
            continue
        eligible.append(row)
        next_exit[issuer] = row["exit"]
    return eligible


def fit_horizon(rows, *, horizon, as_of, total_trials, universe_verified=False,conditional_scope_verified=False):
    eligible = _eligible_rows(rows, str(as_of.date()))
    train,validation,test = purged_split(eligible,validation_months=max(4,int(np.ceil(horizon/21))+3),test_months=12)
    base = dict(version=FORECAST_VERSION,horizon_sessions=horizon,observations=len(eligible),
        train_observations=len(train),validation_observations=len(validation),test_observations=len(test),
        universe_verified=universe_verified,candidates=[],status="INSUFFICIENT_PURGED_HISTORY")
    if (len(train) < 60 or len(validation) < 20 or len(test) < 20
            or len({r["issuer_key"] for r in eligible}) < 12):
        return base
    # Choose family on validation only; outer test cannot choose or tune a family.
    candidates = []
    unavailable = []
    actual = np.array([r["gross_return"]-r["benchmark_return"] for r in validation])
    for family in FAMILIES:
        if family == "RESIDUAL_MLP" and (len(train)<180 or len({r["entry"][:7] for r in train})<12):
            continue
        try:
            model = _fit(train,family)
        except ValueError:
            if family != "RESIDUAL_MLP":
                raise
            unavailable.append(dict(family=family,status="NEURAL_FIT_UNAVAILABLE"))
            continue
        predicted = _predict(model,validation)
        loss = float(np.mean((actual-predicted)**2))
        candidates.append(dict(family=family,validation_mse=loss,model=model))
    winner = min(candidates,key=lambda c:(c["validation_mse"],c["family"]))
    test_prediction = _predict(winner["model"],test)
    test_actual = np.array([r["gross_return"]-r["benchmark_return"] for r in test])
    residual = test_actual-test_prediction
    baseline_mse,model_mse = float(np.mean(test_actual**2)),float(np.mean(residual**2))
    blocks = defaultdict(list)
    for row,predicted in zip(test,test_prediction):
        # Match benchmark exposure to the invested signal, including flat cases.
        active = float(row["net_return"]-row["benchmark_return"]) if predicted > 0 else 0.
        blocks[row["entry"][:7]].append((row["entry"], row["exit"], active))
    block_returns = [float(np.mean([value for _, _, value in block])) for _, block in sorted(blocks.items())]
    intervals = [(min(entry for entry, _, _ in block), max(exit_date for _, exit_date, _ in block))
                 for block in blocks.values()]
    independent_blocks = nonoverlapping_interval_count(intervals)
    statistics = selection_statistics(block_returns,trials=total_trials,independent_blocks=independent_blocks)
    improvement = baseline_mse > 0 and model_mse < .95*baseline_mse
    approved = bool(improvement and statistics.get("deflated_sharpe_probability",0) is not None
                    and (statistics.get("deflated_sharpe_probability") or 0) >= .95
                    and (universe_verified or conditional_scope_verified))
    final_rows = eligible
    final_refit_failed = False
    try:
        final_model = _fit(final_rows,winner["family"])
    except ValueError:
        if winner["family"] != "RESIDUAL_MLP":
            raise
        final_model = winner["model"]
        final_rows = train
        approved = False
        final_refit_failed = True
    # Independent outer residuals calibrate an empirical interval, without a
    # claim of exchangeability when a new market regime appears.
    final_model.update(residual_quantiles=np.quantile(residual,[.05,.50,.95]).tolist(),
        test_residuals=residual.tolist(),test_first_entry=min(r["entry"] for r in test),
        selection_training_last_exit=winner["model"]["training_last_exit"],
        validation_first_entry=min(r["entry"] for r in validation),
        fitted_at=as_of.isoformat(),horizon_sessions=horizon,version=FORECAST_VERSION,
        feature_names=list(FEATURE_NAMES),return_basis="GROSS_TOTAL_RETURN_BEFORE_TRADING_COSTS",
        evidence_scope="FULL_HISTORICAL_UNIVERSE" if universe_verified else "RECORDED_ELIGIBLE_SIGNALS_ONLY",
        status="APPROVED" if approved else "SHADOW",
        manifest=dict(analysis_ids=[r["analysis_id"] for r in final_rows],
            feature_hashes=[r["alpha"]["hash"] for r in final_rows],horizon=horizon))
    final_model["id"] = digest(final_model)
    return base | dict(status="APPROVED" if approved else "SHADOW_VALIDATED",model=final_model,
        candidates=[{k:v for k,v in c.items() if k != "model"} for c in candidates]+unavailable,
        outer_baseline_mse=baseline_mse,outer_model_mse=model_mse,
        outer_blocks=block_returns,outer_nonoverlapping_blocks=independent_blocks,selection_statistics=statistics,
        rejection_reasons=(["UNIVERSE_NOT_POINT_IN_TIME_VERIFIED"] if not (universe_verified or conditional_scope_verified) else [])
            + ([] if improvement else ["NO_OUTER_LOSS_IMPROVEMENT"])
            + (["NEURAL_FINAL_REFIT_UNAVAILABLE"] if final_refit_failed else [])
            + ([] if approved else ["SELECTION_EVIDENCE_NOT_APPROVED"]))


def predict_horizons(manifest,bundle, *, clock, cohort):
    result = dict(version=FORECAST_VERSION,status="NO_APPROVED_FORECAST",horizons={})
    if not bundle or bundle.get("version") != FORECAST_VERSION:
        return result
    if datetime.fromisoformat(manifest["available_at"]) > clock:
        return result | dict(status="FEATURES_NOT_AVAILABLE")
    row = dict(alpha=manifest)
    rejected = []
    for horizon in HORIZONS:
        model = bundle.get("approved_models",{}).get(f"{cohort}|{horizon}")
        if not model or model.get("status") != "APPROVED":
            continue
        fitted = datetime.fromisoformat(model["fitted_at"])
        if fitted.tzinfo is None or not timedelta(0) <= clock-fitted <= timedelta(days=7):
            continue
        prediction = float(_predict(model,[row])[0])
        se = float(_standard_error(model,[row])[0])
        lower,median,upper = model["residual_quantiles"]
        monitor_key=f"{cohort}|{model['family']}|{horizon}"
        monitor=bundle.get("monitoring",{}).get(monitor_key,{})
        scale=1.
        if monitor.get("status")=="MONITORED":
            scale=float(np.clip(monitor.get("uncertainty_multiplier",1),1,3))
            prediction+=float(np.clip(monitor.get("optimism_correction",0),-.03,0))
            se*=scale
        total = prediction+model["benchmark_mean"]
        bounds = (prediction+median+(lower-median)*scale,prediction+median,prediction+median+(upper-median)*scale)
        limit = {21:.50,63:1.,252:2.}[horizon]
        if (not np.isfinite([prediction,total,se,*bounds]).all() or not -1 <= total <= limit
                or abs(prediction)>limit or se<0 or bounds!=tuple(sorted(bounds))):
            rejected.append(horizon)
            continue
        result["horizons"][str(horizon)] = dict(model_id=model["id"],sessions=horizon,
            approval_state="APPROVED",family=model["family"],return_basis=model["return_basis"],
            monitor_key=monitor_key,feedback_uncertainty_multiplier=scale,
            mean_active_return=prediction,mean_total_return=total,
            p05_active=bounds[0],p50_active=bounds[1],p95_active=bounds[2],
            parameter_standard_error=se,available_at=model["fitted_at"],
            interval_basis="Cuantiles empíricos del error en el test posterior; cobertura no garantizada bajo cambio de régimen")
    if result["horizons"]:
        result["status"] = "APPROVED_FORECAST_AVAILABLE"
    elif rejected:
        result["status"] = "FORECAST_OUT_OF_RANGE"
    if rejected:
        result["rejected_horizons"] = rejected
    return result


def rolling_shadow_forecaster(datasets, *, family):
    """Experimental replays refit using only labels completed before each decision.

    This callable never publishes a live model. A final fit from today's archive
    is never replayed backwards over the data that trained it.
    """
    if family not in FAMILIES:
        raise ValueError("Familia experimental desconocida.")
    cache={}
    def forecast(snapshot,clock):
        from .alphas import alpha_manifest
        from finding_alphas.portfolio.learning import cohort_key
        frozen=snapshot.get("selection_evidence") or {}
        key=cohort_key(snapshot["version"],frozen.get("policy_version", "UNKNOWN"),
            frozen.get("signal_version","UNKNOWN"),frozen.get("filters",{}))
        result=dict(status="SHADOW_ONLY",cohort=key,horizons={})
        for horizon in (21,63):
            slot=(key,horizon,clock.strftime("%Y-%m"))
            if slot not in cache:
                past=_eligible_rows(datasets.get((key,horizon),[]),str(clock.date()))
                minimum,months=(180,12) if family=="RESIDUAL_MLP" else (60,6)
                if len(past)>=minimum and len({r["entry"][:7] for r in past})>=months:
                    try:
                        model=_fit(past,family)
                    except ValueError:
                        if family != "RESIDUAL_MLP":
                            raise
                        cache[slot] = None
                        continue
                    model.update(fitted_at=clock.isoformat(),id=digest(dict(family=family,horizon=horizon,
                        analysis_ids=[r["analysis_id"] for r in past],at=clock.isoformat())),
                        available_last_label=max(r["exit"] for r in past))
                    cache[slot]=model
                else:
                    cache[slot]=None
            model=cache[slot]
            if not model:
                continue
            if datetime.fromisoformat(model["fitted_at"])>clock:
                continue
            available=frozen.get("available_at") or snapshot["as_of"]
            manifest=alpha_manifest(snapshot,available)
            row=dict(alpha=manifest)
            predicted=float(_predict(model,[row])[0])
            se=float(_standard_error(model,[row])[0])
            result["horizons"][str(horizon)]=dict(approval_state="SHADOW",sessions=horizon,
                mean_total_return=predicted+model["benchmark_mean"],mean_active_return=predicted,
                parameter_standard_error=se,model_id=model["id"],available_at=model["fitted_at"],
                latest_training_label=model["available_last_label"])
        return result
    return forecast
