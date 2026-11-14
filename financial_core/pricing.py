"""Curve-based vanilla options, fixed-coupon bonds and Merton credit.

European BSM uses risk-neutral Q; Merton PD is explicitly Q, not a forecast.
Bond prices are currency amount per face, not percentage-of-par quotes.
"""
from dataclasses import dataclass
import numpy as np
from scipy.optimize import brentq, least_squares
from scipy.stats import norm
from financial_core.conventions import DiscountCurve


def bsm(spot: float, strike: float, time: float, vol: float, curve: DiscountCurve,
        dividend_yield: float = 0., kind: str = "call") -> dict[str, float]:
    if not np.isfinite([spot, strike, time, vol, dividend_yield]).all() or kind not in {"call", "put"} or min(spot, strike, time, vol) <= 0:
        raise ValueError("Positive BSM inputs and call/put required")
    df = float(curve.discount(time))
    r = -np.log(df)/time
    sigt = vol*np.sqrt(time)
    d1 = (np.log(spot/strike)+(r-dividend_yield+vol*vol/2)*time)/sigt
    d2 = d1-sigt
    sign = 1 if kind == "call" else -1
    dq = np.exp(-dividend_yield*time)
    price = sign*(spot*dq*norm.cdf(sign*d1)-strike*df*norm.cdf(sign*d2))
    return dict(price=float(price), delta=float(sign*dq*norm.cdf(sign*d1)),
                gamma=float(dq*norm.pdf(d1)/(spot*sigt)),
                vega=float(spot*dq*norm.pdf(d1)*np.sqrt(time)),
                rho=float(sign*strike*time*df*norm.cdf(sign*d2)),
                theta=float(-spot*dq*norm.pdf(d1)*vol/(2*np.sqrt(time))
                            -sign*r*strike*df*norm.cdf(sign*d2)
                            +sign*dividend_yield*spot*dq*norm.cdf(sign*d1)))


def implied_vol(price, spot, strike, time, curve, dividend_yield=0., kind="call"):
    if kind not in {"call", "put"} or min(spot, strike, time) <= 0:
        raise ValueError("Positive option inputs and valid exercise kind required")
    df, dq = float(curve.discount(time)), np.exp(-dividend_yield*time)
    low = max(spot*dq-strike*df, 0.) if kind == "call" else max(strike*df-spot*dq, 0.)
    high = spot*dq if kind == "call" else strike*df
    if not low < price < high:
        raise ValueError("Option quote at/outside strict no-arbitrage bounds")
    return brentq(lambda v: bsm(spot, strike, time, v, curve, dividend_yield, kind)["price"]-price, 1e-8, 10., xtol=1e-12)


@dataclass(frozen=True)
class FixedBond:
    """Regular coupon grid; settlement measured in years from preceding coupon.

    Actual dated/stub bonds must supply an externally validated schedule instead.
    """
    face: float
    coupon_rate: float
    maturity_years: float
    frequency: int = 2
    settlement_fraction: float = 0.
    currency: str = "USD"

    def cashflows(self):
        count = self.maturity_years*self.frequency
        if (not np.isfinite([self.face, self.coupon_rate, self.maturity_years, self.settlement_fraction]).all()
                or self.face <= 0 or self.coupon_rate < 0 or self.frequency not in (1, 2, 4, 12)
                or count < 1 or abs(count-round(count)) > 1e-8
                or not 0 <= self.settlement_fraction < 1/self.frequency):
            raise ValueError("Regular bond grid, positive face and valid settlement required")
        times = np.arange(1, round(count)+1)/self.frequency-self.settlement_fraction
        amounts = np.full(len(times), self.face*self.coupon_rate/self.frequency)
        amounts[-1] += self.face
        return times, amounts

    def price(self, curve: DiscountCurve):
        if curve.currency != self.currency:
            raise ValueError("Bond/curve currency mismatch")
        times, amounts = self.cashflows()
        dirty = float(np.dot(amounts, curve.discount(times)))
        accrued = self.face*self.coupon_rate*self.settlement_fraction
        return dict(dirty=dirty, clean=dirty-accrued, accrued=accrued)

    def analytics(self, dirty_price: float):
        if dirty_price <= 0:
            raise ValueError("Positive dirty price required")
        t, cf = self.cashflows()
        f = self.frequency
        value = lambda y: float(np.sum(cf/(1+y/f)**(f*t)))
        y = brentq(lambda x: value(x)-dirty_price, -0.95*f, 10.)
        pv = cf/(1+y/f)**(f*t)
        duration = float(np.dot(t, pv)/dirty_price)
        modified = duration/(1+y/f)
        convexity = float(np.sum(pv*t*(t+1/f))/(dirty_price*(1+y/f)**2))
        return dict(ytm=y, macaulay_duration=duration, modified_duration=modified,
                    dv01=dirty_price*modified*1e-4, convexity=convexity)


def merton(equity: float, debt_face: float, equity_vol: float, time: float, curve: DiscountCurve):
    if not np.isfinite([equity, debt_face, equity_vol, time]).all() or min(equity, debt_face, equity_vol, time) <= 0:
        raise ValueError("Positive Merton inputs required")
    r = -np.log(float(curve.discount(time)))/time
    def residual(logparams):
        assets, vol = np.exp(logparams)
        d1 = (np.log(assets/debt_face)+(r+vol*vol/2)*time)/(vol*np.sqrt(time))
        call = bsm(assets, debt_face, time, vol, curve)
        return [(call["price"]-equity)/equity,
                (norm.cdf(d1)*assets*vol-equity*equity_vol)/(equity*equity_vol)]
    fit = least_squares(residual, np.log([equity+debt_face, equity_vol*equity/(equity+debt_face)]),
                        bounds=(np.log([equity*0.01, 1e-5]), np.log([(equity+debt_face)*100, 10.])))
    if not fit.success or np.linalg.norm(fit.fun) > 1e-6:
        raise ValueError("Merton calibration did not converge")
    assets, vol = np.exp(fit.x)
    dd = (np.log(assets/debt_face)+(r-vol*vol/2)*time)/(vol*np.sqrt(time))
    return dict(asset_value=float(assets), asset_vol=float(vol), distance_to_default_q=float(dd),
                probability_default_q=float(norm.cdf(-dd)), measure="Q", residual=float(np.linalg.norm(fit.fun)))
