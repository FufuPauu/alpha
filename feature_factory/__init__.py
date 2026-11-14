"""Feature factory package.

This package contains reusable factor implementations that can be composed
into alpha signals and evaluated independently.

TODO:
- Define the common factor interface.
- Add a registry of feature implementations.
- Connect factor outputs to the alpha generation layer.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "feature_factory"

__all__ = ["PACKAGE_NAME"]
