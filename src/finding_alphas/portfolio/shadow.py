"""Whole-book concentration and joint stress, without changing portfolio targets."""
from collections import defaultdict
import numpy as np


def observed_intervals(prices):
    days = sorted(prices)
    return zip(days, days[1:])


def common_return_scenarios(assets, series, limit=252):
    """Align exact observed close-to-close intervals, never stretch a missing day."""
    intervals = {}
    for asset in assets:
        prices = series[asset.symbol]
        intervals[asset.symbol] = {(left,right):prices[right]/prices[left]-1
                                 for left,right in observed_intervals(prices)}
    keys = sorted(set.intersection(*(set(rows) for rows in intervals.values())))[-limit:] if intervals else []
    values = np.array([[intervals[a.symbol][key] for a in assets] for key in keys],dtype=float)
    return keys,values


def portfolio_diagnostics(assets, weights, snapshots):
    sector, currency, domicile = defaultdict(float),defaultdict(float),defaultdict(float)
    foreign = 0
    for asset,weight in zip(assets,weights):
        s = snapshots.get(asset.symbol) or {}
        sector[s.get("sector") or "UNKNOWN"] += float(weight)
        unit = (s.get("quote") or {}).get("currency") or "UNKNOWN"
        currency[unit] += float(weight)
        domicile[(s.get("company") or {}).get("country") or "UNKNOWN"] += float(weight)
        if unit not in {"EUR","UNKNOWN"}:
            foreign += weight
    equity = float(sum(weights))
    return dict(version="shadow-portfolio-1",mode="SHADOW_ONLY",executable=False,
                equity_weight=equity,sector_weights=dict(sector),quotation_currency_weights=dict(currency),
                issuer_domicile_weights=dict(domicile),
                scenarios=[dict(name="EQUITY_MINUS_25_PERCENT",nav_loss=equity*.25),
                           dict(name="FOREIGN_CURRENCY_MINUS_10_PERCENT",nav_loss=float(foreign)*.10),
                           dict(name="EQUITY_MINUS_35_AND_FOREIGN_FX_MINUS_10",nav_loss=equity*.35+float(foreign)*.065)],
                limitations=["Escenarios hipotéticos conjuntos; sin probabilidad estimada.",
                             "Divisa de cotización y domicilio no sustituyen exposición económica por ingresos.",
                             "Pesos y posiciones inmóviles incluidos; liquidez de salida no modelada."])
