"""Vectorised conditional risk estimates on ordered, common EUR intervals."""
import numpy as np
from sklearn.covariance import ledoit_wolf


RISK_VERSION = "robust-conditional-es-2"
TARGET_ANNUAL_VOLATILITY = .12
MAX_DAILY_CVAR = .025
VOLATILITY_REDUCTION_MIN = .0025
VOLATILITY_REDUCTION_COOLDOWN = 5


def volatility_sale_check(returns, weights, index, reduction, *, cooling_down=False):
    """Compare the proposed whole-share trim with keeping the current book."""
    from .allocation import tail_risk

    before = np.asarray(weights, dtype=float)
    if len(returns) < 21 or not 0 < reduction <= before[index] + 1e-10:
        return dict(allowed=False, reason="VOLATILITY_COMPARISON_UNAVAILABLE")
    after = before.copy()
    after[index] = max(0., after[index]-reduction)
    recent = tail_risk(returns[-20:], before)["annualized_volatility"]
    prior = tail_risk(returns[-21:-1], before)["annualized_volatility"]
    trimmed = tail_risk(returns[-20:], after)["annualized_volatility"]
    tail_before = tail_risk(returns,before)["es95_daily"]
    tail_after = tail_risk(returns,after)["es95_daily"]
    reason = None
    if min(recent,prior) <= TARGET_ANNUAL_VOLATILITY:
        reason = "VOLATILITY_EXCESS_UNCONFIRMED"
    elif cooling_down:
        reason = "VOLATILITY_TRIM_COOLDOWN"
    elif recent-trimmed < VOLATILITY_REDUCTION_MIN or tail_after > tail_before + 1e-10:
        reason = "VOLATILITY_REDUCTION_IMMATERIAL"
    return dict(allowed=reason is None, reason=reason, keep_volatility=recent,
                preceding_close_volatility=prior, trim_volatility=trimmed,
                keep_es95=tail_before, trim_es95=tail_after,
                minimum_improvement=VOLATILITY_REDUCTION_MIN, alternative="HOLD")


def purchase_risk_check(context, exposure, symbol, market_cents, cost_cents):
    """Recalculate risk for exact shares, including cumulative fills and trading costs."""
    from .allocation import tail_risk

    assets, returns = context
    symbols = [asset.symbol for asset in assets]
    capital = exposure["capital"]
    post_capital = capital - (cost_cents - market_cents)
    if (capital <= 0 or post_capital <= 0 or symbol not in symbols
            or set(exposure["symbols"]) - set(symbols)):
        return dict(allowed=False, reason="ORDER_RISK_COVERAGE_INCOMPLETE")
    values = np.array([exposure["symbols"].get(name, 0) for name in symbols])
    before = values / capital
    values[symbols.index(symbol)] += market_cents
    after = values / post_capital
    recent_before = tail_risk(returns[-20:], before)
    recent_after = tail_risk(returns[-20:], after)
    es_before = max(recent_before["es95_daily"], tail_risk(returns, before)["es95_daily"])
    es_after = max(recent_after["es95_daily"], tail_risk(returns, after)["es95_daily"])
    reason = None
    if recent_after["annualized_volatility"] > TARGET_ANNUAL_VOLATILITY:
        reason = "ORDER_VOLATILITY_LIMIT"
    elif es_after >= MAX_DAILY_CVAR:
        reason = "ORDER_TAIL_RISK_LIMIT"
    return dict(allowed=reason is None, reason=reason, observations=len(returns),
                before_annual_volatility=recent_before["annualized_volatility"],
                after_annual_volatility=recent_after["annualized_volatility"],
                volatility_limit=TARGET_ANNUAL_VOLATILITY,
                before_es95=es_before, after_es95=es_after, es95_limit=MAX_DAILY_CVAR)


def conditional_scenarios(returns, *, half_life=20):
    x = np.asarray(returns, dtype=float)
    if (x.ndim != 2 or min(x.shape) < 1 or len(x) < 80
            or not np.isfinite(x).all() or (x <= -1).any() or half_life <= 0):
        raise ValueError("Escenarios de riesgo fuera de dominio.")
    m, n = x.shape
    covariance, shrinkage = ledoit_wolf(x)
    decay = np.exp2(-np.arange(m-1, -1, -1)/half_life)
    decay /= decay.sum()
    # Zero-mean second moment keeps sustained directional moves in the risk estimate.
    recent = np.sqrt(decay@(x*x))
    long_run = np.sqrt(np.mean(x*x, axis=0))
    scale = np.maximum(1, np.divide(recent, long_run, out=np.ones(n), where=long_run > 0))
    # Upscale stressed assets without erasing the original historical tail. Original
    # and conditional distributions each get their own ES, with a worst-case objective.
    conditional = np.maximum(-.999999, x*scale)
    eigenvalues = np.linalg.eigvalsh(covariance)
    return conditional, dict(version=RISK_VERSION, half_life_intervals=half_life,
        volatility_scale=scale.tolist(), effective_recent_observations=float(1/(decay@decay)),
        covariance_shrinkage=float(shrinkage), covariance_daily=covariance.tolist(),
        covariance_min_eigenvalue=float(eigenvalues[0]),
        covariance_role="Ledoit-Wolf con objetivo de identidad escalada",
        interpretation="Peor ES de histórico y escenarios escalados por volatilidad reciente; sin probabilidad futura asignada")


def black_litterman(covariance, market_caps, views, view_errors, *, tau=.05, risk_aversion=2.5, matrix=None):
    covariance = np.asarray(covariance, dtype=float)
    caps, q, errors = (np.asarray(v, dtype=float) for v in (market_caps, views, view_errors))
    n = len(caps)
    p = np.eye(n) if matrix is None else np.asarray(matrix, dtype=float)
    if (not n or covariance.shape != (n, n) or p.shape != (len(q), n) or q.shape != errors.shape
            or not all(np.isfinite(v).all() for v in (covariance, caps, p, q, errors))
            or (caps <= 0).any() or (errors < 0).any() or min(tau, risk_aversion) <= 0):
        raise ValueError("Equilibrio o vistas Black-Litterman inválidos.")
    equilibrium = risk_aversion * covariance @ (caps / caps.sum())
    prior = tau * covariance
    projected = prior @ p.T
    omega = np.diag(np.maximum(errors**2, 1e-10))
    gain = np.linalg.solve(p @ projected + omega, projected.T).T
    posterior = equilibrium + gain @ (q - p @ equilibrium)
    predictive_covariance = covariance + prior - gain @ projected.T
    return posterior, (predictive_covariance + predictive_covariance.T)/2, equilibrium


def exposure_control(returns, current, target, *, drawdown=None, peak_drawdown=None, latch=None,
                     annual_volatility=TARGET_ANNUAL_VOLATILITY, max_daily_cvar=MAX_DAILY_CVAR, max_intraday_drawdown=.03):
    from .allocation import tail_risk

    current, target = np.asarray(current), np.asarray(target)
    realized = returns[-min(20, len(returns)):]
    volatility = tail_risk(realized, target)["annualized_volatility"]
    current_risk = tail_risk(realized, current)
    cvar = max(tail_risk(returns, current)["es95_daily"], current_risk["es95_daily"])
    trigger = (cvar >= max_daily_cvar or (drawdown is not None and drawdown <= -max_intraday_drawdown)
               or (peak_drawdown is not None and peak_drawdown <= -.08))
    if trigger and latch is None:
        latch = float(current.sum())*.5
    scale = min(1., annual_volatility / volatility) if volatility > 0 else 1.
    if latch is not None:
        target = np.minimum(target, current)
        limit = min(latch, float(target.sum()))
        scale = min(scale, limit/target.sum()) if target.sum() else scale
    return target*scale, dict(target_annual_volatility=annual_volatility, recent_target_volatility=volatility,
        recent_current_volatility=current_risk["annualized_volatility"],
        target_exposure_scale=scale, cvar95=cvar, intraday_drawdown=drawdown, rolling_drawdown=peak_drawdown,
        breaker_active=latch is not None, equity_cap=latch)
