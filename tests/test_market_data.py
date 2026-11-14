"""Tests for the market data facade and Yahoo connector fallbacks."""

from __future__ import annotations

import pandas as pd
import pytest

from data_engine.market_data import MarketDataClient, MarketDataRequest
from data_engine.yahoo import YahooDataConnector


class _EmptyYahoo:
    def fetch(self, symbols, *, start=None, end=None):
        return pd.DataFrame(
            columns=["symbol", "timestamp", "open", "high", "low", "close", "volume"]
        )


class _FakeYahoo:
    def fetch(self, symbols, *, start=None, end=None):
        rows = []
        for symbol in symbols:
            for i in range(40):
                price = 100 + i
                rows.append(
                    {
                        "symbol": symbol,
                        "timestamp": pd.Timestamp("2024-01-01") + pd.Timedelta(days=i),
                        "open": float(price),
                        "high": float(price) + 1,
                        "low": float(price) - 1,
                        "close": float(price) + 0.5,
                        "volume": 1_000_000,
                    }
                )
        return pd.DataFrame(rows)


def test_market_data_falls_back_to_synthetic_when_yahoo_empty():
    client = MarketDataClient(yahoo=_EmptyYahoo())
    frame = client.fetch(
        MarketDataRequest(symbols=("AAPL", "MSFT"), start_date="2024-01-01", provider="yahoo", allow_synthetic_fallback=True)
    )
    assert not frame.empty
    assert set(frame["symbol"]) == {"AAPL", "MSFT"}
    assert len(frame) == 240  # 120 days x 2 symbols


def test_market_data_uses_yahoo_when_available():
    client = MarketDataClient(yahoo=_FakeYahoo())
    frame = client.fetch(
        MarketDataRequest(symbols=("AAPL",), start_date="2024-01-01", provider="yahoo")
    )
    assert len(frame) == 40
    for column in ("symbol", "timestamp", "open", "high", "low", "close"):
        assert column in frame.columns


def test_market_data_failure_requires_explicit_synthetic_opt_in():
    with pytest.raises(ValueError, match="unavailable"):
        MarketDataClient(yahoo=_EmptyYahoo()).fetch(MarketDataRequest(symbols=("AAPL",)))


def test_yahoo_connector_returns_empty_frame_without_yfinance(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def _deny_yfinance(name, *args, **kwargs):
        if name == "yfinance":
            raise ImportError("blocked for test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _deny_yfinance)
    frame = YahooDataConnector().fetch(["AAPL"], start="2024-01-01")
    assert frame.empty
    assert list(frame.columns) == [
        "symbol",
        "timestamp",
        "open",
        "high",
        "low",
        "close",
        "volume",
    ]
