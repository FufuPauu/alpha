"""Portfolio optimization utilities.

Last-date cross-section only: rank unique names by signal, equal-weight the top N.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from utils.calc_trace import CalcTrace
from utils.math_utils import normalize_signal


@dataclass(slots=True)
class PortfolioWeights:
    """Result of a portfolio optimization run."""

    weights: dict[str, float]
    expected_return: float | None
    risk: float | None
    cash_weight: float = 0.
    historical_mean_return: float | None = None
    definitions: dict | None = None


class PortfolioOptimizer:
    """Create simple long-only weights from a ranked signal."""

    def optimize(
        self,
        dataframe: pd.DataFrame,
        *,
        top_n: int = 10,
        max_weight: float = 1.,
        tracer: CalcTrace | None = None,
    ) -> PortfolioWeights:
        if "signal" not in dataframe.columns:
            raise KeyError("signal")
        if not isinstance(top_n,int) or top_n<1 or not np.isfinite(max_weight) or not 0<max_weight<=1:raise ValueError("Positive top_n and weight cap in (0,1] required")
        empty = PortfolioWeights(weights={}, expected_return=None, risk=None,cash_weight=1.)
        if dataframe.empty:
            return empty

        observed=dataframe.copy()
        if not {"symbol","timestamp"}<=set(observed):raise KeyError("symbol and timestamp required")
        observed["timestamp"]=pd.to_datetime(observed["timestamp"],utc=True,errors="raise")
        if observed.duplicated(["symbol","timestamp"]).any():raise ValueError("Duplicate symbol/session observations")
        panel = observed.dropna(subset=["signal"]).copy()
        if not np.isfinite(pd.to_numeric(panel.signal,errors="coerce")).all():raise ValueError("Finite signals required")
        if "timestamp" in panel.columns:
            last_ts = panel["timestamp"].max()
            panel = panel.loc[panel["timestamp"] == last_ts]
        panel = panel.drop_duplicates(subset=["symbol"], keep="last")
        if panel.empty:
            return empty

        take = max(1, min(int(top_n), len(panel)))
        panel = panel.assign(signal_score=normalize_signal(panel["signal"].astype(float)))
        ranked = panel.sort_values("signal_score", ascending=False).head(take)
        weight = min(1.0 / len(ranked),max_weight)
        weights = {str(symbol): weight for symbol in ranked["symbol"].tolist()}
        # Future labels must never be presented as an expected return. Signal
        # dispersion is not portfolio return volatility either.
        risk=historical=None
        if "close" in observed:
            # Rows with unavailable signals after the construction cutoff must
            # not leak future prices into the reported historical risk.
            available=observed.loc[observed.timestamp<=last_ts]
            prices=available.pivot(index="timestamp",columns="symbol",values="close").sort_index().reindex(columns=list(weights)).dropna()
            returns=prices.pct_change(fill_method=None).dropna()
            daily=len(prices)<3 or prices.index.to_series().diff().dt.total_seconds().dropna().median()<=3*86400
            if len(returns)>=20 and daily and np.isfinite(returns).all().all() and (prices>0).all().all():
                from sklearn.covariance import LedoitWolf
                covariance=LedoitWolf().fit(returns.to_numpy(float)).covariance_*252
                w=np.asarray(list(weights.values()))
                risk=float(np.sqrt(max(0.,w@covariance@w)))
                historical=float(returns.to_numpy(float).mean(axis=0)@w*252)
        result = PortfolioWeights(weights=weights, expected_return=None, risk=risk,cash_weight=1-sum(weights.values()),historical_mean_return=historical,
            definitions=dict(expected_return="Not predicted: no future target label or signal score is a return estimate",
                risk="Trailing aligned return covariance with Ledoit-Wolf, annualized x252, at the construction cutoff; absent below 20 returns",
                historical_mean_return="Trailing arithmetic mean of aligned returns, annualized x252; descriptive, not an expected future return",
                construction="Equal-weight top observable signals at latest cutoff; residual is cash when the cap binds"))
        if tracer is not None:
            tracer.record(
                "portfolio",
                "Pesos long-only en el último corte cross-sectional",
                names=len(weights),
                expected_return=result.expected_return,
                risk=result.risk,
                asof=str(panel["timestamp"].iloc[0]) if "timestamp" in panel.columns else "",
            )
        return result
