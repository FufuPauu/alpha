"""Peer median valuation. Equity multiples and EV multiples have separate bridges."""
import numpy as np
from financial_core.valuation import equity_bridge, treasury_stock_diluted
from layers.contracts import AnalysisContext, LayerResult


def run(ctx: AnalysisContext) -> LayerResult:
    f, m = ctx.data.get("fundamentals", {}), ctx.assumptions
    peers = ctx.data.get("peers", [])
    cap = m.market_price*m.shares_basic
    peers = [p for p in peers if p.get("sector") == f.get("sector") and .5*cap <= p.get("market_cap", 0) <= 1.5*cap
             and p.get("currency") == m.currency and p.get("symbol") != m.ticker]
    peers = list({p["symbol"]: p for p in peers if p.get("symbol")}.values())[:15]
    if len(peers) < 5:
        return LayerResult.skipped(1, "Múltiplos", "Se requieren 5 comparables únicos, mismo sector, moneda y market cap ±50%")
    specs = {"ev_ebitda": (f.get("ebitda"), .35, True), "forward_pe": (f.get("forward_eps"), .25, False),
             "ev_fcf": (f.get("fcff"), .2, True), "price_book": (f.get("book_value_per_share"), .1, False),
             "ev_revenue": (m.revenue0, .1, True)}
    rows, numerator, denominator = [], 0., 0.
    diluted = treasury_stock_diluted(m.shares_basic, m.options_rsu, m.sbc_proceeds, m.market_price)
    for name, (fundamental, weight, enterprise) in specs.items():
        values = [p[name] for p in peers if p.get(name) is not None and np.isfinite(p[name]) and p[name] > 0]
        if len(values) < 5 or fundamental is None or fundamental <= 0:
            continue
        q = np.quantile(values, [.25, .5, .75])
        raw = q*fundamental
        prices = equity_bridge(raw, m.gross_debt, m.cash, m.lease_pv, max(m.unfunded_pension, 0), m.minorities, m.associates,non_operating_assets=m.non_operating_assets)/diluted if enterprise else raw
        rows.append(dict(multiple=name, p25=float(q[0]), median=float(q[1]), p75=float(q[2]),
                         price_low=float(prices[0]), target_price=float(prices[1]), price_high=float(prices[2]), n=len(values)))
        numerator += weight*prices[1]
        denominator += weight
    if not rows:
        return LayerResult.skipped(1, "Múltiplos", "Múltiplos positivos y magnitudes del emisor insuficientes")
    return LayerResult(1, "Múltiplos", confidence=.7*ctx.data_quality, target_price=float(numerator/denominator),
                       metrics=dict(comparables=peers, valuations=rows, target_range=[min(r["price_low"] for r in rows), max(r["price_high"] for r in rows)]),
                       warnings=["No aplica primas automáticas por crecimiento/calidad sin calibración; sector del proveedor no equivale necesariamente a GICS."],
                       methodology="Medianas y cuartiles de comparables; pesos renormalizados sobre múltiplos válidos")
