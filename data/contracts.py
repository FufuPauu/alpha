"""Shared data contracts for the quantitative research platform.

These contracts define the canonical structure expected by the data, feature,
alpha, validation, and portfolio layers. They are intentionally lightweight,
strongly typed, and decoupled from any specific storage backend.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final


@dataclass(frozen=True, slots=True)
class MarketDataPoint:
    """A single market observation for a given asset and timestamp."""

    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None
    source: str | None = None


@dataclass(frozen=True, slots=True)
class FactorDefinition:
    """Metadata for a single factor implementation."""

    name: str
    version: str
    description: str = ""
    inputs: tuple[str, ...] = field(default_factory=tuple)
    tags: tuple[str, ...] = field(default_factory=tuple)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AlphaCandidate:
    """A candidate alpha signal produced by the research pipeline."""

    name: str
    version: str
    signal_name: str
    created_at: datetime
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DataArtifact:
    """A versioned data artifact stored in the platform repository."""

    name: str
    version: str
    path: Path
    created_at: datetime
    metadata: dict[str, Any] = field(default_factory=dict)


DEFAULT_DATASET_SCHEMA: Final[tuple[str, ...]] = (
    "symbol",
    "timestamp",
    "open",
    "high",
    "low",
    "close",
    "volume",
)
