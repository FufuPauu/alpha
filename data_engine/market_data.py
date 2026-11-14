"""Market data ingestion facade.

This module exposes a small, reusable interface for loading market data from
one or more providers and normalizing it into a consistent dataframe format.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from data_engine.validator import DataValidator
from data_engine.yahoo import YahooDataConnector


@dataclass(slots=True)
class MarketDataRequest:
    """Parameters for an ingestion request."""

    symbols: tuple[str, ...]
    start_date: str | None = None
    end_date: str | None = None
    interval: str = "1D"
    provider: str = "yahoo"
    allow_synthetic_fallback: bool = False


class MarketDataClient:
    """Market data client that routes requests to concrete providers."""

    def __init__(
        self,
        validator: DataValidator | None = None,
        yahoo: YahooDataConnector | None = None,
    ) -> None:
        self.validator = validator or DataValidator()
        self.yahoo = yahoo or YahooDataConnector()

    def fetch(self, request: MarketDataRequest) -> pd.DataFrame:
        """Fetch market data for the requested symbols."""
        if request.interval.lower()!="1d":raise ValueError("Only daily session bars are implemented; interval cannot be ignored")
        if not request.symbols or len(set(request.symbols))!=len(request.symbols):raise ValueError("Distinct requested symbols required")
        if any(s.upper().endswith("=F") or "PERP" in s.upper() for s in request.symbols):raise ValueError("This research pipeline supports equity/ETF bars, not futures rolls or perpetual funding")
        frame = self._fetch_from_provider(request)
        validation = self.validator.validate(frame)
        if not validation.is_valid:
            raise ValueError("Data validation failed: " + ", ".join(validation.errors))
        cleaned=self.validator.clean(frame)
        cleaned.attrs.update(frame.attrs)
        cleaned.attrs.update(research_scope="Daily equity/ETF bar research; not event-time execution",universe="User-requested static names; not historical membership or survivorship-free coverage")
        return cleaned

    def _fetch_from_provider(self, request: MarketDataRequest) -> pd.DataFrame:
        """Observed data or explicitly authorized illustrative fallback."""

        provider = (request.provider or "yahoo").lower()
        if provider in {"yahoo", "yfinance"}:
            try:
                frame = self.yahoo.fetch(
                    list(request.symbols),
                    start=request.start_date,
                    end=request.end_date,
                )
            except Exception:
                frame = pd.DataFrame()
            if self._looks_like_real_history(frame):
                missing=set(request.symbols)-set(frame.symbol.unique())
                if missing:raise ValueError("Provider omitted requested symbols: "+", ".join(sorted(missing)))
                frame.attrs["data_source"] = "yahoo"
                frame["data_source"] = "yahoo"
                return frame
            if not request.allow_synthetic_fallback:
                raise ValueError("Yahoo data unavailable; choose provider='synthetic' explicitly for illustrative research")
        elif provider != "synthetic":
            raise ValueError("Unknown data provider")
        frame = self.build_synthetic_frame(list(request.symbols), start_date=request.start_date)
        frame.attrs["data_source"] = "synthetic"
        frame["data_source"] = "synthetic"
        return frame

    @staticmethod
    def _looks_like_real_history(frame: pd.DataFrame) -> bool:
        if frame is None or frame.empty:
            return False
        if "symbol" not in frame.columns:
            return False
        return bool(frame.groupby("symbol").size().min() >= 5)

    @staticmethod
    def build_synthetic_frame(
        symbols: list[str],
        *,
        start_date: str | None = None,
        days: int = 120,
    ) -> pd.DataFrame:
        """Build a deterministic multi-day OHLCV frame for offline research."""

        records: list[dict[str, Any]] = []
        start = pd.Timestamp(start_date or "2024-01-01")
        for symbol in symbols:
            base_price = 100.0 + len(symbol) * 1.5
            for index in range(days):
                date_value = start + pd.Timedelta(days=index)
                drift = 0.0005 * (index % 20)
                noise = 0.0008 if index % 7 == 0 else 0.0002
                price = base_price * (1 + drift + noise)
                records.append(
                    {
                        "symbol": symbol,
                        "timestamp": date_value,
                        "open": price,
                        "high": price * 1.01,
                        "low": price * 0.99,
                        "close": price * (1 + 0.0004),
                        "volume": 1_000_000 + index * 100,
                    }
                )
        return pd.DataFrame(records)

    def save(self, dataframe: pd.DataFrame, path: str | Path) -> None:
        """Persist a dataframe to disk as parquet when possible."""

        output_path = Path(path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        dataframe.to_parquet(output_path, index=False)
