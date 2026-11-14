"""Data validation utilities for the ingestion pipeline.

These helpers validate market data consistency, required columns, and basic
quality requirements before data enters the research database.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import numpy as np


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """Outcome of a validation step."""

    is_valid: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class DataValidator:
    """Validate market data frames before persistence."""

    required_columns = ("symbol", "timestamp", "open", "high", "low", "close")

    def validate(self, dataframe: pd.DataFrame) -> ValidationResult:
        """Validate a data frame and return a structured result."""

        errors: list[str] = []
        warnings: list[str] = []

        missing_columns = [column for column in self.required_columns if column not in dataframe.columns]
        if missing_columns:
            errors.append(f"Missing required columns: {', '.join(missing_columns)}")
            return ValidationResult(is_valid=False, errors=tuple(errors), warnings=tuple(warnings))

        if dataframe.empty:
            errors.append("DataFrame is empty")
            return ValidationResult(is_valid=False, errors=tuple(errors), warnings=tuple(warnings))

        frame=dataframe.copy()
        if frame.symbol.isna().any():errors.append("Missing instrument identity")
        frame["symbol"]=frame.symbol.astype(str).str.strip().str.upper()
        try:
            timestamps=[pd.Timestamp(v) for v in frame.timestamp]
            if any(pd.isna(t) for t in timestamps):raise ValueError("Missing date")
            naive=[t for t in timestamps if t.tzinfo is None]
            if any(t!=t.normalize() for t in naive):raise ValueError("Intraday timestamps require an explicit timezone")
            if naive:warnings.append("Naive daily dates treated as UTC session labels, not publication or exchange-close instants")
            frame["timestamp"]=pd.to_datetime(frame.timestamp,utc=True)
            if frame.duplicated(["symbol","timestamp"]).any():errors.append("Duplicate symbol/session rows; reconcile feed before research")
        except Exception as exc:
            errors.append(f"Invalid timestamp values: {exc}")
        if frame.symbol.isna().any() or frame.symbol.astype(str).str.strip().eq("").any():errors.append("Missing instrument identity")
        for name in ("open","high","low","close"):
            frame[name]=pd.to_numeric(frame[name],errors="coerce").astype("float64")
            if not np.isfinite(frame[name]).all() or (frame[name]<=0).any():errors.append(name+": finite positive equity/ETF prices required")
        if (frame.high<frame[["open","close","low"]].max(axis=1)).any() or (frame.low>frame[["open","close","high"]].min(axis=1)).any():
            errors.append("Inconsistent OHLC range")
        if "volume" in frame:
            volume=pd.to_numeric(frame.volume,errors="coerce")
            if (volume.dropna()<0).any() or np.isinf(volume.fillna(0)).any():errors.append("Volume must be nonnegative and finite when observed")
            if volume.isna().any():warnings.append("Missing volume stays unknown; capacity and volume features unavailable")
        else:warnings.append("Volume absent: capacity and volume features unavailable")

        return ValidationResult(is_valid=not errors, errors=tuple(errors), warnings=tuple(warnings))

    def clean(self, dataframe: pd.DataFrame) -> pd.DataFrame:
        """Clean the input frame by sorting and normalizing common issues."""

        validation=self.validate(dataframe)
        if not validation.is_valid:raise ValueError("Data validation failed: "+"; ".join(validation.errors))
        cleaned = dataframe.copy()
        cleaned["symbol"]=cleaned.symbol.astype(str).str.strip().str.upper()
        cleaned["timestamp"] = pd.to_datetime(cleaned["timestamp"], utc=True)
        cleaned = cleaned.sort_values(["symbol", "timestamp"]).reset_index(drop=True)
        cleaned["open"] = pd.to_numeric(cleaned["open"], errors="coerce").astype("float64")
        cleaned["high"] = pd.to_numeric(cleaned["high"], errors="coerce").astype("float64")
        cleaned["low"] = pd.to_numeric(cleaned["low"], errors="coerce").astype("float64")
        cleaned["close"] = pd.to_numeric(cleaned["close"], errors="coerce").astype("float64")
        cleaned["volume"] = pd.to_numeric(cleaned.get("volume", pd.Series(np.nan, index=cleaned.index)), errors="coerce").astype("float64")
        cleaned.attrs["validation_warnings"]=list(validation.warnings)
        return cleaned
