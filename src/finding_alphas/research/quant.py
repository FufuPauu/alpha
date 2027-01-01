"""Reverse FCFF and discount sensitivity using exactly the production cash-flow model."""
from math import isfinite
import numpy as np
from scipy.optimize import brentq

from .security import snapshot_security
from .valuation import _dcf


def valuation_diagnostics(snapshot):
    result=dict(version="reverse-fcff-1",mode="DIAGNOSTIC_ONLY",executable=False,
        interpretation="Supuestos que igualan valor y precio; no previsiones ni rentabilidad esperada")
    value=snapshot.get("valuation") or {}
    a=value.get("assumptions") or {}
    if (value.get("method")!="FCFF" or value.get("status")!="COMPLETE"
            or not snapshot_security(snapshot)["common_equity_model_allowed"]):
        return result | dict(status="NOT_APPLICABLE")
    keys=("growth","operating_margin","tax_rate","net_reinvestment_ratio","discount_rate",
          "terminal_growth","terminal_margin","terminal_roic","years","net_debt","shares","comparison_price")
    annual=snapshot.get("annual") or []
    revenue=(annual[0].get("values") or {}).get("revenue") if annual else None
    if (any(a.get(k) is None or not isfinite(a[k]) for k in keys) or revenue is None or not isfinite(revenue)
            or min(revenue,a["shares"],a["comparison_price"],a["terminal_roic"])<=0
            or a["years"]<2 or a["discount_rate"]-a["terminal_growth"]<.01-1e-12):
        return result | dict(status="INSUFFICIENT_INPUTS")
    plan = a.get("forecast_plan")
    offset = plan[0]["growth_adjustment"] if plan else 0
    assumed = a["growth"]+offset
    def price(growth,rate):
        _,_,ev=_dcf(revenue,growth-offset,a["operating_margin"],a["tax_rate"],a["net_reinvestment_ratio"],
            rate,a["terminal_growth"],a["terminal_margin"],
            None if a.get("forecast_plan") and a.get("terminal_roic_basis")=="ASSUMED_EQUAL_TO_DISCOUNT_RATE" else a["terminal_roic"],
            int(a["years"]),a.get("forecast_plan"))
        return (ev-a["net_debt"]-a.get("non_common_claims",0))/a["shares"]
    base=price(assumed,a["discount_rate"])
    market=a["comparison_price"]
    # Financing can make FCFF non-monotonic in growth. Search all brackets and
    # disclose multiple roots instead of pretending that a unique growth exists.
    domain=np.linspace(max(-.99,-.12+offset),max(assumed,.25+offset),75)
    values=[price(float(g),a["discount_rate"])-market for g in domain]
    roots=[]
    for i in range(len(domain)-1):
        if abs(values[i])<1e-10:
            roots.append(float(domain[i]))
        if values[i]*values[i+1]<0:
            roots.append(float(brentq(lambda g:price(g,a["discount_rate"])-market,domain[i],domain[i+1],xtol=1e-12)))
    if abs(values[-1])<1e-10:
        roots.append(float(domain[-1]))
    roots=sorted({round(g,10) for g in roots})
    sensitivity=[]
    for shift in [-.01,0,.01]:
        rate=a["discount_rate"]+shift
        valid=rate>=.02 and rate-a["terminal_growth"]>=.01-1e-12
        target=price(assumed,rate) if valid else None
        sensitivity.append(dict(discount_rate=rate,price=target,upside=target/market-1 if valid else None))
    shadow=snapshot.get("shadow_analysis") or {}
    return result | dict(status="AVAILABLE",as_of=snapshot["as_of"],currency=snapshot.get("reporting_currency"),
        comparison_price=market,reproduced_base_price=base,assumed_growth=assumed,growth_domain=[float(domain[0]),float(domain[-1])],
        implied_growth=roots[0] if len(roots)==1 else None,implied_growth_roots=roots,
        inverse_status="ONE_ROOT_FOUND" if len(roots)==1 else "MULTIPLE_ROOTS" if roots else "NO_BRACKETED_ROOT",
        search_grid_points=len(domain),
        root_price_residuals=[price(g,a["discount_rate"])-market for g in roots],
        discount_sensitivity=sensitivity,
        roic_fade_upside=shadow.get("roic_fade_upside"),
        joint_stress_upside=shadow["joint_stress_price"]/market-1 if shadow.get("joint_stress_price") is not None else None,
        limitations=["Un único supuesto cambia; márgenes, financiación y demás hipótesis quedan fijos.",
                     "El crecimiento converge al terminal; una raíz no es una estimación de crecimiento futuro.",
                     "La exploración discretizada puede omitir raíces tangentes o varias entre dos puntos; no demuestra unicidad."])
