"""Backtesting package.

This package contains the institutional backtesting stack used to evaluate
signals without look-ahead bias, survivorship bias, and with realistic
execution assumptions.

TODO:
- Define the backtest engine contracts.
- Add execution cost and slippage adapters.
- Connect the engine to the portfolio and risk modules.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "backtesting"

__all__ = ["PACKAGE_NAME"]
