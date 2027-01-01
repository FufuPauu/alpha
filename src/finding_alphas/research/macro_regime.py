"""Observable macro stress with a persistent, forward-filtered HMM."""
from bisect import bisect_right
import csv
from datetime import date, timedelta
from io import StringIO

import numpy as np

from finding_alphas.adapters.http import SourceError
from finding_alphas.db import Jsonb, now
from .factor_sources import macro_vintage
from .quant_regimes import filter_hmm, fit_hmm


KEY = "macro_regime:current"
SERIES = ("T10Y2Y", "BAMLH0A0HYM2", "VIXCLS", "WALCL", "WTREGEN", "RRPONTSYD")
DEFENSIVE = {"consumer defensive", "consumer staples", "utilities", "healthcare", "health care",
             "staples", "pharma", "salud", "consumo defensivo"}


def macro_regime(series, *, as_of):
    """Estimate a US liquidity proxy (Fed assets less TGA and reverse repos)."""
    observed = {key: sorted((d, v) for d, v in series.get(key, {}).items()
                            if d < as_of.date() and np.isfinite(v)) for key in SERIES}
    cutoff = as_of.date()-timedelta(days=365*5)
    market = {d for d, _ in observed["VIXCLS"] if d >= cutoff}
    times = {key: [d for d, _ in xs] for key, xs in observed.items()}
    def last(key, day, *, freshness):
        i = bisect_right(times[key], day)-1
        if i >= 0 and (day-times[key][i]).days <= freshness:
            return observed[key][i][1]

    def liquidity(day):
        assets, treasury, reverse = (last(key, day, freshness=14) for key in SERIES[3:])
        if None not in (assets, treasury, reverse):
            return assets/1000 - treasury/1000 - reverse

    rows = []
    for day in sorted(market):
        # Conservative delay for weekly monetary aggregates. Daily market series
        # are used after their observation sessions, before the next session.
        lag = day-timedelta(days=8)
        net, previous = liquidity(lag), liquidity(lag-timedelta(days=28))
        inputs = [last(key, day, freshness=4) for key in SERIES[:3]]
        if None not in (*inputs, net, previous):
            rows.append((day, [-inputs[0], inputs[1], inputs[2], previous-net]))
    if len(rows) < 260 or (as_of.date()-rows[-1][0]).days > 7:
        return dict(status="INSUFFICIENT_MACRO_COVERAGE", observations=len(rows))
    x = np.asarray([value for _, value in rows])
    split = len(x)-max(21, len(x)//10)
    training = x[:split]
    median = np.median(training, axis=0)
    scale = np.maximum(np.std(training, axis=0), 1e-6)
    composite = np.clip((x-median)/scale, -5, 5).mean(axis=1)
    model = fit_hmm(composite[:split], iterations=24)
    if model.get("status") != "FITTED":
        return model
    prefix = filter_hmm(composite[:split], model)
    probabilities = filter_hmm(composite[split:], model, initial=prefix["last"])["last"]
    order = np.argsort(model["means"])
    state = dict(zip(("CYCLICAL", "DEFENSIVE", "CASH"), [probabilities[i] for i in order]))
    return dict(status="FILTERED", probabilities=state, last_observation=str(rows[-1][0]),
        trained_through=str(rows[split-1][0]), observations=len(rows), available_at=as_of.isoformat(),
        equity_cap=1.0-.35*state["CASH"], liquidity_scope="US_FED_NET_LIQUIDITY_PROXY")


def refresh_macro_regime(db, http):
    stamp = now()
    vintage = stamp.date()-timedelta(days=1)
    series, missing, vintages = {}, [], {}
    for key in SERIES:
        try:
            packet = macro_vintage(http, key, vintage=vintage)
            series[key] = packet.get("rows", {})
            vintages[key] = packet.get("status") == "AVAILABLE"
            if packet.get("status") == "FRED_API_KEY_NOT_CONFIGURED":
                public = http.get("fred_public","https://fred.stlouisfed.org/graph/fredgraph.csv",
                    params={"id":key},ttl=21600,max_bytes=2_500_000)
                for row in csv.DictReader(StringIO(public.body.decode("utf-8-sig"))):
                    try:
                        day = date.fromisoformat(row.get("observation_date") or row["DATE"])
                        value = float(row[key])
                    except (KeyError,ValueError,TypeError):
                        continue
                    if day <= vintage and np.isfinite(value):
                        series[key][day] = value
        except (SourceError, ValueError, OSError):
            series[key] = {}
        if not series[key]:
            missing.append(key)
    available = now()
    report = macro_regime(series, as_of=stamp) | dict(sources=list(SERIES), missing=missing,
        series_vintages=vintages, available_at=available.isoformat())
    db.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE
        SET value=excluded.value,updated_at=now() WHERE app_config.value->>'available_at' < excluded.value->>'available_at'""",
        (KEY, Jsonb(report)))
    return report


def regime_limits(regime, sector):
    probabilities = (regime or {}).get("probabilities", {})
    if not probabilities:
        return 1.
    defensive = (sector or "").lower() in DEFENSIVE
    penalty = .25*probabilities["CYCLICAL"] if defensive else .50*probabilities["DEFENSIVE"]
    return 1.-penalty-.25*probabilities["CASH"]
