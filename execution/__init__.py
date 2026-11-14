"""Execution package.

This package contains the order management, execution routing, and
monitoring components used by the production stack.

TODO:
- Define the execution service protocol.
- Add adapter implementations for broker and paper trading routes.
- Connect execution events to the monitoring system.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "execution"

__all__ = ["PACKAGE_NAME"]
