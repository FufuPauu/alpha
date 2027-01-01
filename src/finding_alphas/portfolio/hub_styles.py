"""Long-only paper mandate. Size and style may overlap, capital never does."""
from math import isfinite

from ..research.valuation import adjacent


STRATEGY = "VALUE_GROWTH_LARGE_CAP_1"
LARGE_CAP_EUR = 10_000_000_000
VALUE_DISCOUNT = .20
GROWTH_CAGR = .10


def number(x):
    return x if type(x) in (int,float) and isfinite(x) else None


def profile(snapshot):
    """Evaluate the latest verified fiscal data, without extrapolating growth twice."""
    m = snapshot["metrics"]
    thesis = snapshot["thesis"]
    objective = number(thesis.get("objective"))
    quote = float(snapshot["quote"]["price"])
    historical = number(thesis.get("historical_price"))
    value_base = min(objective,historical) if objective is not None and historical is not None else objective
    if thesis.get("consensus") and historical is None:
        value_base = None
    discount = 1-quote/value_base if value_base and value_base>0 and quote>0 else None
    cap = number(m.get("market_cap_eur"))
    fcf = number(m.get("free_cash_flow"))
    profit = number(m.get("net_income"))
    roic = number(m.get("roic"))
    years = snapshot.get("annual") or []
    cagr = forward = None
    if len(years)>=4 and all(adjacent(years[i]["period_end"],years[i+1]["period_end"]) for i in range(3)):
        sales = [number(y["values"].get("revenue")) for y in years[:4]]
        if all(x and x>0 for x in sales):
            cagr = (sales[0]/sales[-1])**(1/3)-1
            consensus = years[0].get("consensus") or []
            if consensus:
                estimate = number(consensus[0].get("revenue",{}).get("value"))
                if estimate is not None:
                    forward = estimate/sales[0]-1
    styles = []
    cash_positive = fcf is not None and fcf>0
    profitable = profit is not None and profit>0
    if cash_positive and discount is not None and quote<=value_base*(1-VALUE_DISCOUNT):
        styles.append("VALUE")
    if (cash_positive and cagr is not None and cagr>=GROWTH_CAGR and roic is not None
            and roic>thesis["rate"] and (forward is None or forward>0)):
        styles.append("GROWTH")
    if cap is not None and cap>=LARGE_CAP_EUR and profitable and cash_positive:
        styles.append("LARGE_CAP")
    return dict(strategy=STRATEGY,styles=styles,cap_eur=cap,discount=discount,sales_cagr=cagr,
                value_base=value_base,
                forward_sales=forward,roic=roic,positive_fcf=cash_positive,profitable=profitable)
