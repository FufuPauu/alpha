"""Issuer bond analytics, z-spread, reduced-form hazard and Merton Q calibration."""
import numpy as np
from scipy.optimize import brentq
from financial_core.conventions import DiscountCurve
from financial_core.pricing import FixedBond, merton
from layers.contracts import AnalysisContext, LayerResult


def run(ctx: AnalysisContext) -> LayerResult:
    inputs = ctx.data.get("bonds", [])
    curve = ctx.data.get("discount_curve")
    if not inputs:
        return LayerResult.skipped(8, "Bonos y crédito", "Faltan contratos y precios de bonos del emisor")
    if not isinstance(curve, DiscountCurve):
        return LayerResult.skipped(8, "Bonos y crédito", "Falta curva de descuento cero/DF validada")
    rows = []
    for record in inputs:
        bond = FixedBond(**record["contract"])
        price = record["dirty_price"]
        analytics = bond.analytics(price)
        riskfree = bond.price(curve)
        t, cf = bond.cashflows()
        z = brentq(lambda spread: float(np.dot(cf, curve.discount(t)*np.exp(-spread*t)))-price, -.5, 5.)
        recovery = record.get("recovery", .4)
        if not 0 <= recovery < 1:
            raise ValueError("Recovery in [0,1) required")
        hazard = max(z, 0)/(1-recovery)
        rows.append(dict(identifier=record.get("identifier", "manual bond"), **analytics, risk_free_price=riskfree,
                         z_spread=z, hazard_approx=hazard, survival_times=[1, 2, 5, 10],
                         survival_probabilities=np.exp(-hazard*np.array([1, 2, 5, 10])).tolist()))
    metrics = dict(bonds=rows, spread_trend=ctx.data.get("credit_spread_trend"))
    inputs_merton = ctx.data.get("merton_inputs")
    if inputs_merton:
        metrics["merton"] = merton(curve=curve, **inputs_merton)
    return LayerResult(8, "Bonos y crédito", confidence=.75*ctx.data_quality, metrics=metrics,
                       warnings=["Hazard≈spread/(1−R) es aproximación, no calibración completa de recovery.",
                                 "No se infiere precio objetivo de equity desde un spread sin identificación adicional.",
                                 "Sin OAS para bonos callable; solo bonos regulares sin opcionalidad."],
                       methodology="Precio por curva, YTM periódico Brent, duration/convexidad analíticas, z-spread continuo y Merton Q")
