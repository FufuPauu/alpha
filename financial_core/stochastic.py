"""Reusable seeded processes with explicit P/Q labels at the calling boundary."""
import numpy as np
from financial_core.conventions import DiscountCurve


def gbm_paths(spot, drift, volatility, horizon, steps, paths, seed=42):
    if spot <= 0 or volatility < 0 or horizon <= 0 or not 1 <= steps <= 2000 or not 1 <= paths <= 500000:
        raise ValueError("Invalid GBM dimensions or parameters")
    dt = horizon/steps
    z = np.random.default_rng(seed).standard_normal((paths, steps))
    return spot*np.exp(np.cumsum((drift-volatility**2/2)*dt+volatility*np.sqrt(dt)*z, axis=1))


def ou_paths(initial, mean, speed, volatility, horizon, steps, paths, seed=42):
    """Exact Ornstein-Uhlenbeck discretization, including speed=0 limit."""
    if min(speed, volatility) < 0 or horizon <= 0 or steps < 1 or paths < 1:
        raise ValueError("Invalid OU inputs")
    dt, rng = horizon/steps, np.random.default_rng(seed)
    decay = np.exp(-speed*dt)
    sd = volatility*np.sqrt((1-decay**2)/(2*speed) if speed else dt)
    result, prev = np.empty((paths, steps)), np.full(paths, initial)
    for i in range(steps):
        prev = mean+(prev-mean)*decay+sd*rng.standard_normal(paths)
        result[:, i] = prev
    return result


def heston_european(spot, strike, horizon, curve: DiscountCurve, *, v0, kappa, theta, vol_of_vol, rho,
                    dividend_yield=0., kind="call", paths=10000, steps=252, seed=42):
    """Full-truncation Euler under Q; return sampling SE and discretization label."""
    if min(spot, strike, horizon) <= 0 or min(v0, kappa, theta, vol_of_vol) < 0 or not -1 <= rho <= 1 or kind not in {"call", "put"}:
        raise ValueError("Invalid Heston inputs")
    if not 100 <= paths <= 100000 or not 1 <= steps <= 2000:
        raise ValueError("Heston dimensions outside supported bounds")
    rng, dt = np.random.default_rng(seed), horizon/steps
    variance, logspot = np.full(paths, v0), np.full(paths, np.log(spot))
    # Local forward rates from the same curve ensure consistent discounting.
    grid = np.arange(steps+1)*dt
    logdfs = np.log(curve.discount(grid))
    for i in range(steps):
        z1, z2 = rng.standard_normal((2, paths))
        positive = np.maximum(variance, 0.)
        forward = -(logdfs[i+1]-logdfs[i])/dt
        logspot += (forward-dividend_yield-.5*positive)*dt+np.sqrt(positive*dt)*z1
        variance += kappa*(theta-positive)*dt+vol_of_vol*np.sqrt(positive*dt)*(rho*z1+np.sqrt(1-rho*rho)*z2)
    sign = 1 if kind == "call" else -1
    payoff = np.maximum(sign*(np.exp(logspot)-strike), 0.)*curve.discount(horizon)
    return dict(price=float(payoff.mean()), sampling_standard_error=float(payoff.std(ddof=1)/np.sqrt(paths)),
                feller_condition=2*kappa*theta >= vol_of_vol**2, measure="Q", scheme="full-truncation Euler",
                paths=paths, steps=steps, seed=seed, discretization_error="Unmeasured; compare finer time grids")
