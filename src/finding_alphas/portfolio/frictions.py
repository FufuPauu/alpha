"""Execution-cost inputs and joint block resampling for the historical replay."""
from dataclasses import dataclass
from math import ceil, sqrt

import numpy as np

from finding_alphas.research.risk import empirical_tail


@dataclass(frozen=True)
class FeeSchedule:
    source: str
    per_share_eur: float
    minimum_eur: float
    maximum_fraction: float
    fx_fraction: float = 0.
    fx_minimum_eur: float = 0.
    sell_fee_per_share_eur: float = 0.
    financing_apr: float = 0.
    impact_coefficient: float = .5

    def __post_init__(self):
        amounts = [v for k,v in vars(self).items() if k != "source"]
        if not self.source or not np.isfinite(amounts).all() or min(amounts) < 0 or not 0 < self.maximum_fraction <= 1:
            raise ValueError("Tarifa de ejecución no válida.")


def historical_fill(price, units, side, *, adv20, spread, daily_volatility, tariff, fx_conversion):
    if (side not in {-1, 1} or units <= 0 or not np.isfinite([price, adv20, spread, daily_volatility]).all()
            or price <= 0 or adv20 <= 0 or not 0 <= spread <= .0015 or daily_volatility < 0
            or units > .01*adv20):
        return None
    impact = tariff.impact_coefficient*daily_volatility*sqrt(units/adv20)
    fill = price*(1+side*(spread/2+impact))
    if fill <= 0:
        return None
    gross = fill*units
    commission = min(max(tariff.minimum_eur, units*tariff.per_share_eur), gross*tariff.maximum_fraction)
    commission += units*tariff.sell_fee_per_share_eur if side < 0 else 0.
    fx = max(tariff.fx_minimum_eur, gross*tariff.fx_fraction) if fx_conversion else 0.
    return dict(fill_eur=fill, gross_cents=round(gross*100), fee_cents=round(commission*100)+round(fx*100),
                commission_cents=round(commission*100), fx_cents=round(fx*100),
                spread_cents=round(price*units*spread/2*100), impact_cents=round(price*units*impact*100),
                participation=units/adv20, tariff=tariff.source)


def bootstrap_tail(returns, *, block=20, draws=5000, horizon=252, seed=619):
    observed = np.asarray(returns, dtype=float)
    if (observed.ndim != 1 or not 1 <= block <= horizon <= 1500 or not 1000 <= draws <= 20000
            or not np.isfinite(observed).all() or (observed < -1).any()):
        raise ValueError("Parámetros de bootstrap fuera de dominio.")
    if len(observed) < max(3*block, 60):
        return dict(status="INSUFFICIENT_NET_RETURN_HISTORY", observations=len(observed))
    rng = np.random.default_rng(seed)
    terminal, drawdowns = [], []
    for size in [min(256, draws-i) for i in range(0, draws, 256)]:
        starts = rng.integers(0, len(observed)-block+1, size=(size,ceil(horizon/block)))
        indices = (starts[:,:,None]+np.arange(block)).reshape(size,-1)[:,:horizon]
        equity = np.c_[np.ones(size), np.cumprod(1+observed[indices], axis=1)]
        terminal.extend(1-equity[:,-1])
        drawdowns.extend(np.max(1-equity/np.maximum.accumulate(equity, axis=1), axis=1))
    var, es = empirical_tail(np.asarray(terminal), .99)
    return dict(status="MOVING_BLOCK_BOOTSTRAP", var99_loss=var, cvar99_loss=es,
                drawdown99=float(np.quantile(drawdowns,.99)), worst_simulated_loss=float(max(terminal)),
                observations=len(observed), block_sessions=block, horizon_sessions=horizon, paths=draws, seed=seed)
