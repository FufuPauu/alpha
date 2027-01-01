"""Dated currency-consistent capital cost estimates; assumptions remain explicit."""
from datetime import date
from math import isfinite


def estimate_capital_cost(profile,annual,market_equity,reference,*,financial=False,as_of=None,
                          equity_risk_premium=.05,country_premium=0):
    as_of = as_of or date.today()
    observed = date.fromisoformat(reference["date"])
    if not 0<=(as_of-observed).days<=7:
        raise ValueError("Referencia de tipos caducada o futura.")
    beta = profile.get("beta")
    riskfree = reference.get("rate")
    if (beta is None or not isfinite(beta) or not 0<beta<=4 or riskfree is None
            or not isfinite(riskfree) or not -.02<riskfree<.30):
        raise ValueError("Faltan beta o tipo sin riesgo comparables.")
    if not .01<=equity_risk_premium<=.15 or not 0<=country_premium<=.15:
        raise ValueError("Prima de riesgo fuera de dominio.")
    equity_cost = riskfree+beta*equity_risk_premium+country_premium
    details = dict(discount_basis="Coste propio estimado" if financial else "WACC estimado con deuda contable como aproximación",
                   riskfree_reference=reference,beta=beta,beta_basis="Perfil del proveedor; estimación histórica",
                   equity_risk_premium=equity_risk_premium,country_risk_premium=country_premium,
                   premium_basis="Supuestos explícitos editables; no primas observadas",cost_of_equity=equity_cost)
    if financial:
        rate = equity_cost
    else:
        debt = annual.get("debt")
        if debt is None or debt<0 or not market_equity or market_equity<=0:
            raise ValueError("Faltan deuda o capitalización comparables para WACC.")
        interest = annual.get("interest_expense")
        pretax,tax = annual.get("pretax_income"),annual.get("tax")
        tax_rate = tax/pretax if pretax and pretax>0 and tax is not None else None
        if tax_rate is None or not 0<=tax_rate<=.55:
            raise ValueError("Falta tasa fiscal comparable para WACC.")
        # Historical interest is a proxy, bounded below by the dated risk-free rate.
        debt_cost = (max(riskfree,interest/debt) if interest is not None and interest>=0 else riskfree+.025) if debt else 0
        if debt_cost>.50:
            raise ValueError("Coste de deuda fuera de dominio.")
        weight = debt/(debt+market_equity)
        rate = equity_cost*(1-weight)+debt_cost*(1-tax_rate)*weight
        details.update(cost_of_debt=debt_cost,debt_weight=weight,tax_rate=tax_rate,
                       debt_cost_basis="HISTORICAL_INTEREST_PROXY" if interest is not None and interest>=0 else "ASSUMED_RISKFREE_PLUS_250BP",
                       debt_cost_limitation="El spread de 250 pb es un supuesto conservador explícito cuando faltan intereses; revisar deuda y leases.",
                       debt_basis="Valor contable; revisar vencimientos, leases y valor de mercado")
    if not .02<=rate<=.50:
        raise ValueError("Coste de capital fuera del dominio del modelo.")
    return rate,details
