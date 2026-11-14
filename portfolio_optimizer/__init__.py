"""Portfolio optimization package.

This package hosts portfolio construction and optimization engines used to
turn validated signals into investable portfolios.

TODO:
- Implement optimizer adapters.
- Define portfolio construction contracts.
- Connect risk constraints and transaction costs to the optimizer.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "portfolio_optimizer"

__all__ = ["PACKAGE_NAME"]
