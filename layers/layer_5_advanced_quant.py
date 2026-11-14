"""European option inversion, Greeks and strike-arbitrage diagnostics."""
import numpy as np
from financial_core.conventions import DiscountCurve
from financial_core.pricing import bsm, implied_vol
from layers.contracts import AnalysisContext, LayerResult


def run(ctx: AnalysisContext) -> LayerResult:
    quotes, m = ctx.data.get("options", []), ctx.assumptions
    if not quotes:
        return LayerResult.skipped(5, "Opciones y volatilidad", "Faltan quotes con estilo europeo, vencimiento, bid/ask y procedencia")
    curve = ctx.data.get("discount_curve")
    if not isinstance(curve, DiscountCurve) or curve.currency != m.currency:
        return LayerResult.skipped(5, "Opciones y volatilidad", "Falta curva cero/DF en la moneda del instrumento; Rf CAPM no sustituye la curva")
    rows, warnings = [], []
    for quote in quotes:
        if quote.get("exercise_style") != "european":
            warnings.append("Quote omitida: estilo de ejercicio no europeo o no especificado")
            continue
        try:
            bid, ask = float(quote["bid"]), float(quote["ask"])
            if bid < 0 or ask < bid or not np.isfinite(bid+ask):
                raise ValueError("Invalid bid/ask")
            k, t, kind = float(quote["strike"]), float(quote["time_years"]), quote["kind"]
            iv = implied_vol((bid+ask)/2, m.market_price, k, t, curve, quote.get("dividend_yield", 0.), kind)
            calc = bsm(m.market_price, k, t, iv, curve, quote.get("dividend_yield", 0.), kind)
            rows.append(dict(strike=k, time_years=t, kind=kind, iv=iv, bid=bid, ask=ask, **calc))
        except (ValueError, KeyError) as exc:
            warnings.append(f"Quote omitida: {exc}")
    if not rows:
        return LayerResult.skipped(5, "Opciones y volatilidad", "; ".join(warnings) or "No hay quotes válidas")
    arbitrage = []
    for t in sorted(set(r["time_years"] for r in rows)):
        calls = sorted([r for r in rows if r["time_years"] == t and r["kind"] == "call"], key=lambda r: r["strike"])
        if len(calls) >= 3:
            strikes, prices = np.array([r["strike"] for r in calls]), np.array([r["price"] for r in calls])
            if np.any(np.diff(strikes) <= 0):
                arbitrage.append(dict(time=t, status="WARNING", reason="Duplicate strikes"))
                continue
            slopes = np.diff(prices)/np.diff(strikes)
            arbitrage.append(dict(time=t, status="FAIL" if np.any(slopes > 1e-8) or np.any(np.diff(slopes) < -1e-8) else "PASS"))
    nearest = min(rows, key=lambda r: abs(np.log(r["strike"]/m.market_price))+r["time_years"]*.01)
    metrics = dict(quotes=rows, atm_iv=nearest["iv"], arbitrage_checks=arbitrage,
                   greek_units={"vega": "currency per +1.00 absolute volatility", "rho": "currency per +1.00 continuous rate", "theta": "currency per calendar year"})
    historical = ctx.data.get("historical_vol", [])
    if historical:
        metrics.update(hist_vol_median=float(np.median(historical)), hist_vol_p75=float(np.quantile(historical, .75)))
    if ctx.data.get("enable_svi"):
        from financial_core.volatility import fit_svi
        smiles = []
        for t in sorted(set(r["time_years"] for r in rows)):
            calls = sorted([r for r in rows if r["kind"] == "call" and r["time_years"] == t], key=lambda r: r["strike"])
            try:
                forward = m.market_price/float(curve.discount(t))
                smiles.append(fit_svi([np.log(r["strike"]/forward) for r in calls], [r["iv"] for r in calls], t))
            except ValueError as exc:
                warnings.append(f"SVI {t}: {exc}")
        metrics["svi_smiles"] = smiles
    if ctx.data.get("heston"):
        from financial_core.stochastic import heston_european
        metrics["heston"] = heston_european(m.market_price, m.market_price, 1., curve, **ctx.data["heston"])
    return LayerResult(5, "Opciones y volatilidad", confidence=.7*ctx.data_quality, metrics=metrics,
                       warnings=warnings+["Diagnóstico por strike a mid; no certifica arbitraje calendario ni liquidez ejecutable. No genera retorno esperado desde probabilidades Q."],
                       methodology="BSM europeo con curva DF compartida, IV Brent y Greeks analíticas")
