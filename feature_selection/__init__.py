"""Feature selection package.

This package contains selection strategies for reducing feature dimensionality
while preserving signal quality and model stability.

TODO:
- Define feature selection strategies.
- Add metrics to evaluate selection quality.
- Integrate with the machine learning pipeline.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "feature_selection"

__all__ = ["PACKAGE_NAME"]
