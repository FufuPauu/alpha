"""Validation package.

This package contains the statistical and empirical tests used to evaluate
alpha quality, stability, and robustness.

TODO:
- Define validation metric interfaces.
- Add reusable statistical test implementations.
- Connect validation outcomes to reporting and monitoring.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "validation"

__all__ = ["PACKAGE_NAME"]
