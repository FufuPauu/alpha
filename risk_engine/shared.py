"""Risk adapters: specialized modules consume the canonical scenario engine."""
from financial_core.risk import loss_risk, portfolio_pnl


def historical_portfolio_risk(positions, prices, scenario_prices, base_currency, fx=None, confidence=.95):
    pnl = portfolio_pnl(positions, prices, scenario_prices, base_currency, fx)
    return {**loss_risk(pnl, confidence), "pnl": pnl, "base_currency": base_currency,
            "methodology": "Historical/scenario full revaluation; signed positions and explicit FX"}
