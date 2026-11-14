"""Bank-issued vanilla warrants: explicit units, exercise and settlement terms.

Corporate/dilutive warrants, quanto, turbo and knock-out products require their
own contract models and are rejected here. Spot FX conversion is an indicative
conversion of same-currency option value, not a quanto price.
"""
from dataclasses import dataclass
from functools import lru_cache
import numpy as np
from scipy.optimize import brentq
from financial_core.conventions import DiscountCurve
from financial_core.pricing import bsm, implied_vol


def binomial_price(spot: float, strike: float, time: float, vol: float, curve: DiscountCurve,
                   kind="call", dividend_yield=0., american=True, steps=500, return_risk=False):
    """Recombining tree with exact discounted stock martingale each step.

    CRR is preferred. For a low-volatility/high-carry case its risk-neutral
    probability may be inadmissible even at the permitted maximum grid size.
    Then use an equal-probability, first-moment-matched log tree. The fallback
    retains positive probabilities rather than clipping an invalid CRR tree.
    Delta/gamma use the first two tree layers; a fixed 1% spot bump is too wide
    near expiry and can understate gamma by orders of magnitude.
    """
    if (not np.isfinite([spot,strike,time,vol,dividend_yield]).all() or min(spot, strike, time, vol) <= 0
            or not isinstance(steps,(int,np.integer)) or not 25 <= steps <= 4000 or kind not in {"call", "put"}):
        raise ValueError("Inputs/steps de árbol inválidos")
    dt = time/steps
    log_up = vol*np.sqrt(dt)
    up = np.exp(log_up)
    down = 1/up
    factors = curve.discount(np.arange(steps+1)*dt)
    discounts = factors[1:]/factors[:-1]
    probabilities = (np.exp(-dividend_yield*dt)/discounts-down)/(up-down)
    if not np.isfinite(probabilities).all():
        raise ValueError("Árbol sin probabilidades finitas")
    method="crr"
    centers=np.zeros(steps+1)
    if np.any(probabilities < -1e-12) or np.any(probabilities > 1+1e-12):
        method="equal_probability_moment_matched"
        probabilities=np.full(steps,.5)
        # E[S_(n+1)|S_n] = S_n exp(-q dt) / DF(n,n+1).
        # logaddexp computes log(cosh(x)) without exp overflow.
        log_cosh=float(np.logaddexp(log_up,-log_up)-np.log(2.))
        centers[1:]=np.cumsum(-dividend_yield*dt-np.log(discounts)-log_cosh)
    else:
        probabilities = np.clip(probabilities,0,1)
    if np.log(spot)+np.max(centers)+vol*np.sqrt(time*steps) > np.log(np.finfo(float).max)-2 or log_up<1e-12:
        raise ValueError("Árbol fuera del rango numérico estable; reducir plazo/volatilidad")
    sign = 1 if kind == "call" else -1
    j = np.arange(steps+1)
    stock = np.exp(np.log(spot)+centers[steps]+(2*j-steps)*log_up)
    values = np.maximum(sign*(stock-strike), 0.)
    nodes={}
    early_root=False
    for n in range(steps-1, -1, -1):
        probability = probabilities[n]
        values = discounts[n]*(probability*values[1:]+(1-probability)*values[:-1])
        if american:
            stock = np.exp(np.log(spot)+centers[n]+(2*np.arange(n+1)-n)*log_up)
            if n==0:early_root=bool(sign*(spot-strike)>values[0]+max(1e-12,abs(values[0])*1e-12))
            values = np.maximum(values, sign*(stock-strike))
        if n in (1,2):nodes[n]=values.copy()
    if not np.isfinite(values[0]):
        raise ValueError("Precio no finito en el árbol")
    if not return_risk:return float(values[0])
    s1=spot*np.exp(centers[1]+np.array([-1,1])*log_up)
    s2=spot*np.exp(centers[2]+np.array([-2,0,2])*log_up)
    delta=float((nodes[1][1]-nodes[1][0])/(s1[1]-s1[0]))
    upper=(nodes[2][2]-nodes[2][1])/(s2[2]-s2[1])
    lower=(nodes[2][1]-nodes[2][0])/(s2[1]-s2[0])
    gamma=float((upper-lower)/((s2[2]-s2[0])/2))
    if early_root:delta,gamma=float(sign),0.
    if abs(gamma)<1e-12/max(spot,1):gamma=0.
    return dict(price=float(values[0]),delta=delta,gamma=gamma,method=method,
                immediate_exercise=early_root,
                greek_method="first two tree layers; immediate-exercise derivatives at exercised root")


def american_price(spot, strike, time, vol, curve, kind="call", dividend_yield=0., steps=500, return_risk=False):
    """American premium control variate on identical European/American lattices.

    A_N-E_N estimates only the early-exercise premium; analytic BSM removes the
    European payoff-grid bias. Comparing successive raw CRR prices cannot bound
    that oscillating bias, particularly for a deep ITM non-dividend call.
    """
    euro=bsm(spot,strike,time,vol,curve,dividend_yield,kind)
    factors=curve.discount(np.linspace(0,time,steps+1))
    no_exercise=(kind=="call" and dividend_yield==0 and np.all(np.diff(factors)<=0))
    if no_exercise:
        value=dict(price=euro["price"],delta=euro["delta"],gamma=euro["gamma"],method="no_early_exercise_theorem",
                   pricing_method="no_early_exercise_theorem",
                   immediate_exercise=False,exercise_premium=0.,european_component=euro["price"],
                   raw_tree_price=None,lattice_bias_correction=0.,
                   greek_method="analytic BSM; non-dividend American call with nonnegative forward rates")
        return value if return_risk else value["price"]
    american=binomial_price(spot,strike,time,vol,curve,kind,dividend_yield,True,steps,True)
    sign=1 if kind=="call" else -1
    intrinsic=max(sign*(spot-strike),0.)
    if american["immediate_exercise"]:
        value=dict(american,price=float(intrinsic),delta=float(sign),gamma=0.,
                   exercise_premium=float(intrinsic-euro["price"]),european_component=euro["price"],
                   raw_tree_price=american["price"],lattice_bias_correction=0.,
                   greek_method="immediate exercise at tree root; intrinsic derivatives")
    else:
        european=binomial_price(spot,strike,time,vol,curve,kind,dividend_yield,False,steps,True)
        premium=max(0.,american["price"]-european["price"])
        adjusted=euro["price"]+premium
        delta=american["delta"]-european["delta"]+euro["delta"]
        gamma=american["gamma"]-european["gamma"]+euro["gamma"]
        # These are exact financial lower bounds, not a widening of validation
        # tolerances. At a binding intrinsic bound its local derivatives apply.
        if adjusted<intrinsic:adjusted,delta,gamma=intrinsic,float(sign),0.
        value=dict(american,price=float(adjusted),delta=float(delta),gamma=float(gamma),
                   exercise_premium=float(adjusted-euro["price"]),european_component=euro["price"],
                   raw_tree_price=american["price"],lattice_bias_correction=float(euro["price"]-european["price"]),
                   greek_method="BSM derivatives plus American-minus-European identical-lattice premium derivatives")
    value["pricing_method"]="early_exercise_premium_control_variate"
    return value if return_risk else value["price"]


@dataclass(frozen=True)
class WarrantContract:
    strike: float
    time_years: float
    parity: float
    kind: str = "call"
    exercise_style: str = "european"
    underlying_currency: str = "EUR"
    settlement_currency: str = "EUR"
    settlement_per_underlying_fx: float = 1.
    product_type: str = "bank_vanilla"
    issuer: str = ""
    isin: str = ""
    terms_source: str = "manual contract inputs"

    def __post_init__(self):
        if self.product_type != "bank_vanilla":
            raise ValueError("Contrato no vanilla bancario: no se aplica BSM como sustituto")
        if self.kind not in {"call", "put"} or self.exercise_style not in {"european", "american"}:
            raise ValueError("Tipo o ejercicio inválido")
        if not np.isfinite([self.strike, self.time_years, self.parity, self.settlement_per_underlying_fx]).all() or min(self.strike, self.time_years, self.parity, self.settlement_per_underlying_fx) <= 0:
            raise ValueError("Strike, plazo, paridad y FX deben ser positivos y finitos")
        if self.underlying_currency == self.settlement_currency and self.settlement_per_underlying_fx != 1:
            raise ValueError("FX=1 para moneda idéntica")

    def value(self, spot: float, volatility: float, curve: DiscountCurve, dividend_yield=0., bid=None, ask=None, quantity=1) -> dict:
        numbers = [spot,volatility,dividend_yield,quantity]+[x for x in (bid,ask) if x is not None]
        if not np.isfinite(numbers).all() or min(spot,volatility,quantity)<=0 or dividend_yield<0 or int(quantity)!=quantity:
            raise ValueError("Spot/volatilidad positivos, dividendos no negativos, cantidad entera positiva e inputs finitos requeridos")
        if curve.currency != self.underlying_currency:
            raise ValueError("Curva y subyacente en distinta moneda")
        if (bid is None) != (ask is None) or (bid is not None and (bid < 0 or ask < bid)):
            raise ValueError("Bid/ask requieren pareja válida")
        scale = self.settlement_per_underlying_fx/self.parity
        numerical, steps = [], 500
        if self.exercise_style == "american":
            previous = None
            for steps in (500,1000,2000):
                try:
                    candidate = american_price(spot,self.strike,self.time_years,volatility,curve,self.kind,dividend_yield,steps=steps)*scale
                except ValueError:
                    if steps==2000:
                        raise
                    continue
                difference = None if previous is None else abs(candidate-previous)
                tolerance = max(max(spot,self.strike)*scale*1e-7,abs(candidate)*.0005)
                numerical.append(dict(steps=steps,price=candidate,difference=difference,tolerance=tolerance,converged=difference is not None and difference<=tolerance))
                if numerical[-1]["converged"]:
                    break
                previous = candidate
        @lru_cache(maxsize=128)
        def price(s, vol, t):
            if self.exercise_style == "european":
                return bsm(s, self.strike, t, vol, curve, dividend_yield, self.kind)["price"]*scale
            return american_price(s, self.strike, t, vol, curve, self.kind, dividend_yield,steps=steps)*scale
        value = price(spot, volatility, self.time_years)
        if self.exercise_style == "european":
            greeks = bsm(spot, self.strike, self.time_years, volatility, curve, dividend_yield, self.kind)
            delta, vega = greeks["delta"]*scale, greeks["vega"]*scale
            gamma = greeks["gamma"]*scale
        else:
            tree=american_price(spot,self.strike,self.time_years,volatility,curve,self.kind,dividend_yield,steps=steps,return_risk=True)
            delta,gamma=tree["delta"]*scale,tree["gamma"]*scale
            vh = min(.001,volatility*.1)
            vega = (price(spot,volatility+vh,self.time_years)-price(spot,volatility-vh,self.time_years))/(2*vh)
        implied = None
        if bid is not None:
            mid = (bid+ask)/2
            try:
                if mid<=0:
                    raise ValueError("Sin prima positiva para IV")
                if self.exercise_style == "european":
                    implied = implied_vol(mid/scale,spot,self.strike,self.time_years,curve,dividend_yield,self.kind)
                else:
                    intrinsic_quote=max((1 if self.kind=="call" else -1)*(spot-self.strike),0)*scale
                    if mid<=intrinsic_quote+max(1e-12,abs(mid)*1e-10):
                        raise ValueError("IV americana no identificable en el valor de ejercicio inmediato")
                    implied = brentq(lambda v: price(spot,v,self.time_years)-mid,.00001,5.,xtol=1e-8)
            except ValueError:
                pass
        else:
            mid = value
        sign = 1 if self.kind == "call" else -1
        intrinsic = max(sign*(spot-self.strike), 0.)*scale
        return dict(theoretical_price=value, intrinsic_value=intrinsic, time_value=value-intrinsic,
            parity=self.parity, underlying_units_per_warrant=1/self.parity, implied_volatility=implied,
            delta_per_warrant=delta, gamma_per_warrant=gamma, vega_per_vol_point=vega*.01,
            numerical_checkpoints=numerical, pricing_steps=steps if numerical else None,
            greek_method="analytical BSM derivatives" if self.exercise_style=="european" else tree["greek_method"],
            tree_method=None if self.exercise_style=="european" else tree["method"],
            pricing_method="analytical_BSM" if self.exercise_style=="european" else tree["pricing_method"],
            early_exercise_premium=0. if self.exercise_style=="european" else tree["exercise_premium"]*scale,
            european_component=value if self.exercise_style=="european" else tree["european_component"]*scale,
            raw_tree_price=None if self.exercise_style=="european" or tree["raw_tree_price"] is None else tree["raw_tree_price"]*scale,
            lattice_bias_correction=0. if self.exercise_style=="european" else tree["lattice_bias_correction"]*scale,
            elasticity=delta*spot/mid if mid else None,
            expiry_break_even_underlying=self.strike+sign*mid/scale,
            entry_break_even_underlying=self.strike+sign*ask/scale if ask is not None else None,
            spread_cost=(ask-bid) if bid is not None else None,
            maximum_long_loss=ask*quantity if ask is not None and quantity > 0 else None,
            delta_equivalent_underlying_units=quantity*delta/self.settlement_per_underlying_fx,
            hedge_underlying_units=-quantity*delta/self.settlement_per_underlying_fx,
            scenarios=[dict(spot=spot*(1+shock), theoretical_price=price(spot*(1+shock), volatility, self.time_years),
                       pnl_vs_ask=(price(spot*(1+shock), volatility, self.time_years)-ask)*quantity if ask is not None else None) for shock in (-.2, -.1, 0., .1, .2)],
            model="BSM Q" if self.exercise_style == "european" else ("American Q / no-early-exercise theorem" if tree["method"]=="no_early_exercise_theorem" else "American Q / lattice premium control variate"),
            limitations=["Sin riesgo de crédito del emisor, comisiones ni bid/ask de ejecución futuro.",
                         "FX spot indicativo no es valoración quanto; dividendos continuos aproximan el carry."])
