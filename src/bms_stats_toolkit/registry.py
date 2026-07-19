"""Explicit platform capability registry."""

from __future__ import annotations

from typing import Final


REGISTRY_VERSION: Final = "1.0.0"
CAPABILITY_REGISTRY: Final = (
    {
        "id": "platform.status",
        "version": "1.0.0",
        "summary": "Read-only platform status",
    },
    {
        "id": "platform.discovery",
        "version": "1.0.0",
        "summary": "Versioned capability discovery",
    },
)
