"""Entry evidence and deployment schedule for the forward simulation."""
from datetime import date, timedelta
from math import isfinite, prod

from scipy.stats import binomtest

ALPHA = .05
MAX_WEIGHT = .10
TARGET = .95
DAYS = 42
BLOCK = 21


def _blocks(points, side, calendar):
    series = {p["date"]:p["value"] for p in points}
    dates = list(calendar) if calendar is not None else list(series)
    if (len(series)!=len(points) or list(series)!=sorted(series) or dates!=sorted(set(dates))
            or type(side) not in (int,float) or not 0<=side<1
            or any(type(v) not in (int,float) or not isfinite(v) or v<=-1 for v in series.values())):
        return {}
    result = {}
    for i in range(len(dates),BLOCK-1,-BLOCK):
        block = dates[i-BLOCK:i]
        if all(d in series for d in block):
            value = prod(1.+series[d] for d in block)*(1-side)**2-1
            if not isfinite(value):
                return {}
            result[tuple(block)] = value
    return result


def _test(returns):
    n = len(returns)
    wins = sum(r>0 for r in returns)
    return dict(blocks=n,wins=wins,sessions=BLOCK,
                p=float(binomtest(wins,n,.5,alternative="greater").pvalue) if n>=12 else None)


def evidence(points, side, calendar=None):
    """Test P(net EUR price return > 0) > 1/2 on disjoint trading months."""
    returns = list(_blocks(points,side,calendar).values())
    total = prod(1+r for r in returns)-1 if returns else None
    if total is None or not isfinite(total):
        return _test([]) | dict(compounded=None)
    return _test(returns) | dict(compounded=total)


def compare_peers(assets, tests, side):
    """Descriptive only. Compare the same entry close and all 21 EUR sessions."""
    from statistics import mean
    windows = {}
    for s in assets:
        dates = s["filter_trace"]["dates"][-505:]
        blocks = _blocks(s["risk_points"],0.,dates[-504:])
        previous = dict(zip(dates[1:],dates))
        for days, value in blocks.items():
            if days[0] in previous:
                key = (previous[days[0]],*days)
                windows.setdefault(key,{})[s["isin"]] = value
    groups = {s["isin"]:s["company"].get("instrument_id") or s["isin"] for s in assets}
    spreads = {isin:[] for isin in tests}
    for block in windows.values():
        for isin,value in block.items():
            peers = {}
            for other,gross in block.items():
                if groups[other]!=groups[isin]:
                    peers.setdefault(groups[other],[]).append(gross)
            if len(peers)>=3:
                benchmark = mean(mean(values) for values in peers.values())
                spreads[isin].append((1+value)*(1-side)**2-1-benchmark)
    relative = {k:_test(rows) for k,rows in spreads.items()}
    adjust(relative)
    for k,row in relative.items():
        tests[k]["relative"] = row


def adjust(tests):
    """Holm step-down within one review, counting unavailable tests conservatively."""
    for row in tests.values():
        p = row["p"]
        if type(p) not in (int,float) or not 0<=p<=1:
            row["p"] = None
    floor = 0.
    for index,key in enumerate(sorted(tests,key=lambda k: tests[k]["p"] if tests[k]["p"] is not None else 1.)):
        row = tests[key]
        p = row["p"]
        floor = max(floor,min(1.,(len(tests)-index)*(p if p is not None else 1.)))
        row.update(adjusted=floor if p is not None else None,passed=p is not None and floor<=ALPHA,
                   family=len(tests),alpha=ALPHA)


def deployment(book,day):
    start = date.fromisoformat(book.setdefault("deployment_start",day))
    elapsed = max(0,(date.fromisoformat(day)-start).days)
    invested = book["nav"]-book["cash"]
    reserved = sum(o["budget"] for o in book["pending"].values())
    target = round(TARGET*book["nav"])
    pace = round(target*min(1.,elapsed/DAYS))
    return dict(start=start.isoformat(),deadline=(start+timedelta(days=DAYS)).isoformat(),
                target=target,invested=invested,reserved=reserved,pace=pace,
                gap=max(0,target-invested),behind=max(0,pace-invested-reserved))
