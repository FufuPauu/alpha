"""Dated FY consensus from the same issuer packet as the accounting statements."""
from datetime import date
from math import isclose, isfinite


def consensus(block, instrument, currency, annual, cut, *, financial):
    latest_fy = annual["fiscal_label"]
    fields = ("net_income",) if financial else ("revenue", "ebit", "capital_expenditures")
    if (not isinstance(block, dict) or block.get("instrumentId") != instrument
            or block.get("currency") != currency or block.get("period") != "FY"
            or not isinstance(block.get("fields"), list) or not str(latest_fy).isdigit()):
        return []
    estimates = {}
    for code in fields:
        rows = [r for r in block["fields"] if isinstance(r, dict) and r.get("code") == code]
        if len(rows) != 1 or rows[0].get("unit") != "money":
            continue
        columns = [rows[0].get(k) for k in ("fiscalLabel", "estAvg", "estCount", "estimateDate", "isReported", "actual")]
        if not all(isinstance(col, list) and len(col) == len(columns[0]) for col in columns):
            continue
        labels = columns[0]
        if labels.count(latest_fy) != 1:
            continue
        idx = labels.index(latest_fy)
        actual = columns[5][idx]
        reference = annual["values"].get("capex" if code == "capital_expenditures" else code)
        if (columns[4][idx] is not True or type(actual) not in (int, float) or reference is None
                or not isclose(actual, reference, rel_tol=.015, abs_tol=1)):
            continue
        for label, amount, count, vintage, reported in zip(*columns[:5]):
            if (labels.count(label) != 1 or reported is not False or type(count) is not int or count < 3
                    or type(amount) not in (int, float) or not isfinite(amount)
                    or (code == "revenue" and amount <= 0) or (code == "capital_expenditures" and amount < 0)):
                continue
            try:
                age = (cut - date.fromisoformat(vintage)).days
            except (TypeError, ValueError):
                continue
            if 0 <= age <= 120 and isinstance(label, str):
                estimates.setdefault(label, {})[code] = dict(value=amount, count=count, date=vintage)
    periods = []
    required = {"net_income"} if financial else {"revenue", "ebit"}
    for year in range(int(latest_fy) + 1, int(latest_fy) + 4):
        points = estimates.get(str(year), {})
        if not required <= points.keys():
            break
        periods.append(dict(fiscal_year=year, **points))
    return periods
