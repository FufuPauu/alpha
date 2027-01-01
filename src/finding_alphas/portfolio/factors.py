"""Shrinkage factor risk, economic concentration and dependence-break stresses."""
import numpy as np

from .adaptive_risk import conditional_scenarios


def common_market_betas(returns, intervals, prices, *, minimum=80):
    selected, reference = [], []
    for i, (left, right) in enumerate(intervals):
        start, end = prices.get(str(left)), prices.get(str(right))
        if start is not None and end is not None and min(start, end) > 0:
            selected.append(i)
            reference.append(end/start-1)
    if len(selected) < minimum:
        return None
    y = np.asarray(reference)
    centered = y-y.mean()
    variance = centered @ centered
    return centered @ returns[selected]/variance if variance > 1e-10 else None


def factor_risk(returns, symbols, weights, snapshots):
    x, w = np.asarray(returns,dtype=float), np.asarray(weights,dtype=float)
    if x.ndim != 2 or x.shape[1] != len(symbols) or w.shape != (len(symbols),) or len(x) < 80:
        return dict(status="INSUFFICIENT_COMMON_HISTORY")
    _, diagnostic = conditional_scenarios(x)
    covariance = np.asarray(diagnostic["covariance_daily"])
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    count = min(3,len(symbols))
    selected = np.argsort(eigenvalues)[-count:][::-1]
    loading = eigenvectors[:,selected]*np.sqrt(np.maximum(0,eigenvalues[selected]))
    exposure = w@loading
    component = exposure**2
    total = float(w@covariance@w)
    grouped = {}
    for field in ("sector","country","quotation_currency"):
        groups = {}
        for symbol, weight in zip(symbols,w):
            snapshot=snapshots.get(symbol) or {}
            key = ((snapshot.get("quote") or {}).get("currency") if field=="quotation_currency"
                   else snapshot.get(field)) or "UNKNOWN"
            groups[key] = groups.get(key,0)+float(weight)
        grouped[field] = groups
    sigma = np.sqrt(np.maximum(0,np.diag(covariance)))
    correlated_loss = float(3*(w@sigma))
    return dict(version="factor-dependence-1", status="AVAILABLE", covariance_shrinkage=diagnostic["covariance_shrinkage"],
        factors=[dict(name=f"STATISTICAL_PC{i+1}", exposure=float(e), variance_contribution=float(c),
            loadings={s:float(v) for s,v in zip(symbols,loading[:,i])}) for i,(e,c) in enumerate(zip(exposure,component))],
        portfolio_variance=total, residual_variance=max(0,total-float(component.sum())),
        concentration=grouped, correlation_one_three_sigma_loss=correlated_loss,
        economic_factor_status="NO_OBSERVED_RATE_OR_CREDIT_FACTOR_SERIES",
        interpretation="Factores estadísticos Ledoit-Wolf/PCA; estrés correlación uno a tres sigmas sin probabilidad asignada")
