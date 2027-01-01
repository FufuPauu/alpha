"""Entry evidence and deployment schedule for the forward simulation."""
from datetime import date, timedelta
from math import isfinite, prod

from scipy.stats import binomtest

ALPHA = .05
MAX_WEIGHT = .10
TARGET = .95
DAYS = 42
BLOCK = 21


def evidence(points, side, calendar=None):
    """Test P(net EUR price return > 0) > 1/2 on disjoint trading months."""
    series = {p["date"]:p["value"] for p in points}
    dates = calendar if calendar is not None else list(series)
    returns = []
    for i in range(len(dates),BLOCK-1,-BLOCK):
        block = dates[i-BLOCK:i]
        if all(d in series for d in block):
            returns.append(prod(1+series[d] for d in block)*(1-side)**2-1)
    n = len(returns)
    wins = sum(r>0 for r in returns)
    valid = n>=12 and all(isfinite(r) for r in returns)
    return dict(blocks=n,wins=wins,sessions=BLOCK,
                p=float(binomtest(wins,n,.5,alternative="greater").pvalue) if valid else None)


def adjust(tests):
    """Holm step-down within one review, counting unavailable tests conservatively."""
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
