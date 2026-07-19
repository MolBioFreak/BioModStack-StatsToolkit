"""Minimal versioned BioModStack Stats Toolkit API."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI

from bms_stats_toolkit.config import get_settings
from bms_stats_toolkit.registry import CAPABILITY_REGISTRY, REGISTRY_VERSION
from bms_stats_toolkit.routers.health import ReadinessCheck, build_health_router


def create_app(
    *,
    capability_registry: Sequence[Mapping[str, str]] = CAPABILITY_REGISTRY,
    readiness_checks: Mapping[str, ReadinessCheck] | None = None,
) -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.service_name,
        description="Minimal versioned status and capability discovery service.",
        version=settings.version,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
        redirect_slashes=False,
    )
    application.include_router(
        build_health_router(settings, readiness_checks or {}),
    )

    @application.get("/api/v1/capabilities")
    def capabilities() -> dict[str, Any]:
        return {
            "api_version": "v1",
            "registry_version": REGISTRY_VERSION,
            "capabilities": [dict(item) for item in capability_registry],
        }

    @application.get("/api/v1/tools")
    def tools() -> dict[str, Any]:
        return {
            "api_version": "v1",
            "registry_version": REGISTRY_VERSION,
            "tools": [
                dict(item) for item in capability_registry if item.get("kind") == "tool"
            ],
        }

    return application


app = create_app()
