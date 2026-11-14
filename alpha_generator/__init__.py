"""Alpha generation package.

This package hosts the research components required to create, evolve,
rank, and evaluate alpha candidates. The design intentionally keeps each
component independent so that new alpha families can be added without
rewriting the surrounding architecture.

TODO:
- Define public exports for the alpha generation pipeline.
- Add a registry for alpha templates and generators.
- Connect this package to the validation and monitoring layers.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "alpha_generator"

__all__ = ["PACKAGE_NAME"]
