"""Causal close-based signals and separate forward evaluation labels.

At timestamp t the signal may only use information known at t. The target is
the forward return from t to t+horizon, which is unknown at t and used only
for evaluation.
"""

from __future__ import annotations

import pandas as pd

from utils.calc_trace import CalcTrace


def add_forward_return(dataframe: pd.DataFrame, *, horizon: int = 1) -> pd.DataFrame:
    """Attach next-period simple return as `target` (look-ahead only in the label)."""

    if not isinstance(horizon,int) or isinstance(horizon,bool) or horizon < 1:
        raise ValueError("horizon must be >= 1")
    frame = dataframe.sort_values(["symbol", "timestamp"]).copy()
    frame["target"] = frame.groupby("symbol")["close"].transform(
        lambda series: series.shift(-horizon) / series - 1.0
    )
    frame["strategy_return"] = frame.groupby("symbol")["close"].transform(lambda series:series.shift(-1)/series-1.)
    frame["return_end"] = frame.groupby("symbol")["timestamp"].shift(-1)
    frame["label_end"] = frame.groupby("symbol")["timestamp"].shift(-horizon)
    frame["target_horizon"] = horizon
    return frame


def attach_momentum_signal(dataframe: pd.DataFrame) -> pd.DataFrame:
    """Use contemporaneous momentum as the tradable signal (known at close t)."""

    if "momentum" not in dataframe.columns:
        raise KeyError("momentum")
    frame = dataframe.copy()
    frame["signal"] = frame["momentum"].astype(float)
    return frame


def drop_warmup_rows(dataframe: pd.DataFrame) -> pd.DataFrame:
    """Drop rows where the signal or forward return is not defined."""

    required = [column for column in ("signal", "target") if column in dataframe.columns]
    return dataframe.dropna(subset=required).reset_index(drop=True)


def build_research_panel(
    market_frame: pd.DataFrame,
    factor_frame: pd.DataFrame,
    *,
    horizon: int = 1,
    tracer: CalcTrace | None = None,
) -> pd.DataFrame:
    """Attach a causal signal and forward label; this is not a PIT data certification."""

    del market_frame  # factor_frame already contains OHLCV plus momentum
    panel = attach_momentum_signal(factor_frame)
    panel = add_forward_return(panel, horizon=horizon)
    before = len(panel)
    # Keep the latest observable signal for construction. A missing forward
    # label is expected at the tail and must not select yesterday's portfolio.
    panel = panel.dropna(subset=["signal"]).reset_index(drop=True)
    if tracer is not None:
        tracer.record(
            "signals",
            "Panel causal: signal=momentum(t), target futuro solo para evaluación; fuente PIT no certificada",
            rows_before=before,
            rows_after=len(panel),
            horizon=horizon,
            signal_mean=float(panel["signal"].mean()) if len(panel) else 0.0,
            target_mean=float(panel["target"].mean()) if len(panel) else 0.0,
        )
    return panel
