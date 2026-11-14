"""Reporting package.

This package contains the reporting and notebook-oriented components used to
summarize research findings, performance outcomes, and validation results.

TODO:
- Define report generation interfaces.
- Add reusable template builders.
- Connect reports to the monitoring and dashboard layers.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "reports"

__all__ = ["PACKAGE_NAME"]
