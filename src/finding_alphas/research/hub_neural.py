'''Shadow ELM with a regularized readout and purged walk-forward scoring.'''
import numpy as np

from .hub_committee import H


def walk_forward(view):
    x = np.asarray(view["model_values"], dtype=float)
    raw = np.asarray([p["value"] for p in view["raw_points"]], dtype=float)
    if len(x) < 12*H or len(x) != len(raw) or not np.isfinite([x, raw]).all() or min(raw) <= -1:
        raise ValueError("Serie neuronal inválida")
    # Each row ends before its forecast origin. Labels use unfiltered returns.
    origins = np.arange(H, len(x)+1)
    windows = np.lib.stride_tricks.sliding_window_view(x, H)
    vol = np.maximum(.001, windows.std(axis=1))
    inputs = np.column_stack([windows[:, -n:].sum(axis=1)/(vol*np.sqrt(n)) for n in (5,21,H)]
                             + [np.log(vol/.015), windows[:, -21:].std(axis=1)/vol-1])
    rng = np.random.default_rng(763)
    hidden = np.tanh(np.clip(inputs,-4,4) @ rng.normal(0,.45,(5,12)) + rng.normal(0,.3,12))
    h = np.column_stack([np.ones(len(hidden)),hidden])
    targets = np.prod(1+np.lib.stride_tricks.sliding_window_view(raw,H),axis=1)-1
    scores = []
    for i in [*range(5*H,len(x)-H+1,H),len(x)]:
        train = origins[origins+H <= i][::-5]
        a, y = h[train-H], targets[train]
        # Five-session strides overlap. Scale by effective sample size in blocks.
        coef = np.linalg.solve(a.T@a + (H/5)*np.eye(a.shape[1]),a.T@y)
        forecast = float(h[i-H]@coef)
        if i < len(x):
            scores.append(dict(origin=view["dates"][i-1], through=view["dates"][i+H-1],
                               predicted=forecast, realized=float(targets[i]), mean=float(y.mean())))
    def mse(key):
        return sum((s["realized"]-s.get(key,0))**2 for s in scores)/len(scores)
    error, zero, average = mse("predicted"), mse("zero"), mse("mean")
    return dict(version="elm-ridge-1", horizon=H, mode="SHADOW", weight=0,
                estimate=forecast, observations=len(scores), mse=error, baseline_zero=zero,
                baseline_mean=average, skill=1-error/min(zero,average) if min(zero,average)>0 else None,
                rmse=error**.5, folds=scores)


def calibrated(view):
    """Prequential ridge shrinkage. Fit only on fully matured prior predictions."""
    raw = walk_forward(view)
    cross = energy = 0.
    folds = []
    def weight():
        # Prior equal to four 10% forecasts under a null of no predictable return.
        return max(0.,min(1.,cross/(energy+.04)))
    for row in raw["folds"]:
        prediction = row["predicted"]
        folds.append(row | dict(raw=prediction,scale=weight(),predicted=weight()*prediction))
        cross += prediction*row["realized"]
        energy += prediction**2
    mse = sum((r["predicted"]-r["realized"])**2 for r in folds)/len(folds)
    benchmark = min(raw["baseline_zero"],raw["baseline_mean"])
    return raw | dict(version="elm-ridge-prequential-2",raw_mse=raw["mse"],raw_estimate=raw["estimate"],
        estimate=weight()*raw["estimate"],scale=weight(),mse=mse,rmse=mse**.5,folds=folds,
        skill=1-mse/benchmark if benchmark else None,
        verdict="INSUFFICIENT_HISTORY" if len(folds)<20 else "NO_EDGE" if mse>=benchmark else "SHADOW_ONLY")


def error_patterns(validation):
    """Test sign-dependent bias on disjoint blocks before publishing a corrected forecast."""
    from math import sqrt
    from statistics import mean, stdev
    from scipy.stats import t

    groups = {name: [] for name in ("positive", "negative")}
    gains = {key: [] for key in ("original", "zero", "historical_mean")}
    audit = []
    def adjustment(raw):
        history = groups["positive" if raw >= 0 else "negative"]
        return sum(history) / (len(history) + 4)

    def accepted():
        n = len(gains["original"])
        if n < 4:
            return False
        critical = float(t.ppf(.975, n-1))
        return all(mean(rows) > critical*stdev(rows)/sqrt(n) for rows in gains.values())

    previous_end = None
    for fold in validation["folds"]:
        if previous_end and previous_end > fold["origin"]:
            raise ValueError("Bloques de evaluación solapados")
        previous_end = fold["through"]
        base, realized = fold["predicted"], fold["realized"]
        delta = adjustment(fold["raw"])
        candidate = base + delta
        used = accepted()
        audit.append(dict(origin=fold["origin"], through=previous_end, base=base, candidate=candidate,
                          published=candidate if used else base, observed=realized, applied=used))
        loss = (candidate-realized)**2
        for key, benchmark in (("original",base),("zero",0.),("historical_mean",fold["mean"])):
            gains[key].append((benchmark-realized)**2-loss)
        groups["positive" if fold["raw"] >= 0 else "negative"].append(realized-base)
    base = validation["estimate"]
    delta = adjustment(validation["raw_estimate"])
    apply = accepted()
    return dict(blocks=len(audit),applied=apply,estimate=base+delta if apply else base,
                base=base,candidate=base+delta,folds=audit,
                bias={key:dict(n=len(rows),mean_residual=mean(rows) if rows else None)
                      for key,rows in groups.items()},
                rmse={key:sqrt(mean((r[key]-r["observed"])**2 for r in audit))
                      for key in ("base","candidate","published")})
