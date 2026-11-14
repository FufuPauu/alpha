"""Regime detection package.

This package contains the logic used to detect market regimes and adapt
research and portfolio workflows to changing market conditions.

TODO:
- Define regime classification strategies.
- Add persistence for regime labels.
- Connect regime signals to portfolio and monitoring workflows.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "regime_detection"

__all__ = ["PACKAGE_NAME"]
