"""Explicit time, compounding and currency conventions (rates are decimals)."""
from dataclasses import dataclass
from datetime import date
from enum import Enum
import numpy as np


class DayCount(str, Enum):
    ACT_365F = "ACT/365F"
    ACT_360 = "ACT/360"
    THIRTY_E_360 = "30E/360"


def year_fraction(start: date, end: date, basis: DayCount = DayCount.ACT_365F) -> float:
    basis = DayCount(basis)
    if end < start:
        raise ValueError("end precedes start")
    if basis == DayCount.THIRTY_E_360:
        return ((end.year-start.year)*360 + (end.month-start.month)*30
                + min(end.day, 30)-min(start.day, 30))/360
    return (end-start).days / (365 if basis == DayCount.ACT_365F else 360)


def discount_factors(rate, times):
    """Annual effective compounding; accepts vectorized scenario inputs."""
    rate, times = np.asarray(rate, dtype=float), np.asarray(times, dtype=float)
    if np.any(~np.isfinite(rate)) or np.any(rate <= -1) or np.any(~np.isfinite(times)) or np.any(times < 0):
        raise ValueError("Finite rate > -1 and time >= 0 required")
    return np.exp(-np.log1p(rate) * times)


@dataclass(frozen=True)
class DiscountCurve:
    """Log-discount interpolation; extrapolation requires explicit opt-in.

    Rates supplied to from_zero_rates are annual effective zero rates, never
    coupon-bond par yields. Negative rates and increasing DFs are allowed.
    """
    times: tuple[float, ...]
    factors: tuple[float, ...]
    currency: str = "USD"
    allow_extrapolation: bool = False

    def __post_init__(self):
        t, d = np.array(self.times), np.array(self.factors)
        if (len(t) < 2 or len(t) != len(d) or t[0] != 0 or d[0] != 1
                or not np.all(np.isfinite(t)) or not np.all(np.isfinite(d))
                or np.any(np.diff(t) <= 0) or np.any(d <= 0)):
            raise ValueError("Curve needs t0=0, DF0=1, increasing times, positive finite DFs")

    @classmethod
    def flat(cls, rate: float, currency: str = "USD", horizon: float = 100):
        return cls((0., horizon), (1., float(discount_factors(rate, horizon))), currency)

    @classmethod
    def from_zero_rates(cls, times, rates, currency="USD"):
        t = np.asarray(times, dtype=float)
        return cls((0., *t.tolist()), (1., *discount_factors(rates, t).tolist()), currency)

    def discount(self, time):
        t = np.asarray(time, dtype=float)
        if np.any(~np.isfinite(t)) or np.any(t < 0):
            raise ValueError("Nonnegative finite time required")
        if np.any(t > self.times[-1]) and not self.allow_extrapolation:
            raise ValueError("Curve extrapolation disabled")
        logdf = np.log(self.factors)
        result = np.interp(t, self.times, logdf)
        slope = (logdf[-1]-logdf[-2])/(self.times[-1]-self.times[-2])
        result = np.where(t > self.times[-1], logdf[-1]+slope*(t-self.times[-1]), result)
        return np.exp(result)

    def shifted(self, bps: float):
        """Parallel continuous-zero shift; explicit bps conversion."""
        return DiscountCurve(self.times, tuple(np.array(self.factors)*np.exp(-bps/10000*np.array(self.times))),
                             self.currency, self.allow_extrapolation)
