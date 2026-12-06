"""Truthful process and dependency health endpoints."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import threading
from typing import TypeAlias

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from bms_stats_toolkit.config import Settings


ReadinessResult: TypeAlias = tuple[bool, str]
ReadinessCheck: TypeAlias = Callable[[], ReadinessResult]


@dataclass
class _ReadinessFlight:
    done: threading.Event = field(default_factory=threading.Event)
    result: tuple[dict[str, object], int] | None = None
    error: BaseException | None = None


def build_health_router(
    settings: Settings,
    readiness_checks: Mapping[str, ReadinessCheck],
) -> APIRouter:
    router = APIRouter()
    flight_lock = threading.Lock()
    active_flight: _ReadinessFlight | None = None

    def _run_readiness_checks() -> tuple[dict[str, object], int]:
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
        body: dict[str, object] = {
            "status": "ready" if is_ready else "not_ready",
            "service": settings.service_name,
            "version": settings.version,
            "dependencies": dependencies,
        }
        return body, (200 if is_ready else 503)

    @router.get("/health/live")
    async def live() -> dict[str, str]:
        return {
            "status": "alive",
            "service": settings.service_name,
            "version": settings.version,
        }

    @router.get("/health/ready")
    def ready() -> JSONResponse:
        nonlocal active_flight
        with flight_lock:
            flight = active_flight
            is_leader = flight is None
            if is_leader:
                flight = _ReadinessFlight()
                active_flight = flight

        if is_leader:
            try:
                flight.result = _run_readiness_checks()
            except BaseException as exc:  # pragma: no cover - defensive cleanup
                flight.error = exc
                raise
            finally:
                with flight_lock:
                    if active_flight is flight:
                        active_flight = None
                flight.done.set()
        else:
            flight.done.wait()
            if flight.error is not None:
                raise flight.error

        assert flight.result is not None
        body, status_code = flight.result
        return JSONResponse(content=body, status_code=status_code)

    return router
