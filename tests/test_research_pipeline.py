"""Tests for point-in-time signals, backtest, and last-date portfolio."""

from __future__ import annotations

import pandas as pd

from alpha_generator.signals import add_forward_return, attach_momentum_signal, drop_warmup_rows
from backtesting.engine import BacktestEngine
from feature_factory.feature_builder import MomentumFactor
from portfolio_optimizer.optimizer import PortfolioOptimizer


def _panel() -> pd.DataFrame:
    rows = []
    for symbol, base in (("AAA", 100.0), ("BBB", 80.0), ("CCC", 120.0)):
        price = base
        for i in range(30):
            price = price * (1.01 if symbol == "AAA" else 0.999)
            rows.append(
                {
                    "symbol": symbol,
                    "timestamp": pd.Timestamp("2024-01-01") + pd.Timedelta(days=i),
                    "open": price,
                    "high": price,
                    "low": price,
                    "close": price,
                    "volume": 1_000.0,
                }
            )
    return pd.DataFrame(rows)


def test_signal_is_point_in_time_not_future_momentum():
    market = _panel()
    factors = MomentumFactor(lookback=5).build(market)
    panel = drop_warmup_rows(add_forward_return(attach_momentum_signal(factors), horizon=1))
    merged = panel.merge(
        factors[["symbol", "timestamp", "momentum"]],
        on=["symbol", "timestamp"],
        suffixes=("", "_raw"),
    )
    assert (merged["signal"] - merged["momentum"]).abs().max() < 1e-12

    next_close = market.sort_values(["symbol", "timestamp"]).copy()
    next_close["fwd"] = next_close.groupby("symbol")["close"].shift(-1) / next_close["close"] - 1.0
    check = panel.merge(next_close[["symbol", "timestamp", "fwd"]], on=["symbol", "timestamp"])
    assert (check["target"] - check["fwd"]).abs().max() < 1e-12



def test_backtest_does_not_inflate_sharpe_with_ic():
    engine = BacktestEngine()
    frame = pd.DataFrame(
        {
            "symbol": ["A", "B"] * 10,
            "timestamp": [pd.Timestamp("2024-01-01") + pd.Timedelta(days=i // 2) for i in range(20)],
            "signal": [1.0, -1.0] * 10,
            "target": [0.01, -0.01] * 10,
        }
    )
    result = engine.run(frame, cost_bps=0.0)
    assert result.n_days >= 2
    rets = pd.Series(result.daily_returns, dtype=float)
    honest = float(rets.mean() / (rets.std(ddof=0) + 1e-12) * (252 ** 0.5))
    assert abs(result.sharpe - honest) < 1e-6


def test_optimizer_unique_symbols_last_date():
    frame = pd.DataFrame(
        {
            "symbol": ["A", "A", "B", "B"],
            "timestamp": pd.to_datetime(["2024-01-01", "2024-01-02", "2024-01-01", "2024-01-02"]),
            "signal": [0.1, 0.9, 0.2, 0.3],
            "target": [0.0, 0.01, 0.0, 0.02],
        }
    )
    result = PortfolioOptimizer().optimize(frame, top_n=2)
    assert set(result.weights) == {"A", "B"}
    assert abs(sum(result.weights.values()) - 1.0) < 1e-9
