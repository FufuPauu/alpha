"""Bounded Bayesian ridge calibration from immutable, matured forward evidence.

Each model/policy/filter cohort is independent. Chronological validation purges
training labels whose outcome was still unknown at the first validation entry.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from hashlib import sha256
import json
from math import ceil, sqrt

import numpy as np


LEARNING_VERSION = "purged-bayesian-calibration-2"
MODEL_KEY = "manager_learning:current"
MAX_ADJUSTMENT = .025
FEATURES = ("intercept", "score", "upside", "momentum", "annual_vol", "model_dispersion", "p10_upside")
REQUIREMENTS = dict(observations=60, issuers=12, entry_months=9, training=30, validation=15,
                    minimum_relative_mse_gain=.05)
CALIBRATION_MAX_AGE = timedelta(days=7)


def cohort_key(model, policy, signal, filters):
    digest = sha256(json.dumps(filters, sort_keys=True).encode()).hexdigest()[:16]
    return "|".join((model, policy, signal, digest))


def features(signal):
    values = [signal.get(k) for k in FEATURES[1:]]
    if any(v is None or not np.isfinite(v) for v in values):
        return None
    return np.r_[1., np.clip(np.asarray(values)/[.2, .7, .35, .5, 1., .5], -2, 2)]


def _fit(x, y, weights, clusters=None):
    precision = x.T@(weights[:, None]*x)+20*np.eye(x.shape[1])
    beta = np.linalg.solve(precision, x.T@(weights*y))
    variance = max(1e-6, float(np.average((y-x@beta)**2, weights=weights)))
    inverse = np.linalg.solve(precision, np.eye(x.shape[1]))
    covariance = inverse*variance
    if clusters is not None:
        # Add a month-cluster sandwich allowance: many issuers exposed to one
        # market episode must not masquerade as independent parameter evidence.
        grouped = defaultdict(lambda: np.zeros(x.shape[1]))
        for group, row, residual, weight in zip(clusters, x, y-x@beta, weights):
            grouped[group] += row*residual*weight
        scores = np.asarray(list(grouped.values()))
        correction = len(scores)/max(1,len(scores)-1)
        covariance += inverse@(correction*scores.T@scores)@inverse
    return beta, covariance


def validation_diagnostics(rows, baseline_errors, model_errors, horizon):
    """Compare errors with equal weight per entry month and account for overlapping horizons."""
    grouped = defaultdict(list)
    for row, baseline, error in zip(rows, baseline_errors, model_errors):
        year, month = map(int,row["entry"][:7].split("-"))
        grouped[year*12+month].append((baseline,error))
    monthly = {month:np.mean(values,axis=0) for month,values in grouped.items()}
    baseline_mse, model_mse = np.mean(list(monthly.values()),axis=0)
    gain = baseline_mse-model_mse
    centered = {month:losses[0]-losses[1]-gain for month,losses in monthly.items()}
    count = len(monthly)
    lag = min(count-1,max(0,ceil(horizon/21)-1))
    iid_sum = sum(value**2 for value in centered.values())
    # Bartlett weights. Use calendar lags so a gap in observations does not
    # compress the interval. Keep at least the independent-month variance.
    adjusted_sum = iid_sum + 2*sum(
        (1-offset/(lag+1))*sum(v*centered.get(month-offset,0) for month,v in centered.items())
        for offset in range(1,lag+1))
    standard_error = sqrt(max(iid_sum,adjusted_sum)/(count*max(1,count-1)))
    return dict(validation_baseline_mse=float(baseline_mse), validation_model_mse=float(model_mse),
                relative_mse_gain=float(gain/baseline_mse) if baseline_mse>0 else None,
                validation_entry_months=count, validation_hac_lags=lag,
                month_gain_standard_error=standard_error, month_gain_floor=float(gain-2*standard_error))


def train_calibration(evaluation, *, as_of):
    if as_of.tzinfo is None:
        raise ValueError("El aprendizaje necesita fecha con zona horaria.")
    models, rejected = {}, {}
    horizon = evaluation.get("horizon_sessions") or 63
    for cohort in evaluation.get("cohorts", []):
        key = "|".join(str(cohort[k]) for k in ("model_version", "policy_version", "signal_version", "filters_hash"))
        rows = []
        seen, next_exit = set(), {}
        for row in sorted(cohort["outcomes"], key=lambda r: (r["entry"], r["analysis_id"])):
            signal = row.get("frozen_signal") or {}
            vector = features(signal)
            identity = row["analysis_id"]
            issuer = row["issuer_key"]
            if (row["base_currency"] != "EUR" or row.get("benchmark_return") is None or vector is None
                    or row["exit"] >= str(as_of.date()) or row["entry"] <= next_exit.get(issuer, "")
                    or identity in seen or not np.isfinite([row["net_return"], row["benchmark_return"]]).all()):
                continue
            rows.append(row)
            seen.add(identity)
            next_exit[issuer] = row["exit"]
        months = sorted({r["entry"][:7] for r in rows})
        sample = dict(observations=len(rows),issuers=len({r["issuer_key"] for r in rows}),
                      entry_months=len(months),input_observations=len(cohort["outcomes"]))
        if any(sample[metric]<REQUIREMENTS[metric] for metric in ("observations","issuers","entry_months")):
            rejected[key] = sample | dict(status="INSUFFICIENT_MATURE_EVIDENCE")
            continue
        validation_months = set(months[-max(3, len(months)//4):])
        validation = [r for r in rows if r["entry"][:7] in validation_months]
        boundary = min(r["entry"] for r in validation)
        train = [r for r in rows if r["entry"][:7] not in validation_months and r["exit"] < boundary]
        sample.update(training=len(train),validation=len(validation),validation_start=boundary,
                      purged_observations=len(rows)-len(train)-len(validation))
        if len(train)<REQUIREMENTS["training"] or len(validation)<REQUIREMENTS["validation"]:
            rejected[key] = sample | dict(status="INSUFFICIENT_PURGED_VALIDATION")
            continue

        def arrays(sample):
            x = np.asarray([features(r["frozen_signal"]) for r in sample])
            y = np.clip([r["net_return"]-r["benchmark_return"] for r in sample], -.5, .5)
            # Balance months to reduce the influence of a single common market episode.
            counts = Counter(r["entry"][:7] for r in sample)
            weights = np.array([np.exp2(-(as_of.date()-datetime.fromisoformat(r["exit"]).date()).days/365)
                                /counts[r["entry"][:7]] for r in sample])
            weights *= len(sample)/weights.sum()
            return x, y, weights

        x, y, weights = arrays(train)
        beta, _ = _fit(x, y, weights)
        vx, vy, _ = arrays(validation)
        diagnostics = validation_diagnostics(validation,vy**2,(vy-vx@beta)**2,horizon)
        if (diagnostics["month_gain_floor"]<=0
                or (diagnostics["relative_mse_gain"] or 0.)<REQUIREMENTS["minimum_relative_mse_gain"]):
            rejected[key] = sample | diagnostics | dict(status="NO_CHRONOLOGICAL_IMPROVEMENT")
            continue
        x, y, weights = arrays(rows)
        beta, covariance = _fit(x, y, weights, [r["entry"][:7] for r in rows])
        manifest = dict(cohort=key, analysis_ids=[r["analysis_id"] for r in rows],
                        as_of=as_of.isoformat(), version=LEARNING_VERSION)
        identifier = sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
        models[key] = sample | diagnostics | dict(id=identifier, coefficients=beta.tolist(), parameter_covariance=covariance.tolist(),
            positive_active_outcomes=int((y > 0).sum()), nonpositive_active_outcomes=int((y <= 0).sum()),
            validation_observations=len(validation), purged_training_observations=len(train),
            training_last_exit=max(r["exit"] for r in train),
            uncertainty_method="Posterior ridge aproximada más margen sandwich agrupado por mes de entrada",
            manifest=manifest)
    return dict(version=LEARNING_VERSION, fitted_at=as_of.isoformat(),
        status="CALIBRATED" if models else "NO_VALIDATED_CALIBRATION", models=models, rejected_cohorts=rejected,
        horizon_sessions=horizon, max_score_adjustment=MAX_ADJUSTMENT,
        interpretation="Ajuste acotado de utilidad por resultados relativos netos maduros; no acredita alpha del gestor")


def apply_calibration(signal, snapshot, filters, bundle, *, clock):
    from .allocation import POLICY
    from .policy import POLICY_VERSION
    result = dict(signal)
    provenance = dict(version=LEARNING_VERSION, status="NO_COMPATIBLE_CALIBRATION", adjustment=0., raw_score=signal["score"])
    result["learning"] = provenance
    if not bundle or bundle.get("version") != LEARNING_VERSION:
        return result
    fitted = datetime.fromisoformat(bundle["fitted_at"])
    if fitted.tzinfo is None or not timedelta(0) <= clock-fitted <= CALIBRATION_MAX_AGE:
        provenance["status"] = "CALIBRATION_EXPIRED_OR_FUTURE"
        return result
    key = cohort_key(snapshot["version"], POLICY_VERSION, POLICY, filters)
    model = bundle.get("models", {}).get(key)
    vector = features(signal)
    if model is None or vector is None:
        return result
    beta, covariance = np.asarray(model["coefficients"]), np.asarray(model["parameter_covariance"])
    if (beta.shape != vector.shape or covariance.shape != (len(vector), len(vector))
            or not np.isfinite(beta).all() or not np.isfinite(covariance).all()):
        provenance["status"] = "INVALID_CALIBRATION"
        return result
    predicted = float(vector@beta)
    uncertainty = float(np.sqrt(max(0, vector@covariance@vector)))
    evidence = np.sign(predicted)*max(0, abs(predicted)-1.64*uncertainty)
    adjustment = float(np.clip(.25*evidence, -MAX_ADJUSTMENT, MAX_ADJUSTMENT))
    result["score"] = float(np.clip(signal["score"]+adjustment, -.45, .30))
    provenance.update(status="APPLIED", adjustment=result["score"]-signal["score"],
                      proposed_adjustment=adjustment, calibrated_score=result["score"],model_id=model["id"],
                      fitted_at=bundle["fitted_at"], observations=model["observations"],
                      parameter_standard_error=uncertainty)
    return result


def refresh_calibration(db):
    from finding_alphas.db import Jsonb, now
    from finding_alphas.research.outcomes import evaluate_archive
    stamp = now()
    bundle = train_calibration(evaluate_archive(db, as_of=stamp), as_of=stamp)
    with db.transaction() as conn:
        for model in bundle["models"].values():
            archived = model | dict(version=LEARNING_VERSION, fitted_at=bundle["fitted_at"], features=FEATURES)
            conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                         ("manager_learning:model:"+model["id"], Jsonb(archived)))
        conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
                      DO UPDATE SET value=excluded.value,updated_at=now()""", (MODEL_KEY, Jsonb(bundle)))
    return bundle
