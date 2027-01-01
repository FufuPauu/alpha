"""Line-item screener limited to integrity-checked Financial Hub analyses."""

from __future__ import annotations

from math import isfinite

from .financial_hub_pipeline import SOURCE_ID, verify_capture


METRICS = {
    "revenue": "Ingresos", "gross_profit": "Beneficio bruto", "ebit": "EBIT",
    "net_income": "Beneficio neto", "pretax_income": "Beneficio antes de impuestos",
    "assets": "Activos", "liabilities": "Pasivos", "equity": "Patrimonio total",
    "common_equity": "Patrimonio atribuible", "cash": "Efectivo", "debt": "Deuda total",
    "current_assets": "Activos corrientes", "current_liabilities": "Pasivos corrientes",
    "cfo": "Flujo de caja operativo", "capex": "Inversiones (CAPEX)",
    "depreciation": "Depreciación y amortización", "diluted_shares": "Acciones diluidas",
    "dividends": "Dividendos pagados", "research_development": "I+D",
    "stock_compensation": "Compensación en acciones", "interest_expense": "Gastos financieros",
}


def _verified_snapshot(snapshot, capture_verifier=verify_capture):
    if snapshot.get("data_source_policy") != "FINANCIAL_HUB_MCP_ONLY":
        return False
    captures = (snapshot.get("financial_hub_mcp") or {}).get("captures") or []
    return bool(captures) and all(
        isinstance(row, dict) and row.get("source") == SOURCE_ID and capture_verifier(row)
        for row in captures
    )


def screen_snapshots(snapshots, *, metric="revenue", q="", minimum=None, maximum=None,
                     capture_verifier=verify_capture):
    """Return one newest dated, traceable statement observation per company."""
    if metric not in METRICS:
        raise ValueError("Partida financiera no admitida.")
    for bound in (minimum, maximum):
        if bound is not None and (isinstance(bound, bool) or not isinstance(bound, (int, float)) or not isfinite(bound)):
            raise ValueError("El umbral debe ser un número finito.")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValueError("El mínimo no puede superar el máximo.")

    query = q.strip().casefold()
    rows = []
    for snapshot in snapshots:
        if not _verified_snapshot(snapshot, capture_verifier):
            continue
        symbol = str(snapshot.get("symbol") or "")
        name = str(snapshot.get("name") or symbol)
        if query and query not in symbol.casefold() and query not in name.casefold():
            continue
        annual = sorted(snapshot.get("annual") or [], key=lambda row: row.get("period_end") or "", reverse=True)
        for period in annual:
            values = period.get("values") or {}
            value = values.get(metric)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
                continue
            if minimum is not None and value < minimum or maximum is not None and value > maximum:
                continue
            observation = (period.get("observations") or {}).get(metric) or {}
            if observation.get("source") != SOURCE_ID:
                continue
            captures = (snapshot.get("financial_hub_mcp") or {}).get("captures") or []
            rows.append({"analysis_id": snapshot.get("id"), "symbol": symbol, "name": name,
                "as_of": snapshot.get("as_of"), "period_end": period.get("period_end"),
                "published_on": period.get("published_on"), "currency": period.get("currency"),
                "metric": metric, "label": METRICS[metric], "value": value,
                "balance_check": period.get("balance"), "observation": observation,
                "capture_hashes": [item.get("sha256") for item in captures]})
            break
    return sorted(rows, key=lambda row: (-row["value"], row["symbol"]))
