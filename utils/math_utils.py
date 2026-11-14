"""Enhanced numerical utilities for research workflows."""

from __future__ import annotations

import numpy as np
import pandas as pd


def compute_information_coefficient(series: pd.Series, target: pd.Series) -> float:
    """Compute Pearson correlation as a simple information coefficient."""

    if series.empty or target.empty:
        return 0.0
    valid = pd.concat([series, target], axis=1).dropna()
    if len(valid) < 3:
        return 0.0
    corr = valid.iloc[:, 0].corr(valid.iloc[:, 1])
    if corr != corr:
        return 0.0
    return float(corr)


def compute_turnover(weights: pd.Series) -> float:
    """Compute average turnover from a weight series."""

    if weights.empty:
        return 0.0
    return float(weights.abs().diff().dropna().mean())


def compute_drawdown(returns: pd.Series) -> float:
    """Compute maximum drawdown from a returns series."""

    if returns.empty:return 0.
    values=returns.to_numpy(dtype=float)
    if not np.isfinite(values).all() or (values < -1).any():raise ValueError("Finite simple returns >= -100% required")
    cumulative = pd.Series(np.r_[1.,np.cumprod(1+values)])
    running_max = cumulative.cummax()
    drawdown = (cumulative / running_max) - 1.0
    return float(drawdown.min())


def normalize_signal(series: pd.Series) -> pd.Series:
    """Z-score normalize a signal series."""

    return (series - series.mean()) / (series.std() + 1e-9)
