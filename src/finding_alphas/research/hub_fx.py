'''Daily reference FX for analysis and the forward simulation only.'''
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path

from ..adapters.financial_hub_mcp import DEFAULT_ENDPOINT, FinancialHubMCPError
from ..market_data.models import decimal
from .financial_hub_pipeline import capture_daily_history, capture_tool_call, persist_capture, verify_capture


def pair_id(data, currency):
    pairs = data["data"]["data"]["pairs"]
    pair, = [p for p in pairs if p.get("base") == "EUR" and p.get("quote") == currency
             and p.get("type") == "pair" and p.get("symbol") == "EUR"+currency]
    return pair["listingId"]


def collect_fx(client, directory, currency, *, history=False):
    if currency == "EUR":
        return []
    try:
        table = capture_tool_call(client, "get_markets", {"view":"fx"})
        first = persist_capture(directory, table)
        listing = pair_id(table["raw_result"]["structuredContent"], currency)
        bars = capture_daily_history(client, listing) if history else capture_tool_call(
            client, "get_prices", dict(kind="bars", listingId=listing,
                                       params=dict(range="1m", resolution="1d", pageSize=50)))
        return [first, persist_capture(directory, bars)]
    except (FinancialHubMCPError, ValueError, TypeError, KeyError):
        return []


def reference_fx(refs, currency, day, stamp):
    if currency == "EUR":
        return dict(eur_per_unit="1", date=day, source=DEFAULT_ENDPOINT)
    if not refs:
        return None
    data,dates,closes = validated_bars(refs,currency,stamp)
    if day not in dates:
        return None
    rate = decimal(closes[dates.index(day)], positive=True)
    return dict(eur_per_unit=str(Decimal(1)/rate), date=day, source=DEFAULT_ENDPOINT,
                pair="EUR"+currency, listing_id=data["listingId"])


def validated_bars(refs,currency,stamp):
    if len(refs) != 2 or not all(verify_capture(r) and timedelta(0) <=
            stamp-datetime.fromisoformat(r["captured_at"]) < timedelta(minutes=10) for r in refs):
        raise ValueError("Capturas FX inválidas")
    table, chart = [json.loads(Path(r["path"]).read_bytes())["raw_result"]["structuredContent"] for r in refs]
    data = chart["data"]
    if (table["dataset"] != "get_markets.fx" or chart["dataset"] != "get_prices.bars"
            or data["listingId"] != pair_id(table, currency) or data["resolution"] != "1d"
            or data.get("truncated")):
        raise ValueError("Identidad FX incorrecta")
    dates, closes = data["bars"]["t"], data["bars"]["c"]
    if len(dates) != len(closes) or dates != sorted(set(dates)):
        raise ValueError("Serie FX desalineada")
    return data,dates,closes


def risk_fx_histories(client,directory,currencies,clock):
    histories = {}
    for currency in sorted(set(currencies)-{"EUR"}):
        refs = collect_fx(client,directory,currency,history=True)
        if not refs:
            continue
        try:
            _,dates,closes = validated_bars(refs,currency,clock())
            quotes = {day:float(decimal(rate,positive=True)) for day,rate in zip(dates,closes)}
        except (ValueError,TypeError,KeyError):
            continue
        histories[currency] = dict(quotes=quotes,capture=refs[-1]["sha256"])
    return histories
