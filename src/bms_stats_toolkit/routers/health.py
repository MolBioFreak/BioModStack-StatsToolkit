"""Truthful process and dependency health endpoints."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TypeAlias

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from bms_stats_toolkit.config import Settings


ReadinessResult: TypeAlias = tuple[bool, str]
ReadinessCheck: TypeAlias = Callable[[], ReadinessResult]


def build_health_router(
    settings: Settings,
    readiness_checks: Mapping[str, ReadinessCheck],
) -> APIRouter:
    router = APIRouter()

    @router.get("/health/live")
    def live() -> dict[str, str]:
        return {
            "status": "alive",
            "service": settings.service_name,
            "version": settings.version,
        }

    @router.get("/health/ready")
    def ready() -> JSONResponse:
        dependencies: list[dict[str, object]] = []
        for dependency_id, check in readiness_checks.items():
            try:
                dependency_ready, detail = check()
            except Exception as exc:  # pragma: no cover - defensive runtime truth
                dependency_ready = False
                detail = f"check failed: {type(exc).__name__}"
            dependencies.append(
                {
                    "id": dependency_id,
                    "ready": dependency_ready,
                    "detail": detail,
                }
            )

        is_ready = all(item["ready"] is True for item in dependencies)
        body = {
            "status": "ready" if is_ready else "not_ready",
            "service": settings.service_name,
            "version": settings.version,
            "dependencies": dependencies,
        }
        return JSONResponse(content=body, status_code=200 if is_ready else 503)

    return router
