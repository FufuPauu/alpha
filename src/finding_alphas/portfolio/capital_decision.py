"""Incremental economics of a concrete order, distinct from valuation scores.

Returns and covariance use 21 sessions and EUR. The quadratic certainty
equivalent is a decision model, not a calibrated probability or guaranteed EV.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from math import isfinite, sqrt

import numpy as np

from .capital import trade_amount


VERSION = "marginal-capital-1"
HORIZON = 21
CONFIDENCE_PENALTY = 1.64


def attach_capital_risk(plans, assets, returns, *, regime=None,diagnostic=None):
    """One covariance fit for the entire cycle; never fit per order or at fill."""
    from .adaptive_risk import conditional_scenarios
    if diagnostic is None:_,diagnostic=conditional_scenarios(returns)
    covariance=np.asarray(diagnostic["covariance_daily"])*HORIZON
    scales=np.asarray(diagnostic["volatility_scale"])
    covariance*=np.outer(scales,scales)
    change=float((regime or {}).get("change_probability",0))
    for i,asset in enumerate(assets):
        plans[asset.symbol]["capital_risk"]=dict(sessions=HORIZON,
            covariance_row={a.symbol:float(covariance[i,j]) for j,a in enumerate(assets)},
            risk_aversion=4*(1+change),forecast_discount=max(.25,1-change),
            observations=len(returns),basis="Ledoit-Wolf covariance × 21, conditional volatility; horizon scaling assumption")


def assess_order(plan, units, exposure, *, other_orders=None, clock=None, research_only=False):
    """Compare this exact order with retaining its cash, including other buys.

    The risk increment is gamma*(delta*Sigma_i*w + .5*delta²*Sigma_ii).
    Other orders enter w, so two correlated buys cannot each ignore the other.
    Taxes are not estimated: there is no realised-gain sale in this comparison.
    """
    result=dict(version=VERSION,status="NO_APPROVED_EXPECTATION",allowed=False,units=units,
        sessions=HORIZON,expected_net_eur=None,conservative_net_eur=None,certainty_equivalent_eur=None,
        interpretation="Sin predicción aprobada: la puntuación y el descuento de valoración no son valor esperado")
    forecast=(plan.get("forecast") or {}).get("horizons",{}).get(str(HORIZON))
    allowed_states={"APPROVED","SHADOW"} if research_only else {"APPROVED"}
    if not forecast or forecast.get("approval_state") not in allowed_states:
        return result
    result.update(allowed=False,status="INVALID_ECONOMIC_INPUTS",model_id=forecast.get("model_id"),research_only=research_only)
    try:
        if (forecast.get("sessions")!=HORIZON or forecast.get("return_basis", "GROSS_TOTAL_RETURN_BEFORE_TRADING_COSTS")
                !="GROSS_TOTAL_RETURN_BEFORE_TRADING_COSTS"):
            return result
        available=datetime.fromisoformat(forecast["available_at"])
        if available.tzinfo is None or clock is not None and not timedelta(0)<=clock-available<=timedelta(days=7):
            return result | dict(status="FORECAST_NOT_CURRENT")
        mean=float(forecast["mean_total_return"]);se=float(forecast["parameter_standard_error"])
        unit=Decimal(plan["mark"]["unit_eur"])
        capital=exposure["capital"]/100
        risk=plan["capital_risk"];row=risk["covariance_row"]
        gamma=float(risk["risk_aversion"]);discount=float(risk["forecast_discount"])
        symbol=plan["symbol"]
        values=[mean,se,float(unit),capital,gamma,discount,*row.values()]
        if (not all(isfinite(v) for v in values) or se<0 or mean<=-1 or min(float(unit),capital)<=0
                or gamma<0 or not 0<discount<=1 or risk["sessions"]!=HORIZON or row[symbol]<0
                or not isinstance(units,int) or units<=0):
            return result
        if set(exposure["symbols"])-set(row):
            return result | dict(status="INCOMPLETE_MARGINAL_RISK")
        weights={s:v/100/capital for s,v in exposure["symbols"].items()}
        for s,order in (other_orders or {}).items():
            if s!=symbol:
                if s not in row:return result | dict(status="INCOMPLETE_MARGINAL_RISK")
                weights[s]=weights.get(s,0)+order["market_cents"]/100/capital
        notional=float(unit*units)
        _,buy_gross,buy_fee=trade_amount(unit,units,is_buy=True)
        _,sell_gross,sell_fee=trade_amount(unit,units,is_buy=False)
        # Equal-price exit reference makes round-trip friction explicit. Future
        # exit price, spread and market impact are unknown, not observed fills.
        cost=(buy_gross+buy_fee-sell_gross+sell_fee)/100
        liquidity=plan.get("daily_turnover_eur")
        vol=(plan.get("metrics") or {}).get("annual_vol")
        impact=None
        if liquidity is not None and vol is not None:
            if not all(isfinite(float(v)) for v in (liquidity,vol)) or liquidity<=0 or vol<0:return result
            impact=notional*(vol/sqrt(252))*sqrt(notional/liquidity)
            cost+=impact
        delta=notional/capital
        marginal_risk=gamma*capital*(delta*sum(row[s]*w for s,w in weights.items())+.5*delta**2*row[symbol])
        expected=notional*mean-cost
        conservative=notional*((mean-CONFIDENCE_PENALTY*se)*discount)-cost
        utility=conservative-marginal_risk
        if not all(isfinite(v) for v in (expected,conservative,marginal_risk,utility)):return result
        return result | dict(status="POSITIVE_MARGINAL_UTILITY" if utility>0 else "NONPOSITIVE_MARGINAL_UTILITY",
            allowed=utility>0,expected_net_eur=expected,conservative_net_eur=conservative,
            certainty_equivalent_eur=utility,incremental_risk_penalty_eur=marginal_risk,
            round_trip_cost_eur=cost,impact_reference_eur=impact,notional_eur=notional,
            alternative="KEEP_CASH_ZERO_RETURN",model_mean_return=mean,parameter_standard_error=se,
            risk_aversion=gamma,forecast_discount=discount,
            assumptions=["Cash return assumed zero", "Equal-price exit fee/slippage reference",
                         "Square-root impact coefficient assumed, not fill-calibrated",risk["basis"]],
            interpretation="Incremento frente a mantener efectivo; modelo media-varianza con incertidumbre, no probabilidad de beneficio")
    except (KeyError,TypeError,ValueError,ArithmeticError):
        return result
