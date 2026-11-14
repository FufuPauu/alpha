"""Data engineering package.

This package contains the adapters and orchestration logic required to
retrieve, validate, normalize, and store market data for research and live
operations.

TODO:
- Define the common ingestion protocol for all data providers.
- Add a canonical schema for market and corporate action data.
- Connect this package to the point-in-time storage layer.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "data_engine"

__all__ = ["PACKAGE_NAME"]
