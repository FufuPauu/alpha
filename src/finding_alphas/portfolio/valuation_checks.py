from math import isfinite


# Outside this range, the valuation needs reconciliation before it can size a trade.
MAX_DECISION_UPSIDE = 2.0


def anomalous_valuation(snapshot):
    valuation = snapshot.get("valuation") or {}
    upside = valuation.get("upside")
    if upside is None:
        return False
    if not isfinite(upside) or not -1 <= upside <= MAX_DECISION_UPSIDE:
        return True
    uncertainty = valuation.get("uncertainty") or {}
    quantiles = [uncertainty[key] for key in ("p10", "p50", "p90") if uncertainty.get(key) is not None]
    if any(not isfinite(value) for value in quantiles) or quantiles != sorted(quantiles):
        return True
    assumptions = valuation.get("assumptions") or {}
    price, reference = valuation.get("price"), assumptions.get("comparison_price")
    return bool(price is not None and reference and reference > 0
                and (not isfinite(price) or not -1 <= price / reference - 1 <= MAX_DECISION_UPSIDE))
