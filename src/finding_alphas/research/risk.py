from collections.abc import Iterable

import numpy as np
from numpy.typing import NDArray


SESSIONS_PER_YEAR = 252
MIN_RISK_OBSERVATIONS = 30


def daily_returns(rows):
    ordered = sorted(rows, key=lambda row: row["at"])
    prices = {row["at"].date(): row.get("adjusted_close") for row in ordered}
    days = sorted(prices)
    return {right: prices[right] / prices[left] - 1 for left, right in zip(days, days[1:])
            if all(value is not None and value > 0 and np.isfinite(value)
                   for value in (prices[left], prices[right]))}


def market_signals(rows):
    closes = {row["at"].date():row["adjusted_close"] for row in rows if row.get("adjusted_close")}
    prices = [closes[day] for day in sorted(closes)]
    if len(prices)<2:
        return {}
    valid = len(prices)>=200
    high = max(prices[-252:]) if valid else None
    low = min(prices[-252:]) if valid else None
    return dict(peak_to_last=1-prices[-1]/high if high else None,
                low_52w=low,high_52w=high,days_52w=min(252,len(prices)),
                return_20=prices[-1]/prices[-21]-1 if len(prices)>20 else None,
                return_63=prices[-1]/prices[-64]-1 if len(prices)>63 else None,
                return_252=prices[-1]/prices[-253]-1 if len(prices)>252 else None)


def compare_returns(asset,benchmark):
    dates = sorted(asset.keys()&benchmark.keys())
    if len(dates)<40:
        return {"observations":len(dates)}
    values = np.array([[asset[day],benchmark[day]] for day in dates],dtype=float)
    covariance = np.cov(values,rowvar=False)*252
    dispersion = np.sqrt(np.diag(covariance))
    if min(dispersion)<=0:
        return {"observations":len(dates)}
    corr = covariance/np.outer(dispersion,dispersion)
    return dict(observations=len(dates),covariance=covariance.tolist(),correlation=corr.tolist(),
                beta=float(covariance[0,1]/covariance[1,1]),
                active_volatility=float(np.std(values[:,0]-values[:,1],ddof=1)*np.sqrt(252)),
                start=dates[0].isoformat(),end=dates[-1].isoformat())


def empirical_tail(losses: NDArray[np.float64], confidence: float) -> tuple[float, float]:
    """Return empirical loss VaR and ES with exact fractional weight at the boundary."""
    quantile = float(np.quantile(losses, confidence, method="inverted_cdf"))
    shortfall = quantile + float(np.maximum(losses - quantile, 0).mean()) / (1 - confidence)
    return max(0.0, quantile), max(0.0, shortfall)


def metrics(returns: Iterable[float], confidence: float = .95) -> dict:
    """Calculate annualized activity and one-session tail risk from ordered simple returns."""
    if not 0 < confidence < 1:
        raise ValueError("El nivel de confianza debe estar entre 0 y 1.")
    data = np.asarray(list(returns), dtype=float)
    if data.ndim != 1 or len(data) < MIN_RISK_OBSERVATIONS or not np.all(np.isfinite(data)) or (data <= -1).any():
        return {"status": "INSUFFICIENT", "observations": len(data)}
    growth = np.log1p(data)
    log_equity = np.r_[0, np.cumsum(growth)]
    log_drawdowns = log_equity - np.maximum.accumulate(log_equity)
    underwater = log_drawdowns < 0
    episode_edges = np.diff(np.r_[False, underwater, False].astype(int))
    starts = np.flatnonzero(episode_edges == 1)
    ends = np.flatnonzero(episode_edges == -1)
    recovered = ends < len(log_equity)
    recovery_sessions = ends[recovered] - starts[recovered] + 1
    drawdown = float(np.expm1(np.min(log_drawdowns)))
    with np.errstate(over="ignore"):
        annual_return = float(np.expm1(growth.mean() * SESSIONS_PER_YEAR))
    if not np.isfinite(annual_return):
        return {"status": "INSUFFICIENT", "observations": len(data)}
    sd = float(np.std(data, ddof=1))
    scale = float(np.sqrt(SESSIONS_PER_YEAR))
    downside = float(np.sqrt(np.mean(np.minimum(data, 0)**2)))
    mean = float(np.mean(data))
    var, es = empirical_tail(-data, confidence)
    var_95, es_95 = empirical_tail(-data, .95) if confidence != .95 else (var, es)
    var_99, es_99 = empirical_tail(-data, .99) if confidence != .99 else (var, es)
    return dict(status="COMPLETE", observations=len(data), annualized_volatility=sd*scale,
                annualized_return=annual_return, sharpe_zero=mean*scale/sd if sd > 0 else None,
                sortino_zero=mean*scale/downside if downside > 0 else None,
                calmar=annual_return/abs(drawdown) if drawdown < 0 else None,
                max_drawdown=drawdown, recovered_drawdowns=int(recovered.sum()),
                mean_recovery_sessions=float(recovery_sessions.mean()) if recovered.any() else None,
                open_drawdown_sessions=int(len(log_equity)-starts[-1]) if underwater[-1] else 0,
                var=var, expected_shortfall=es, confidence=confidence,
                var_95=var_95, expected_shortfall_95=es_95,
                var_99=var_99, expected_shortfall_99=es_99)


def synchronized(prices):
    if not prices:
        raise ValueError("Se necesita al menos una serie de cierres.")
    days = sorted(set.intersection(*(set(series) for series in prices.values())))
    if len(days) < 40:
        raise ValueError("Se necesitan al menos 40 cierres comunes.")
    values = np.array([[series[day] for series in prices.values()] for day in days], dtype=float)
    if not np.isfinite(values).all() or (values <= 0).any():
        raise ValueError("Los cierres comunes deben ser positivos y finitos.")
    return days, values


def matrix(prices, weights):
    _, values = synchronized(prices)
    if len(weights) != values.shape[1] or not np.isclose(sum(weights),1) or min(weights)<0:
        raise ValueError("Los pesos largos deben sumar 100%.")
    returns = values[1:]/values[:-1]-1
    covariance = np.atleast_2d(np.cov(returns, rowvar=False, ddof=1))*252
    deviations = np.sqrt(np.diag(covariance))
    correlation = np.divide(covariance, np.outer(deviations,deviations), out=np.zeros_like(covariance),
                            where=np.outer(deviations,deviations)>0)
    variance = float(np.asarray(weights) @ covariance @ np.asarray(weights))
    contributions = (np.asarray(weights)*(covariance @ np.asarray(weights))/variance).tolist() if variance>0 else None
    return dict(symbols=list(prices),covariance=covariance.tolist(),correlation=correlation.tolist(),
                volatility=float(np.sqrt(max(0,variance))),weights=weights,contributions=contributions,
                observations=len(returns), risk=metrics(returns @ np.asarray(weights)))


def replay(prices, lookback, top_n, cost_bps):
    days, values = synchronized(prices)
    if not 2 <= lookback <= 200 or not 0 <= cost_bps <= 500:
        raise ValueError("Horizonte o coste de ejecución fuera de rango.")
    if len(values) <= lookback+32 or not 1 <= top_n <= values.shape[1]:
        raise ValueError("Histórico insuficiente para el horizonte y la selección elegidos.")
    ranking = values[lookback:-2]/values[:-lookback-2]-1
    next_session = values[lookback+2:]/values[lookback+1:-1]-1
    previous = np.zeros(values.shape[1])
    total_cost, curve, returns = 0.0, [], []
    equity, buy_hold = 1.0, 1.0
    for index,(signal, realized) in enumerate(zip(ranking,next_session)):
        chosen = np.argsort(-signal,kind="stable")[:top_n]
        weights = np.zeros_like(previous)
        weights[chosen] = 1/top_n
        cost = float(np.abs(weights-previous).sum()*cost_bps/10000)
        gross = float(weights@realized)
        net = gross-cost
        equity *= 1+net
        buy_hold *= 1+float(np.mean(realized))
        total_cost += cost
        previous = weights*(1+realized)/(1+gross)
        returns.append(net)
        curve.append({"date": days[index+lookback+2].isoformat(), "strategy": equity, "benchmark": buy_hold})
    return dict(risk=metrics(returns),curve=curve,lookback=lookback,top_n=top_n,cost_bps=cost_bps,
                turnover_cost_sum=total_cost, symbols=list(prices),
                execution_lag=1, benchmark="Equiponderado con rebalanceo diario, antes de costes",
                evaluation="Reproducción cronológica sobre el universo seleccionado",
                point_in_time_verified=False, point_in_time_limit="No incluye universo histórico de deslistados.")
