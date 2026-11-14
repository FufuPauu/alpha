"""API package.

This package contains the application-facing interfaces for the platform,
including route definitions, service adapters, and websocket integrations.

TODO:
- Define the public service interfaces for the API layer.
- Add dependency-injected service factories.
- Connect the API layer to the monitoring and execution services.
"""

from __future__ import annotations

from typing import Final

PACKAGE_NAME: Final[str] = "api"

__all__ = ["PACKAGE_NAME"]
