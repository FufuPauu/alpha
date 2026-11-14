"""Counterfactual sensitivities and reverse DCF using the canonical engine."""
from dataclasses import replace
import numpy as np
from scipy.optimize import brentq
from valuation.engine import value_model
from valuation.models import Scenario


def valuation_robustness(model,wacc):
    if model.model_type.value!="general":
        return dict(status="SKIPPED",reason="Reverse DCF disponible para conductores generales")
    base = replace(model,scenario=Scenario.BASE,wacc_override=wacc)
    original = value_model(base).target_price
    sensitivities = []
    for driver,step in [("wacc",.01),("g_terminal",.005),("growth",.02),("ebit_margin",.02)]:
        for sign in (-1,1):
            change = sign*step
            kwargs = {driver:[x+change for x in getattr(base,driver)]} if driver in {"growth","ebit_margin"} else {"wacc_override" if driver=="wacc" else driver:getattr(base,"wacc_override" if driver=="wacc" else driver)+change}
            try:
                price = value_model(replace(base,**kwargs)).target_price
                sensitivities.append(dict(driver=driver,change=change,price=price,price_change=price-original,status="OK"))
            except ValueError as exc:
                sensitivities.append(dict(driver=driver,change=change,status="INVALID",reason=str(exc)))
    reverse = []
    for driver,low,high in [("growth",max(-.25,-.95-min(base.growth)),.5),("ebit_margin",-.3,.3)]:
        def objective(shift):
            return value_model(replace(base,**{driver:[x+shift for x in getattr(base,driver)]})).target_price-base.market_price
        grid = np.linspace(low,high,11)
        roots = []
        for a,b in zip(grid,grid[1:]):
            fa,fb = objective(a),objective(b)
            if abs(fa)<1e-9:
                roots.append(float(a))
            elif fa*fb<0:
                roots.append(float(brentq(objective,a,b,xtol=1e-10)))
        if abs(objective(high))<1e-9:
            roots.append(float(high))
        roots = sorted(set(round(v,10) for v in roots))
        reverse.append(dict(driver=driver,status="SOLVED" if len(roots)==1 else "MULTIPLE_ROOTS" if roots else "NO_ROOT_IN_RANGE",
                            annual_parallel_shift=roots[0] if len(roots)==1 else None,roots=roots,search_range=[low,high]))
    return dict(status="OK",base_price=original,sensitivities=sensitivities,reverse_dcf=reverse,
                interpretation="Cambio paralelo anual requerido para igualar precio de mercado, manteniendo el resto fijo. No es crecimiento previsto ni probabilidad; una rejilla finita no prueba unicidad global.")
