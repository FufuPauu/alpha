"""Machine learning package.

This package hosts modular training, validation, inference, and model
registry components required by the research platform.

TODO:
- Define the training and inference protocols.
- Add a model registry abstraction.
- Connect the package to the feature and validation layers.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "machine_learning"

__all__ = ["PACKAGE_NAME"]
