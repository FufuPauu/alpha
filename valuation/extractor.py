"""Shared Yahoo extraction and explicit CSV/n8n inputs with consistent units."""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from typing import Any

import pandas as pd

from valuation.models import DCFAssumptions, DataSource


def assumptions_from_yahoo(ticker: str, *, risk_free_rate=None, cost_of_debt=None, equity_risk_premium=None) -> DCFAssumptions:
    """Legacy extraction view, now using the shared downloader and contracts."""
    from data.fetcher import DataFetcher, assumptions_from_snapshot
    snapshot = DataFetcher().fetch(ticker)
    defaults = DCFAssumptions()
    model, warnings = assumptions_from_snapshot(snapshot,
        erp=defaults.erp if equity_risk_premium is None else equity_risk_premium,
        risk_free_rate=defaults.rf if risk_free_rate is None else risk_free_rate,
        cost_of_debt=defaults.kd if cost_of_debt is None else cost_of_debt)
    # Existing DCF workspace is displayed in millions; scale ALL money and
    # share counts together. Never infer a unit from the magnitude of a number.
    amounts = ("revenue0", "nwc0", "cash", "gross_debt", "equity_value_market",
               "debt_value_market", "lease_pv", "invested_capital0",
               "shares_basic", "options_rsu", "sbc_proceeds", "nol_balance",
               "unfunded_pension", "minorities", "associates", "non_operating_assets", "deferred_revenue0")
    for field in amounts:
        setattr(model, field, getattr(model, field)/1_000_000.)
    model.amount_unit = "millions"
    model.source = DataSource.EXTRACT
    model.notes += " Rf/Kd usan supuestos editables, no quotes observadas."
    model.extract_log = dict(provider=snapshot.source, observed_at=snapshot.observed_at,
                             confidence=snapshot.confidence, warnings=snapshot.warnings+warnings)
    return model


def assumptions_from_mapping(payload: dict[str, Any], source: DataSource = DataSource.N8N) -> DCFAssumptions:
    """Normalize explicit provider/analyst inputs; missing observations never become demo values."""
    import math
    def take(*names):
        for name in names:
            value = payload.get(name)
            if value is not None:
                number = float(value)
                if not math.isfinite(number):
                    raise ValueError(f"Input no finito: {name}")
                return number
        raise ValueError("Falta input explícito: "+"/".join(names))
    units = payload.get("units", "absolute")
    if units not in {"absolute", "millions"}:
        raise ValueError("units debe ser absolute o millions")
    scale = 1_000_000. if units == "absolute" else 1.
    # Monetary amounts and share counts use the SAME scale; price stays unscaled.
    money = lambda *keys: take(*keys)/scale
    revenue = money("revenue", "totalRevenue")
    debt, cash, market = money("totalDebt", "debt"), money("cash", "totalCash"), money("marketCap")
    growth, margins = payload.get("growth"), payload.get("ebit_margin")
    import json
    growth = json.loads(growth) if isinstance(growth, str) else growth
    margins = json.loads(margins) if isinstance(margins, str) else margins
    if not isinstance(growth, list) or not isinstance(margins, list) or not growth or not margins:
        raise ValueError("Se requieren previsiones explícitas growth y ebit_margin")
    ticker = str(payload.get("ticker") or payload.get("symbol") or "MANUAL").upper()
    model = DCFAssumptions(
        ticker=ticker, company=str(payload.get("company") or ticker),
        currency=str(payload.get("currency") or "USD"), amount_unit="millions", source=source,
        n_years=int(payload.get("n_years", len(growth))), revenue0=revenue,
        growth=[float(x) for x in growth], ebit_margin=[float(x) for x in margins],
        cash=cash, gross_debt=debt, debt_value_market=debt, equity_value_market=market,
        market_price=take("price", "currentPrice"), shares_basic=money("sharesOutstanding"),
        beta_levered=take("beta"), rf=take("rf"), kd=take("kd"), erp=take("erp"),
        tax_rate=take("tax_rate"), g_terminal=take("g_terminal"),
        da_pct_sales=take("da_pct_sales"), capex_pct_sales=take("capex_pct_sales"),
        nwc_pct_sales=take("nwc_pct_sales"), nwc0=money("nwc0"),
        deferred_revenue0=0., lease_pv=money("lease_pv") if payload.get("lease_pv") is not None else 0.,
        options_rsu=0., sbc_proceeds=0.,
        notes="Inputs explícitos. Bridge adicional/dilución no suministrados requieren revisión.",
        extract_log=dict(provider=source.value, units_in=units, units_out="millions",
                         pulled_at=datetime.now(timezone.utc).isoformat()))
    return model


def assumptions_from_csv(content: bytes) -> DCFAssumptions:
    frame = pd.read_csv(BytesIO(content))
    mapping: dict[str, Any] = {}
    if {"field", "value"}.issubset({c.lower() for c in frame.columns}):
        cols = {c.lower(): c for c in frame.columns}
        for _, row in frame.iterrows():
            mapping[str(row[cols["field"]])] = row[cols["value"]]
    elif len(frame) == 1:
        mapping = frame.iloc[0].to_dict()
    else:
        mapping = {str(k): v for k, v in frame.set_index(frame.columns[0]).iloc[:, 0].to_dict().items()}
    model = assumptions_from_mapping(mapping, DataSource.UPLOAD)
    model.notes = "Carga CSV/Excel del analista."
    return model


def try_extract(ticker: str, **capital_inputs) -> tuple[DCFAssumptions | None, str]:
    try:
        return assumptions_from_yahoo(ticker, **capital_inputs), "ok"
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)
