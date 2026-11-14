"""Neutralization package.

This package contains the logic required to remove unwanted exposures and
ensure that alpha candidates are comparable and robust.

TODO:
- Implement neutralization strategies.
- Define exposure and factor-neutrality contracts.
- Connect the package to the validation layer.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "neutralization"

__all__ = ["PACKAGE_NAME"]
