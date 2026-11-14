"""Base abstractions for feature construction.

This module defines a simple interface for building features and storing their
metadata so that factors can be composed and versioned independently.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import pandas as pd

from data.contracts import FactorDefinition


@dataclass(slots=True)
class FeatureResult:
    """The output of a feature builder."""

    dataframe: pd.DataFrame
    definition: FactorDefinition


class BaseFactor(ABC):
    """Abstract base class for all factor implementations."""

    def __init__(self, name: str, version: str = "v1") -> None:
        self.name = name
        self.version = version

    @abstractmethod
    def build(self, dataframe: pd.DataFrame) -> pd.DataFrame:
        """Return a factor series for the input data frame."""


class MomentumFactor(BaseFactor):
    """Simple momentum factor based on prior close returns."""

    def __init__(self, lookback: int = 20, version: str = "v1") -> None:
        super().__init__("momentum", version)
        if not isinstance(lookback,int) or isinstance(lookback,bool) or lookback<1:raise ValueError("Positive integer lookback required")
        self.lookback = lookback

    def build(self, dataframe: pd.DataFrame) -> pd.DataFrame:
        """Compute a simple momentum feature."""

        result = dataframe.copy()
        result = result.sort_values(["symbol", "timestamp"]).reset_index(drop=True)
        if result.duplicated(["symbol","timestamp"]).any():raise ValueError("Duplicate symbol/session observations")
        result["momentum"] = result.groupby("symbol")["close"].pct_change(self.lookback,fill_method=None)
        return result
