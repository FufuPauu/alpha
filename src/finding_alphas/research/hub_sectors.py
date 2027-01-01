"""Sector-specific diagnostics on reconciled accounts. No missing value imputation."""

from math import isfinite
from statistics import median


def policy(code, income):
    block = None
    if code == "financials.banks":
        method = "Banca · patrimonio"
    elif code.startswith("financials.insurance"):
        method = "Seguros · patrimonio"
    elif code in {"financials.credit", "financials.investment_companies"} or (
        code in {"financials.market_services", "financials.asset_wealth"}
        and any(
            r.get("code") == "interest_income_net" and any(v is not None for v in r["values"]) for r in income
        )
    ):
        method = "Intermediación financiera"
        block = "Se requiere un modelo de patrimonio y capital regulatorio. FCFF industrial excluido."
    elif code.startswith("real_estate."):
        method = "Inmobiliario"
        block = "Se requiere contrastar NAV y flujos inmobiliarios recurrentes. FCFF industrial excluido."
    elif code.startswith(("energy.", "materials.")):
        method = "Cíclicas · margen normalizado"
    elif code.startswith(("tech.", "healthcare.innovative", "healthcare.medical_devices")):
        method = "Innovación · I+D"
    elif code.startswith(("utilities.", "communication_services.telecom")):
        method = "Infraestructura · reinversión"
    else:
        method = "Operativa · conversión de caja"
    return {"code": code, "method": method, "block": block}


def metrics(policy, years):
    if not years:
        return {}
    code = policy["code"]
    current = years[0]["values"]
    prior = years[1]["values"] if len(years) > 1 else {}
    result = {}

    def ratio(label, a, b):
        if a is not None and b is not None and b > 0 and isfinite(a / b):
            result[label] = a / b

    if policy["block"] or code == "financials.banks" or code.startswith("financials.insurance"):
        equity = current.get("common_equity")
        previous = prior.get("common_equity")
        if equity and previous and min(equity, previous) > 0:
            ratio("ROE medio", current.get("net_income"), (equity + previous) / 2)
        ratio("Patrimonio / activo", equity, current.get("assets"))
        if code.startswith("financials.insurance"):
            ratio("Dividendos / beneficio", current.get("dividends"), current.get("net_income"))
        return result

    sales = current.get("revenue")
    ratio("Margen operativo", current.get("ebit"), sales)
    ratio("Inversión / ventas", current.get("capex"), sales)
    if code.startswith(("energy.", "materials.")):
        margins = [
            v["ebit"] / v["revenue"]
            for v in (r["values"] for r in years[:5])
            if "ebit" in v and v.get("revenue", 0) > 0
        ]
        if len(margins) >= 3 and all(map(isfinite, margins)):
            result[f"Margen mediano ({len(margins)} ejercicios)"] = median(margins)
    elif code.startswith(("tech.", "healthcare.")):
        if "research_development" in current:
            ratio("I+D / ventas", abs(current["research_development"]), sales)
    elif code.startswith(("utilities.", "communication_services.telecom")):
        ratio("Inversión / flujo operativo", current.get("capex"), current.get("cfo"))
    elif "cfo" in current and "capex" in current:
        ratio("Flujo libre / beneficio", current["cfo"] - current["capex"], current.get("net_income"))
    return result
