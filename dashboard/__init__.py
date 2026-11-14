"""Dashboard package.

This package hosts the dashboards used to visualize research, portfolio,
risk, and monitoring outcomes.

TODO:
- Define the dashboard component contracts.
- Add a common state and routing layer.
- Connect dashboards to the observation and reporting services.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "dashboard"

__all__ = ["PACKAGE_NAME"]
