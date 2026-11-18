"""Offline regressions: rejected observations must retain their reason and scope."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from data.company_data import load_company_data
from data.fetcher import DataFetcher, FetchResult, MarketObservationError, FETCH_SCHEMA
from data.hub_api import HubMarketClient


def yahoo_stub(monkeypatch, *, quote_type="EQUITY", closes=(10., 11.), **quotes):
    calls = []
    frame = pd.DataFrame({"Close": closes, "Volume": np.full(len(closes), 100.)},
                         index=pd.date_range("2025-01-01", periods=len(closes)))
    def history(**kwargs):
        calls.append(kwargs)
        return frame
    stock = SimpleNamespace(info=dict(quoteType=quote_type, currency="USD", **quotes), history=history,
                            income_stmt=pd.DataFrame(), cashflow=pd.DataFrame(), balance_sheet=pd.DataFrame())
    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(Ticker=lambda ticker: stock))
    return calls

def test_yahoo_consolidated_and_common_equity_remain_distinct(monkeypatch,tmp_path):
    yahoo_stub(monkeypatch,currentPrice=12.)
    stock=sys.modules['yfinance'].Ticker('TEST');period=pd.Timestamp('2025-12-31')
    stock.income_stmt=pd.DataFrame({period:{'Total Revenue':100.,'Operating Income':20.}})
    stock.cashflow=pd.DataFrame({period:{'Operating Cash Flow':25.,'Capital Expenditure':-5.}})
    stock.balance_sheet=pd.DataFrame({period:{'Total Assets':200.,'Total Liabilities Net Minority Interest':120.,
        'Stockholders Equity':60.,'Total Equity Gross Minority Interest':80.,'Common Stock Equity':60.,'Minority Interest':20.}})
    result=DataFetcher(tmp_path,retries=1).fetch('TEST');values=result.data['statements'][0]['values']
    assert values['equity']['value']==values['total_equity']['value']==80.
    assert values['common_equity']['value']==60. and values['minorities']['value']==20.
    assert values['equity']['raw_code']=='Total Equity Gross Minority Interest'


@pytest.mark.parametrize("quote_type", ["EQUITY", "ETF", "INDEX"])
def test_equity_etf_and_spot_index_preserve_all_valid_observations(monkeypatch, tmp_path, quote_type):
    calls = yahoo_stub(monkeypatch, quote_type=quote_type, regularMarketPrice=12.)
    result = DataFetcher(tmp_path, retries=1).fetch("^GSPC" if quote_type == "INDEX" else "TEST")
    assert result.status == "OK"
    assert result.data["price"] == 12. and result.data["closes"] == [10., 11.]
    assert len(result.data["price_history"]) == 2
    assert calls[0]["auto_adjust"] is True
    assert result.data["quote_type"] == quote_type


@pytest.mark.parametrize("bad", [0., -1., np.nan, np.inf, -np.inf])
def test_invalid_reported_quote_does_not_disappear_in_other_quote_or_history(monkeypatch, tmp_path, bad):
    yahoo_stub(monkeypatch, currentPrice=bad, regularMarketPrice=12.)
    result = DataFetcher(tmp_path, retries=3).fetch("TEST")
    assert result.status == "ERROR" and result.confidence == 0
    assert result.data["rejection"]["code"] == "INVALID_OBSERVED_PRICE"
    assert "currentPrice" in " ".join(result.warnings)
    assert "no positivo o no finito" in " ".join(result.warnings)
    assert not list(tmp_path.glob("*.json"))


@pytest.mark.parametrize("bad", [0., -37.63, np.nan, np.inf])
def test_invalid_equity_history_is_rejected_before_any_filter(monkeypatch, tmp_path, bad):
    calls = yahoo_stub(monkeypatch, closes=(10., bad, 11.), currentPrice=12.,beta=1.2)
    result = DataFetcher(tmp_path, retries=3).fetch("TEST")
    assert result.status == "PARTIAL" and result.confidence < .8
    assert "Close[1]" in " ".join(result.warnings)
    assert len(calls) == 1  # deterministic bad data is not retried three times
    assert result.data["closes"] == [] and result.data["price_history"] == []
    assert result.data["price"] == 12. and result.data["fundamentals"]["beta"]==1.2
    assert result.data['history_metadata']['status']=='REJECTED'
    cached=DataFetcher(tmp_path,retries=1).fetch('TEST')
    assert cached.status=='PARTIAL' and cached.data['fundamentals']['beta']==1.2
    assert cached.data['price_history']==[]


def test_absent_quote_can_use_valid_history_and_invalid_provider_payload_cannot(monkeypatch, tmp_path):
    yahoo_stub(monkeypatch, currentPrice=None, regularMarketPrice=None)
    assert DataFetcher(tmp_path / "history", retries=1).fetch("TEST").data["price"] == 11.
    for payload in (dict(price=12., closes=[10., 0.]),
                    dict(price=12., price_history=[dict(close=np.nan)])):
        r = DataFetcher(tmp_path / "provider", provider=lambda _: payload, retries=1).fetch("TEST")
        assert r.status == "ERROR" and r.data["rejection"]["code"] == "INVALID_OBSERVED_PRICE"


def test_future_type_or_suffix_rejects_before_history_even_with_positive_prices(monkeypatch, tmp_path):
    calls = yahoo_stub(monkeypatch, quote_type="FUTURE", currentPrice=80.)
    result = DataFetcher(tmp_path, retries=1).fetch("CLCONT")
    assert result.status == "ERROR" and result.data["quote_type"] == "FUTURE"
    assert result.data["rejection"]["code"] == "UNSUPPORTED_CONTINUOUS_FUTURE"
    assert "rollover" in " ".join(result.warnings) and not calls
    yahoo_stub(monkeypatch, quote_type="EQUITY", currentPrice=80.)
    with pytest.raises(MarketObservationError, match="rollover"):
        DataFetcher._yahoo_unlocked("CL=F")  # a mislabeled response cannot bypass the symbol contract
    assert DataFetcher(tmp_path, retries=1).fetch("CL=F").status == "ERROR"


def test_invalid_cache_is_not_returned_or_used_as_stale_fallback(tmp_path):
    path = tmp_path / (sha256((FETCH_SCHEMA+":TEST").encode()).hexdigest() + ".json")
    bad = FetchResult("TEST", dict(price=12., closes=[0.]), "OK", .8,
                      datetime.now(timezone.utc).isoformat())
    path.write_text(json.dumps(bad.__dict__), encoding="utf-8")
    def offline(_):
        raise ConnectionError("offline")
    result = DataFetcher(tmp_path, retries=1, provider=offline).fetch("TEST")
    assert result.status == "ERROR"
    assert "Cache rechazada" in " ".join(result.warnings)
    assert "closes[0]" in " ".join(result.warnings)


def hub_bundle():
    return dict(status="OK", listing=dict(symbol="TEST", currency="USD", name="Test",
        quote=dict(lastPrice=12., asOf=datetime.now(timezone.utc).isoformat())),
        statements=[], sources=[], history=dict(bars=[dict(time="2025-01-01", close=12.)]))


def test_company_hub_fallback_does_not_rescue_rejected_future(monkeypatch):
    rejected = FetchResult("CLCONT", data=dict(quote_type="FUTURE", rejection=dict(
        code="UNSUPPORTED_CONTINUOUS_FUTURE", reason="rollover")))
    monkeypatch.setattr(DataFetcher, "fetch", lambda *a, **k: rejected)
    monkeypatch.setattr(HubMarketClient, "bundle", lambda *a, **k: hub_bundle())
    with pytest.raises(MarketObservationError, match="rollover"):
        load_company_data("CLCONT")
    with pytest.raises(MarketObservationError, match="rollover"):
        load_company_data("CL=F")


def test_company_hub_can_replace_rejected_history_with_reason_preserved(monkeypatch, tmp_path):
    yahoo_stub(monkeypatch, closes=(10., np.nan, 11.), currentPrice=12.,beta=1.25)
    rejected = DataFetcher(tmp_path, retries=1).fetch("TEST")
    monkeypatch.setattr(DataFetcher, "fetch", lambda *a, **k: rejected)
    monkeypatch.setattr(HubMarketClient, "bundle", lambda *a, **k: hub_bundle())
    result = load_company_data("TEST")
    assert result.status == "PARTIAL" and result.data["closes"] == [12.]
    assert "INVALID_OBSERVED_PRICE" in " ".join(result.warnings)
    assert "Close[1]" in " ".join(result.warnings)
    assert result.data["history_metadata"]["source"] == "Financial Hub public bars"
    assert result.data['fundamentals']['beta']==1.25


def test_hub_history_does_not_silently_remove_invalid_rows(monkeypatch):
    yahoo=FetchResult('TEST',dict(price=12.,currency='USD',fundamentals={'beta':1.1}),status='OK',confidence=.8)
    bundle=hub_bundle()
    bundle['history']['bars'].append(dict(time='2025-01-02',close=0.))
    monkeypatch.setattr(DataFetcher,'fetch',lambda *a,**k:yahoo)
    monkeypatch.setattr(HubMarketClient,'bundle',lambda *a,**k:bundle)
    result=load_company_data('TEST')
    assert result.data['price_history']==[]
    assert result.data['fundamentals']['beta']==1.1 and result.data['price']==12.
    assert any('Financial Hub Close[1]' in note for note in result.warnings)
