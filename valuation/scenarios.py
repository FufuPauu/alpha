"""Driver stress scenarios, recalculated through the canonical DCF engine."""
from dataclasses import replace
from valuation.engine import value_model
from valuation.models import Scenario

STRESSES = [("Base", 0., 0., 0., 0.), ("Crecimiento fuerte", .04, .01, 0., 0.),
    ("Expansión de margen", 0., .03, 0., 0.), ("Desaceleración", -.03, -.01, .005, 0.),
    ("Recesión", -.06, -.04, .015, -.005), ("Costes e inflación", -.01, -.03, .01, 0.),
    ("Tipos +100bps", 0., 0., .01, 0.), ("Tipos +200bps", 0., 0., .02, 0.),
    ("g terminal −50bps", 0., 0., 0., -.005), ("g terminal +50bps", 0., 0., 0., .005),
    ("Estrés simultáneo", -.04, -.03, .02, -.005), ("Recuperación", .03, .02, -.005, 0.)]


def stress_scenarios(model, wacc):
    rows = []
    for name, growth, margin, rate, terminal in STRESSES:
        assumptions = replace(model, scenario=Scenario.BASE, growth=[g+growth for g in model.pad(model.growth,.03)],
            ebit_margin=[m+margin for m in model.pad(model.ebit_margin,.18)], wacc_override=wacc+rate,
            g_terminal=model.g_terminal+terminal)
        row = dict(name=name, growth_shift=growth, margin_shift=margin, wacc_shift=rate, terminal_growth_shift=terminal)
        try:
            res = value_model(assumptions)
            row.update(status="OK", target_price=res.target_price, upside=res.target_price/model.market_price-1,
                       ev=res.ev, terminal_share=res.pv_tv/res.ev if res.ev else None)
        except ValueError as exc:
            row.update(status="INVALID", target_price=None, reason=str(exc))
        rows.append(row)
    return rows
