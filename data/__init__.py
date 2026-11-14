"""Data domain package.

This package defines the cross-cutting data contracts and typed structures
used throughout the platform. It is intentionally decoupled from storage
mechanics so that ingestion, validation, and analytics can evolve separately.

TODO:
- Expand the typed data contracts for market, alpha, and feature artifacts.
- Add repository interfaces for storage backends.
- Connect the data contracts to the database and data engine layers.
"""

from __future__ import annotations

from .contracts import AlphaCandidate, DataArtifact, FactorDefinition, MarketDataPoint

__all__ = ["AlphaCandidate", "DataArtifact", "FactorDefinition", "MarketDataPoint"]
