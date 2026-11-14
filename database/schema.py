"""Database schema definitions for research data tables."""

from __future__ import annotations

from typing import Final

MARKET_DATA_SCHEMA: Final[dict[str, str]] = {
    "symbol": "VARCHAR",
    "timestamp": "TIMESTAMP",
    "open": "DOUBLE",
    "high": "DOUBLE",
    "low": "DOUBLE",
    "close": "DOUBLE",
    "volume": "DOUBLE",
}

FACTOR_SCHEMA: Final[dict[str, str]] = {
    "factor_name": "VARCHAR",
    "factor_version": "VARCHAR",
    "symbol": "VARCHAR",
    "timestamp": "TIMESTAMP",
    "value": "DOUBLE",
}

ALPHA_SCHEMA: Final[dict[str, str]] = {
    "alpha_name": "VARCHAR",
    "alpha_version": "VARCHAR",
    "symbol": "VARCHAR",
    "timestamp": "TIMESTAMP",
    "value": "DOUBLE",
}
