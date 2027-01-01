"""Multiplicity-aware selection statistics and chronological label purging."""
import numpy as np
from scipy.stats import norm, skew, kurtosis
from itertools import combinations


def purged_split(rows, *, validation_months=3, test_months=3, embargo_days=5):
    from datetime import date,timedelta
    months = sorted({r["entry"][:7] for r in rows})
    if len(months) < validation_months+test_months+3:
        return [],[],[]
    test_set = set(months[-test_months:])
    validation_set = set(months[-test_months-validation_months:-test_months])
    test = [r for r in rows if r["entry"][:7] in test_set]
    test_boundary = date.fromisoformat(min(r["entry"] for r in test))-timedelta(days=embargo_days)
    validation = [r for r in rows if r["entry"][:7] in validation_set and date.fromisoformat(r["exit"]) < test_boundary]
    if not validation:
        return [],[],test
    boundary = date.fromisoformat(min(r["entry"] for r in validation))-timedelta(days=embargo_days)
    train = [r for r in rows if r["entry"][:7] not in test_set|validation_set
             and date.fromisoformat(r["exit"]) < boundary]
    return train,validation,test


def benjamini_hochberg(pvalues):
    p = np.asarray(pvalues,dtype=float)
    if p.ndim != 1 or not np.isfinite(p).all() or ((p < 0)|(p > 1)).any():
        raise ValueError("P-valores fuera de dominio.")
    if not len(p):
        return []
    order = np.argsort(p)
    adjusted = np.minimum.accumulate((p[order]*len(p)/np.arange(1,len(p)+1))[::-1])[::-1]
    result = np.empty(len(p))
    result[order] = np.minimum(1,adjusted)
    return result.tolist()


def nonoverlapping_interval_count(intervals):
    """Maximum count of date ranges that share no return window."""
    count = 0
    last_exit = None
    for entry, exit_date in sorted(intervals, key=lambda interval: interval[1]):
        if last_exit is None or entry >= last_exit:
            count += 1
            last_exit = exit_date
    return count


def selection_statistics(returns, *, trials=1, trial_sharpes=None, independent_blocks=None):
    """Approximate deflated Sharpe; serial dependence reduces effective observations."""
    x = np.asarray(returns,dtype=float)
    if independent_blocks is not None and independent_blocks < 3:
        return dict(status="INSUFFICIENT_NONOVERLAPPING_BLOCKS", deflated_sharpe_probability=None,
                    independent_blocks=independent_blocks)
    if x.ndim != 1 or len(x) < 12 or not np.isfinite(x).all() or np.std(x,ddof=1) <= 1e-12:
        return dict(status="INSUFFICIENT_NONDEGENERATE_BLOCKS", deflated_sharpe_probability=None)
    deviation = float(np.std(x,ddof=1))
    sharpe = float(x.mean()/deviation)
    persistence = 0.
    for lag in range(1,min(6,len(x)//3)):
        if np.std(x[:-lag]) > 0 and np.std(x[lag:]) > 0:
            persistence += max(0,float(np.corrcoef(x[:-lag],x[lag:])[0,1]))
    effective = max(3.,len(x)/(1+2*persistence))
    if independent_blocks is not None:
        effective = min(effective, independent_blocks)
    candidates = np.asarray(trial_sharpes if trial_sharpes is not None else [0.],dtype=float)
    sr_sd = max(float(np.std(candidates,ddof=1)) if len(candidates) > 1 else 0., 1/np.sqrt(effective-1))
    total = max(1,int(trials))
    benchmark = 0.
    if total > 1:
        gamma = .5772156649015329
        benchmark = sr_sd*((1-gamma)*norm.ppf(1-1/total)+gamma*norm.ppf(1-1/(total*np.e)))
    asymmetry = float(skew(x,bias=False))
    fourth = float(kurtosis(x,fisher=False,bias=False))
    denominator = np.sqrt(max(1e-10,1-asymmetry*sharpe+(fourth-1)*sharpe**2/4))
    statistic = (sharpe-benchmark)*np.sqrt(effective-1)/denominator
    result = dict(status="APPROXIMATE_SELECTION_DIAGNOSTIC", sharpe_per_block=sharpe,
        selection_benchmark=benchmark, trials_counted=total, observations=len(x),
        effective_observations=effective, deflated_sharpe_probability=float(norm.cdf(statistic)),
        one_sided_p=float(norm.sf(sharpe*np.sqrt(effective-1)/denominator)),
        interpretation="Aproximación DSR con ajuste serial; no probabilidad de éxito futuro ni prueba del gestor completo")
    if independent_blocks is not None:
        result["independent_blocks"] = independent_blocks
    return result


def interval_folds(rows, *, folds=5, embargo=5, forward=False):
    """Keep cross-sections intact and purge through the last held-out label."""
    if folds < 2 or embargo < 0:
        raise ValueError("Número de folds o embargo inválido.")
    days = sorted({r["entry"] for r in rows})
    if len(days) < 2 * folds:
        return
    for block in np.array_split(days, folds + int(forward))[int(forward):]:
        test_days = set(block)
        test = [i for i, row in enumerate(rows) if row["entry"] in test_days]
        end = max(rows[i]["exit"] for i in test)
        before = [day for day in days if day < block[0]]
        after = [day for day in days if day > end]
        left = before[-embargo] if embargo and len(before) >= embargo else block[0]
        train = [i for i, r in enumerate(rows) if (r["exit"] < left and (not embargo or len(before) >= embargo))
                 or (not forward and len(after) > embargo and r["entry"] >= after[embargo])]
        if train:
            yield train, test


def overfitting_probability(returns, *, blocks=8):
    """CSCV on synchronized, net strategy returns, with midpoint ranks for ties."""
    from scipy.stats import rankdata

    x = np.asarray(returns, dtype=float)
    if (x.ndim != 2 or x.shape[1] < 2 or not 4 <= blocks <= 12 or blocks % 2
            or len(x) < 4 * blocks or not np.isfinite(x).all()
            or np.any(np.std(x, axis=0) <= 1e-12)):
        return dict(status="INSUFFICIENT_TRIAL_RETURN_MATRIX", probability=None)
    pieces = np.array_split(np.arange(len(x)), blocks)
    logits = []
    def sharpes(indices):
        values = x[indices]
        return values.mean(axis=0) / np.maximum(values.std(axis=0, ddof=1), 1e-12)

    for indices in combinations(range(blocks), blocks // 2):
        train = np.concatenate([pieces[i] for i in indices])
        test = np.concatenate([pieces[i] for i in range(blocks) if i not in indices])
        fitted = sharpes(train)
        winners = np.flatnonzero(fitted == fitted.max())
        ranks = rankdata(sharpes(test))[winners] / (x.shape[1] + 1)
        logits.append(float(np.mean(ranks <= .5)))
    return dict(status="CSCV", probability=float(np.mean(logits)), splits=len(logits),
                observations=len(x), variants=x.shape[1])
