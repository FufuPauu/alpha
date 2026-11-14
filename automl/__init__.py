"""Automated machine learning package.

This package contains the orchestration needed to search for, train, and
validate machine learning models in a reproducible way.

TODO:
- Define the model search and registry contracts.
- Add a common interface for hyperparameter search engines.
- Wire model lifecycle events into the monitoring layer.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "automl"

__all__ = ["PACKAGE_NAME"]
