"""Explicit, fail-closed mapping for Financial Hub annual statements.

Raw MCP packets are not rewritten. This module creates a separately auditable
view for the existing valuation routines, checks identities, and attaches the
source capture for every mapped line item.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from math import isfinite


MAPPING_VERSION = "financial-hub-annual-statements-1"
STATEMENTS = ("IS", "BS", "CF", "ratios")
REQUIRED_CODES = {
    "IS": {"total_revenue", "operating_income", "pretax_income", "income_tax"},
    "BS": {"cash", "total_assets", "total_liabilities", "total_equity", "total_debt", "shares_outstanding"},
    "CF": {"cash_f_operating_activities", "capital_expenditures", "free_cash_flow"},
    "ratios": {"gross_margin", "roe", "roic", "interest_coverage"},
}
FINANCIAL_CODES = {
    "IS":{"net_income","total_revenue"},
    "BS":{"total_assets","total_liabilities","total_equity","shares_outstanding"},
    "CF":{"dividends_paid"},
    "ratios":{"roe","book_value_per_share"},
}
FIELD_MAP = {
    "revenue": ("IS", "total_revenue"), "cost_of_goods": ("IS", "cost_of_goods"),
    "gross_profit": ("IS", "gross_profit"), "ebit": ("IS", "operating_income"),
    "ebitda": ("IS", "ebitda"), "depreciation": ("IS", "depreciation_amortization"),
    "interest_expense": ("IS", "interest_expense"), "pretax_income": ("IS", "pretax_income"),
    "tax": ("IS", "income_tax"), "net_income": ("IS", "net_income"),
    "research_development": ("IS", "rd_expense"), "stock_compensation": ("CF", "stock_based_compensation"),
    "cfo": ("CF", "cash_f_operating_activities"), "capex": ("CF", "capital_expenditures"),
    "free_cash_flow_reported": ("CF", "free_cash_flow"), "dividends_paid": ("CF", "dividends_paid"),
    "cash": ("BS", "cash"), "short_term_investments": ("BS", "short_term_investments"),
    "accounts_receivable": ("BS", "accounts_receivable"), "inventory": ("BS", "inventory"),
    "current_assets": ("BS", "total_current_assets"), "assets": ("BS", "total_assets"),
    "current_liabilities": ("BS", "total_current_liabilities"),
    "total_liabilities": ("BS", "total_liabilities"), "debt": ("BS", "total_debt"),
    "short_term_borrowings": ("BS", "short_term_borrowings"),
    "current_portion_long_term_debt": ("BS", "long_term_debt_current"),
    "common_equity": ("BS", "total_equity"), "shares_outstanding": ("BS", "shares_outstanding"),
    "provider_roe": ("ratios", "roe"), "provider_roic": ("ratios", "roic"),
    "provider_gross_margin": ("ratios", "gross_margin"),
    "provider_net_debt": ("ratios", "net_debt"),
    "provider_net_debt_to_ebitda": ("ratios", "net_debt_to_ebitda"),
    "provider_interest_coverage": ("ratios", "interest_coverage"),
}


class FinancialHubMappingError(ValueError):
    """The MCP statement packet cannot safely be mapped to model inputs."""


def _financial_data(section: dict, statement: str):
    if not isinstance(section, dict) or section.get("status") != "AVAILABLE":
        raise FinancialHubMappingError(f"El estado {statement} no está disponible en Financial Hub.")
    structured = section.get("data")
    if not isinstance(structured, dict):
        raise FinancialHubMappingError(f"El paquete {statement} no contiene structuredContent.")
    if structured.get("dataset") != "get_financials.statements":
        raise FinancialHubMappingError(f"Dataset MCP inesperado para {statement}.")
    envelope = structured.get("data")
    payload = envelope.get("data") if isinstance(envelope, dict) else None
    if not isinstance(payload, dict) or not isinstance(payload.get("periods"), list) or not isinstance(payload.get("rows"), list):
        raise FinancialHubMappingError(f"La respuesta {statement} no contiene periodos y filas tipados.")
    truncated = payload.get("_truncated")
    if truncated:
        raise FinancialHubMappingError(f"Financial Hub truncó el estado {statement}; no se aprueba el mapeo completo.")
    capture = section.get("capture")
    if not isinstance(capture, dict) or capture.get("source") != "financial-hub-mcp" or not capture.get("sha256"):
        raise FinancialHubMappingError(f"Falta la captura MCP verificable para {statement}.")
    return payload, capture


def _row_index(payload, statement, *, financial=False, capital_budget=False):
    periods = payload["periods"]
    if not periods:
        raise FinancialHubMappingError(f"El estado {statement} está vacío.")
    keys = []
    for period in periods:
        end = period.get("periodEnd")
        label = period.get("fiscalLabel")
        if not isinstance(end, str) or not isinstance(label, str):
            raise FinancialHubMappingError(f"Metadatos de periodo inválidos en {statement}.")
        keys.append((label, end))
    if len(set(keys)) != len(keys) or any(b[1]<=a[1] for a,b in zip(keys,keys[1:])):
        raise FinancialHubMappingError(f"Hay periodos duplicados en {statement}.")
    rows = {}
    for row in payload["rows"]:
        code = row.get("code") if isinstance(row, dict) else None
        if not isinstance(code, str) or not code.strip() or code in rows:
            raise FinancialHubMappingError(f"Código de fila vacío o duplicado en {statement}.")
        values = row.get("values")
        if not isinstance(values, list) or len(values) != len(periods):
            raise FinancialHubMappingError(f"Alineación de valores y periodos inválida para {statement}.{code}.")
        for value in values:
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value)):
                raise FinancialHubMappingError(f"Valor numérico no válido en {statement}.{code}.")
        rows[code] = row
    missing = (FINANCIAL_CODES if financial else REQUIRED_CODES)[statement] - rows.keys()
    # FCFF uses reconciled IS/BS/CF values. Optional vendor ratios are diagnostics.
    if missing and not (capital_budget and not financial and statement=="ratios" and rows):
        raise FinancialHubMappingError(f"Faltan códigos requeridos en {statement}: {', '.join(sorted(missing))}.")
    return keys, rows


def _close(actual, expected, *, relative=0.015, absolute=1.0):
    return abs(actual - expected) <= max(absolute, relative * max(abs(actual), abs(expected)))


def map_annual_statements(sections: dict, *, expected_currency: str | None = None, consolidated=False, financial=False, capital_budget=False, as_of=None):
    """Map IS/BS/CF/ratios to dated model inputs without editing provider values."""
    payloads, captures, indexes = {}, {}, {}
    for statement in STATEMENTS:
        payloads[statement], captures[statement] = _financial_data(sections.get(statement), statement)
        keys, indexes[statement] = _row_index(payloads[statement], statement,financial=financial,
                                               capital_budget=capital_budget)
        if statement == "IS":
            canonical_keys = keys
        elif keys != canonical_keys:
            raise FinancialHubMappingError("Los cuatro estados no comparten los mismos periodos fiscales.")

    currencies = {period.get("reportingCurrency") for payload in payloads.values() for period in payload["periods"]}
    currencies |= {period.get("valueCurrency") for payload in payloads.values() for period in payload["periods"]}
    currencies.discard(None)
    if len(currencies) != 1 or expected_currency and currencies != {expected_currency}:
        raise FinancialHubMappingError(f"Moneda de estados discordante o no verificada: {sorted(currencies)}.")
    currency = next(iter(currencies))

    fields = FIELD_MAP
    if capital_budget:
        fields = FIELD_MAP | {"current_debt_total": ("BS", "debt_current"),
                              "accounts_payable": ("BS", "accounts_payable")}
    annual = []
    checks = []
    for index, (label, period_end) in reversed(list(enumerate(canonical_keys))):
        values, lineage = {}, {}
        for field, (statement, code) in fields.items():
            row = indexes[statement].get(code)
            value = row["values"][index] if row else None
            if value is not None:
                values[field] = float(value)
                lineage[field] = {"statement": statement, "code": code, "label": row.get("labelEn"),
                                  "unit": row.get("unit"), "capture_sha256": captures[statement]["sha256"]}
        if values.get("cash") is not None and values.get("short_term_investments") is not None:
            values["cash_and_short_term_investments"] = values["cash"] + values["short_term_investments"]
        if values.get("dividends_paid") is not None:
            # The signed provider cash-flow value stays in lineage; the derived payout basis is positive cash paid.
            values["dividends"] = abs(values["dividends_paid"])
            lineage["dividends"] = {"formula": "abs(CF.dividends_paid)", "inputs": ["dividends_paid"]}
        if values.get("debt") is not None and values.get("cash") is not None:
            values["net_debt_ex_short_term_investments"] = values["debt"] - values["cash"]
            if values.get("short_term_investments") is not None:
                values["net_debt_incl_short_term_investments"] = values["debt"] - values["cash"] - values["short_term_investments"]

        meta = payloads["IS"]["periods"][index]
        # A joined row was not available until its last component was published.
        published = []
        end = date.fromisoformat(period_end)
        if as_of and end>as_of.date():
            raise FinancialHubMappingError("Ejercicio posterior a la captura.")
        for section in STATEMENTS:
            value = payloads[section]["periods"][index].get("publishedOn")
            if value is None:
                continue
            if not isinstance(value,str):
                raise FinancialHubMappingError(f"Fecha de publicación inválida en {section}.")
            instant = datetime.fromisoformat(value.replace("Z","+00:00"))
            if instant.tzinfo is None and len(value)>10:
                raise FinancialHubMappingError(f"Falta zona horaria en la publicación de {section}.")
            if instant.date()<end or (as_of and (instant>as_of if instant.tzinfo else instant.date()>as_of.date())):
                raise FinancialHubMappingError(f"Publicación fuera de fecha en {section}.")
            if instant.tzinfo and as_of and as_of.tzinfo:
                instant = instant.astimezone(as_of.tzinfo)
            published.append(instant.date().isoformat())
        row = {"period_end": period_end, "fiscal_label": label, "currency": currency,
               "published_on": max(published) if len(published)==len(STATEMENTS) else None,
               "filing_ids": meta.get("filingIds", []),
               "values": values, "lineage": lineage, "checks": []}
        balance_equity = values.get("common_equity")
        if consolidated:
            inclusive = indexes["BS"].get("total_equity_including_nci")
            if inclusive and inclusive["values"][index] is not None:
                balance_equity = float(inclusive["values"][index])
                values["consolidated_equity"] = balance_equity
                if "common_equity" in values:
                    values["minorities"] = balance_equity-values["common_equity"]
                    lineage["minorities"] = dict(formula="consolidated_equity - common_equity")
                lineage["consolidated_equity"] = dict(statement="BS", code=inclusive["code"],
                    unit=inclusive.get("unit"), capture_sha256=captures["BS"]["sha256"])
        # Recompute accounting identities against the original MCP values.
        for name, left, right in (
            ("BALANCE_SHEET", values.get("assets"), (values["total_liabilities"] + balance_equity)
             if values.get("total_liabilities") is not None and balance_equity is not None else None),
            ("GROSS_PROFIT", values.get("gross_profit"),
             values.get("revenue") - values.get("cost_of_goods") if None not in (values.get("revenue"), values.get("cost_of_goods")) else None),
            ("FREE_CASH_FLOW", values.get("free_cash_flow_reported"),
             values.get("cfo") - abs(values.get("capex")) if None not in (values.get("cfo"), values.get("capex")) else None),
        ):
            status = "INSUFFICIENT_FIELDS" if left is None or right is None else "PASS" if _close(left, right) else "FAIL"
            check = {"code": name, "status": status, "actual": left, "recomputed": right,
                     "relative_tolerance": 0.015, "period_end": period_end}
            checks.append(check); row["checks"].append(check)
        annual.append(row)

    required = {"revenue", "ebit", "pretax_income", "tax", "capex", "depreciation", "debt", "cash", "common_equity", "shares_outstanding"}
    if financial:
        required = {"common_equity","shares_outstanding","net_income","dividends","revenue"}
    current = annual[0]["values"] if annual else {}
    older = annual[1]["values"] if len(annual) > 1 else {}
    missing = sorted(required - current.keys())
    if not older.get("revenue"):
        missing.append("prior_year_revenue")
    failures = [check for check in checks if check["status"] == "FAIL"]
    point_in_time = all(row.get("published_on") for row in annual)
    status = "REJECTED" if failures else "MAPPED_PIT_INCOMPLETE" if not point_in_time else "MAPPED_INPUTS_INCOMPLETE" if missing else "MAPPED_INPUTS_READY_FOR_PRICE_AND_MODEL_GATES"
    return {"version": MAPPING_VERSION, "status": status, "currency": currency,
            "annual": annual, "checks": checks, "failed_checks": failures,
            "required_financial_inputs": sorted(required), "missing_inputs": sorted(set(missing)),
            "point_in_time_dates_complete": point_in_time,
            "capture_hashes": {key: value["sha256"] for key, value in captures.items()},
            "source_policy": "FINANCIAL_HUB_MCP_ONLY",
            "raw_packets_unchanged": True,
            "limitations": ["La fecha fiscal no sustituye a la fecha de publicación; sin publishedOn no se permite replay point-in-time.",
                            "El mapeo contable no incorpora por sí mismo cotización, FX, estimaciones, bonos ni controles sectoriales."]}
