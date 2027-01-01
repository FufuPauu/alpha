"""Sector-relative signals, calibrated threshold forecasts and return ranking."""
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np
from scipy.special import expit
from scipy.stats import rankdata, spearmanr
from sklearn.linear_model import LogisticRegression, Ridge

from .alphas import FEATURE_NAMES, digest
from .validation import interval_folds, overfitting_probability, selection_statistics


VERSION = "sector-percentile-platt-1"
MODEL_KEY = "quant_cross_section:current"
PENALTIES = (1., 10., 100.)


def sector_matrix(rows, *, features=FEATURE_NAMES, min_peers=3):
    groups = defaultdict(list)
    for i, row in enumerate(rows):
        sector = row["alpha"].get("sector")
        if sector and sector.lower() not in {"unknown", "n/a", "unclassified"}:
            groups[row["entry"], sector.lower()].append(i)
    raw = np.asarray([[row["alpha"]["values"].get(k) for k in features] for row in rows], dtype=float)
    out = np.full((len(rows), len(features)), np.nan)
    for indices in groups.values():
        for j in range(len(features)):
            cohort = [i for i in indices if np.isfinite(raw[i, j])]
            if len(cohort) >= min_peers:
                out[cohort, j] = (rankdata(raw[cohort, j]) - .5) / len(cohort) - .5
    observed = np.isfinite(out)
    return np.c_[np.where(observed, out, 0.), ~observed], observed.any(axis=1), groups


def _fit(x, y, active, train, calibration, penalty):
    if len(train) < 50 or len(calibration) < 25 or len(np.unique(y[train])) < 2 or len(np.unique(y[calibration])) < 2:
        return None
    use = train[np.isfinite(active[train])]
    if len(use) < 35:
        return None
    ranker = Ridge(alpha=penalty).fit(x[use], active[use])
    return _fit_probability(x, y, train, calibration, penalty) | dict(
        ranking=ranker.coef_.tolist(), ranking_intercept=float(ranker.intercept_))


def _fit_probability(x, y, train, calibration, penalty):
    classifier = LogisticRegression(C=1/penalty, max_iter=600).fit(x[train], y[train])
    platt = LogisticRegression(C=10., max_iter=600).fit(
        classifier.decision_function(x[calibration]).reshape(-1, 1), y[calibration])
    return dict(logistic=classifier.coef_[0].tolist(), logistic_intercept=float(classifier.intercept_[0]),
        platt_slope=float(platt.coef_[0, 0]), platt_intercept=float(platt.intercept_[0]),
        calibration_prevalence=float(y[calibration].mean()))


def _probability(model, x):
    logits = x @ model["logistic"] + model["logistic_intercept"]
    return expit(model["platt_slope"] * logits + model["platt_intercept"])


def _predict(model, x):
    return _probability(model, x), x @ model["ranking"] + model["ranking_intercept"]


def _training_split(rows, indices, usable, embargo):
    days = sorted({rows[i]["entry"] for i in indices})
    if len(days) < 10 + embargo:
        return np.array([], dtype=int), np.array([], dtype=int)
    split = int(len(days) * .75)
    if split <= embargo:
        return np.array([], dtype=int), np.array([], dtype=int)
    boundary = days[split - embargo]
    train = [i for i in indices if usable[i] and rows[i]["exit"] < boundary]
    calibration = [i for i in indices if usable[i] and rows[i]["entry"] >= days[split]]
    return np.asarray(train, dtype=int), np.asarray(calibration, dtype=int)


def _reliability(y, probability):
    bins = np.minimum(9, (probability * 10).astype(int))
    return [dict(lower=k/10, upper=(k+1)/10, count=int(mask.sum()),
                 mean_probability=float(probability[mask].mean()), observed_frequency=float(y[mask].mean()))
            for k in range(10) if (mask := bins == k).any()]


def fit_cross_section(rows, *, as_of, horizon=21, threshold=.02, embargo=5,
                      features=FEATURE_NAMES, inputs_verified=False, other_trials=0):
    """Walk-forward selection uses development only. The final block is untouched."""
    if not np.isfinite(threshold) or not -1 < threshold or horizon < 1 or embargo < 0:
        raise ValueError("Protocolo de predicción inválido.")
    # Keep immature and incomplete peers in the normalization cohort. Outcomes
    # cannot decide which companies were visible in a historical cross-section.
    rows = [r for r in rows if r["entry"] < str(as_of.date())]
    base = dict(version=VERSION, fitted_at=as_of.isoformat(), horizon_sessions=horizon,
                threshold=threshold, status="INSUFFICIENT_SECTOR_HISTORY", observations=len(rows),
                inputs_verified=bool(inputs_verified), features=list(features), trials_registered=len(PENALTIES))
    if not rows:
        return base
    keys = [(r["entry"], r["symbol"]) for r in rows]
    if len(set(keys)) != len(keys):
        raise ValueError("El panel debe contener un registro por símbolo y sesión.")
    if any(r["entry"] > r["exit"] or datetime.fromisoformat(r["alpha"]["available_at"]).date().isoformat() > r["entry"] for r in rows):
        raise ValueError("Disponibilidad de características o intervalo de etiqueta inválido.")
    x, usable, groups = sector_matrix(rows, features=features)
    gross = np.asarray([r.get("gross_return") if r["exit"] < str(as_of.date()) else None for r in rows], dtype=float)
    net = np.asarray([r.get("net_return") if r["exit"] < str(as_of.date()) else None for r in rows], dtype=float)
    active = np.full(len(rows), np.nan)
    for indices in groups.values():
        if len(indices) >= 3 and np.isfinite(gross[indices]).all():
            active[indices] = gross[indices] - gross[indices].mean()
    valid = usable & np.isfinite(gross)
    y = gross > threshold
    mature = np.flatnonzero(np.isfinite(gross))
    sample = [rows[i] for i in mature]
    splits = [(mature[tr], mature[te]) for tr, te in interval_folds(sample, embargo=embargo, forward=True)]
    if len(splits) < 3:
        return base
    development, (train_outer, test_outer) = splits[:-1], splits[-1]
    diagnostics = []
    evaluated = {penalty: {} for penalty in PENALTIES}
    for tr, te in development:
        train, calibrate = _training_split(rows, tr, valid, embargo)
        selected = te[valid[te]]
        if not len(selected):
            continue
        models = [_fit(x, y, active, train, calibrate, p) for p in PENALTIES]
        if any(m is None for m in models):
            continue
        for penalty, model in zip(PENALTIES, models):
            probabilities, scores = _predict(model, x[selected])
            evaluated[penalty].update(zip(selected, zip(probabilities, scores)))
        diagnostics.append(dict(train_last_exit=max(rows[i]["exit"] for i in train),
            calibration_first_entry=min(rows[i]["entry"] for i in calibrate),
            calibration_last_exit=max(rows[i]["exit"] for i in calibrate),
            test_first_entry=min(rows[i]["entry"] for i in te), observations=len(selected)))
    indices = sorted(evaluated[PENALTIES[0]])
    if len(indices) < 40:
        return base | dict(walk_forward=diagnostics)
    days = defaultdict(list)
    for i in indices:
        days[rows[i]["entry"]].append(i)
    trial_returns = []
    last_exit = ""
    for day, group in sorted(days.items()):
        if day <= last_exit or len(group) < 3 or not np.isfinite(net[group]).all():
            continue
        k = max(1, len(group)//5)
        trial_returns.append([float(np.mean(net[sorted(group, key=lambda i: (-preds[i][1], rows[i]["symbol"]))[:k]]))
                              for preds in evaluated.values()])
        last_exit = max(rows[i]["exit"] for i in group)
    pbo = overfitting_probability(trial_returns)
    losses = {p: float(np.mean([(v[0]-int(y[i]))**2 for i, v in scores.items()])) for p, scores in evaluated.items()}
    winner = min(losses, key=losses.get)
    train, calibrate = _training_split(rows, train_outer, valid, embargo)
    model = _fit(x, y, active, train, calibrate, winner)
    test = test_outer[valid[test_outer]]
    if model is None or len(test) < 25:
        return base | dict(walk_forward=diagnostics, pbo=pbo)
    probabilities, ranking = _predict(model, x[test])
    actual, known = y[test], np.isfinite(active[test])
    brier = float(np.mean((probabilities-actual)**2))
    baseline = float(np.mean((model["calibration_prevalence"]-actual)**2))
    ic = []
    rank_by_index = dict(zip(test, ranking))
    for group in groups.values():
        members = [i for i in group if i in rank_by_index and np.isfinite(active[i])]
        if len(members) >= 3:
            predicted = [rank_by_index[i] for i in members]
            if np.ptp(predicted) and np.ptp(active[members]):
                ic.append(float(spearmanr(predicted, active[members]).statistic))
    correlation = float(np.mean(ic)) if ic and known.any() else None
    outer_days = defaultdict(list)
    for i, prediction in zip(test, ranking):
        outer_days[rows[i]["entry"]].append((i, prediction))
    ordered = []
    last_exit = ""
    for day, group in sorted(outer_days.items()):
        if day <= last_exit or len(group) < 3 or not all(np.isfinite(net[i]) for i, _ in group):
            continue
        chosen = sorted(group, key=lambda item: (-item[1], rows[item[0]]["symbol"]))[:max(1, len(group)//5)]
        ordered.append(float(np.mean([net[i] for i, _ in chosen])))
        last_exit = max(rows[i]["exit"] for i, _ in group)
    dsr = selection_statistics(ordered, trials=len(PENALTIES)+other_trials)
    gates = dict(verified_pit=bool(inputs_verified), brier_improved=brier < baseline,
                 positive_rank_ic=correlation is not None and correlation > 0,
                 dsr=(dsr.get("deflated_sharpe_probability") or 0) >= .95,
                 pbo=pbo["probability"] is not None and pbo["probability"] <= .20)
    barrier = np.array([(r.get("triple_barrier") or {}).get("outcome", "") for r in rows])
    labelled = (barrier != "") & (barrier != "AMBIGUOUS_STOP_FIRST")
    took_profit = barrier == "TAKE"
    t1,t2,t3 = (part[labelled[part]] for part in (train,calibrate,test))
    barrier_report = None
    if len(t1) >= 50 and len(t2) >= 25 and len(t3) >= 25 and all(len(np.unique(took_profit[t])) == 2 for t in (t1,t2)):
        barrier_model = _fit_probability(x, took_profit, t1, t2, 10.)
        chance = _probability(barrier_model, x[t3])
        model["triple_barrier"] = barrier_model
        barrier_report = dict(status="SHADOW", observations=len(t3), brier=float(np.mean((chance-took_profit[t3])**2)),
            reliability=_reliability(took_profit[t3], chance), ambiguous_bars=int((barrier=="AMBIGUOUS_STOP_FIRST").sum()))
    development_sample = [rows[i] for i in train_outer]
    purged_counts = []
    for tr, te in interval_folds(development_sample, embargo=embargo):
        tr, te = train_outer[tr], train_outer[te]
        train_k, calibration_k = _training_split(rows, tr, valid, embargo)
        model_k = _fit(x, y, active, train_k, calibration_k, winner)
        test_k = te[valid[te]]
        purged_counts.append(dict(train=len(train_k), calibration=len(calibration_k), test=len(test_k),
            brier=float(np.mean((_predict(model_k, x[test_k])[0]-y[test_k])**2))
                if model_k and len(test_k) else None))
    package = base | dict(status="APPROVED" if all(gates.values()) else "SHADOW", gates=gates,
        walk_forward=diagnostics, purged_kfold=purged_counts, outer_test_first=min(rows[i]["entry"] for i in test),
        outer_test_observations=len(test), brier=brier, brier_baseline=baseline,
        reliability=_reliability(actual, probabilities), rank_ic=correlation, rank_ic_cohorts=len(ic),
        deflated_sharpe=dsr, pbo=pbo, penalty=winner, model=model,triple_barrier=barrier_report,
        training_last_exit=max(rows[i]["exit"] for i in train), calibration_last_exit=max(rows[i]["exit"] for i in calibrate),
        validation_brier=[dict(penalty=p, brier=loss) for p, loss in losses.items()])
    return package | dict(id=digest(package))


def predict_cross_section(rows, bundle, *, clock):
    if not rows or not bundle or bundle.get("version") != VERSION or "model" not in bundle:
        return {}
    fitted = datetime.fromisoformat(bundle["fitted_at"])
    if not timedelta(0) <= clock-fitted <= timedelta(days=7):
        return {}
    timely = [r for r in rows if datetime.fromisoformat(r["alpha"]["available_at"]) <= clock]
    if not timely:
        return {}
    x, usable, _ = sector_matrix(timely, features=bundle["features"])
    probabilities, ranks = _predict(bundle["model"], x)
    barrier_model = bundle["model"].get("triple_barrier")
    barrier = _probability(barrier_model, x) if barrier_model else [None]*len(timely)
    return {row["symbol"]: dict(status=bundle["status"], model_id=bundle["id"], probability=float(p),
                horizon_sessions=bundle["horizon_sessions"], threshold=bundle["threshold"],
                expected_sector_excess_return=float(rank), triple_barrier_take_probability=float(b) if b is not None else None)
            for row, available, p, rank,b in zip(timely, usable, probabilities, ranks,barrier) if available}
