"""Monitoring package.

This package contains the observability and monitoring infrastructure used
to track alpha decay, performance changes, alerts, and operational health.

TODO:
- Define the monitoring event contract.
- Add alerting providers and kill-switch logic.
- Connect monitoring to the reporting and API layers.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "monitoring"

__all__ = ["PACKAGE_NAME"]
