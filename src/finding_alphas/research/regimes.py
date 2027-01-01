"""Causal, bounded-run Bayesian filtering; no retrospective state smoothing."""
import numpy as np
from scipy.special import gammaln, logsumexp


REGIME_VERSION = "online-student-change-1"


def _student_logpdf(x, mu, kappa, alpha, beta):
    degrees = 2*alpha
    scale2 = beta*(kappa+1)/(alpha*kappa)
    return (gammaln((degrees+1)/2)-gammaln(degrees/2)-.5*np.log(degrees*np.pi*scale2)
            -(degrees+1)/2*np.log1p((x-mu)**2/(degrees*scale2)))


def regime_filter(returns, *, hazard=1/63, max_run=128, trace=False):
    x = np.asarray(returns, dtype=float)
    if x.ndim != 1 or len(x) < 30 or not np.isfinite(x).all() or (x <= -1).any():
        return dict(version=REGIME_VERSION, status="INSUFFICIENT_ORDERED_HISTORY")
    if not 0 < hazard < 1 or not 16 <= max_run <= 512:
        raise ValueError("Configuración de filtro fuera de dominio.")
    prior = (0., .10, 3., .0002)
    mu, kappa, alpha, beta = [np.array([v]) for v in prior]
    logp = np.array([0.])
    path = []
    variance, slow = .0001, .0001
    for index, value in enumerate(x):
        predictive = _student_logpdf(value, mu, kappa, alpha, beta)
        reset = logsumexp(logp)+np.log(hazard)+float(_student_logpdf(value, *prior))
        growth = logp+np.log1p(-hazard)+predictive
        updated = np.r_[reset,growth]
        updated -= logsumexp(updated)
        probability = np.exp(updated)
        # Update conjugate sufficient statistics after evaluating this observation.
        new_kappa = kappa+1
        new_mu = (kappa*mu+value)/new_kappa
        new_beta = beta+kappa*(value-mu)**2/(2*new_kappa)
        mu = np.r_[(prior[1]*prior[0]+value)/(prior[1]+1),new_mu][:max_run]
        kappa = np.r_[prior[1]+1,new_kappa][:max_run]
        alpha = np.r_[prior[2]+.5,alpha+.5][:max_run]
        beta = np.r_[prior[3]+prior[1]*(value-prior[0])**2/(2*(prior[1]+1)),new_beta][:max_run]
        # Truncation drops low-probability old runs and is explicitly reported.
        dropped = float(probability[max_run:].sum())
        logp = updated[:max_run]
        logp -= logsumexp(logp)
        variance = .94*variance+.06*value**2
        slow = .99*slow+.01*value**2
        ratio = np.sqrt(variance/max(slow,1e-12))
        recent_change = float(np.exp(logp[:min(6,len(logp))]).sum())
        record = dict(change_probability=recent_change, reset_probability=float(probability[0]),
            volatility_ratio=float(ratio), expected_run_length=float(np.arange(len(logp))@np.exp(logp)),
            truncated_probability=dropped, observations=index+1)
        if trace:
            path.append(record)
    state = "VOLATILE" if ratio > 1.35 else "TRANSITION" if recent_change > .50 else "STABLE"
    trend = float(np.sum(np.log1p(x[-min(63,len(x)):])) )
    return dict(version=REGIME_VERSION, status="AVAILABLE", state=state, **record,
        trend_log_return=trend, hazard=hazard, max_run=max_run, trace=path if trace else None,
        interpretation="Posterior de cambio bajo un modelo Student-t con prior fijo; no probabilidad de caída futura")
