"""Risk engine package.

This package contains the risk models and exposure analysis required to
monitor and govern the platform's research and portfolio outputs.

TODO:
- Define the risk model interfaces.
- Add stress-testing and scenario evaluation services.
- Connect risk outputs to the portfolio optimizer and monitoring modules.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "risk_engine"

__all__ = ["PACKAGE_NAME"]
