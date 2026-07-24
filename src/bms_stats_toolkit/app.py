"""Minimal versioned BioModStack Stats Toolkit API."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from bms_stats_toolkit.config import get_settings
from bms_stats_toolkit.execution import TOOL_HANDLERS, execute_tool, tool_contract
from bms_stats_toolkit.registry import CAPABILITY_REGISTRY, REGISTRY_VERSION
from bms_stats_toolkit.routers.health import ReadinessCheck, build_health_router

MAX_EXECUTION_BODY_BYTES = 1024 * 1024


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
        catalog: list[dict[str, Any]] = []
        for item in capability_registry:
            if item.get("kind") != "tool":
                continue
            payload: dict[str, Any] = dict(item)
            tool_id = item.get("id")
            if tool_id in TOOL_HANDLERS and tool_contract(str(tool_id)) is not None:
                payload["contract_url"] = f"/api/v1/tools/{tool_id}"
                payload["execute_url"] = f"/api/v1/tools/{tool_id}/execute"
            catalog.append(payload)
        return {
            "api_version": "v1",
            "registry_version": REGISTRY_VERSION,
            "tools": catalog,
        }

    def registered_tool(tool_id: str) -> Mapping[str, str]:
        for item in capability_registry:
            if item.get("kind") == "tool" and item.get("id") == tool_id:
                return item
        raise HTTPException(status_code=404, detail=f"unknown tool: {tool_id}")

    @application.get("/api/v1/tools/{tool_id}")
    def tool_detail(tool_id: str) -> dict[str, Any]:
        tool = registered_tool(tool_id)
        contract = tool_contract(tool_id)
        if contract is None or tool_id not in TOOL_HANDLERS:
            raise HTTPException(
                status_code=404, detail=f"tool is not executable: {tool_id}"
            )
        return {
            "api_version": "v1",
            "tool": dict(tool),
            "execute_url": f"/api/v1/tools/{tool_id}/execute",
            **dict(contract),
        }

    @application.post("/api/v1/tools/{tool_id}/execute")
    async def execute(tool_id: str, request: Request) -> dict[str, Any]:
        tool = registered_tool(tool_id)
        if tool_contract(tool_id) is None or tool_id not in TOOL_HANDLERS:
            raise HTTPException(
                status_code=404, detail=f"tool is not executable: {tool_id}"
            )
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_EXECUTION_BODY_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"request body must not exceed {MAX_EXECUTION_BODY_BYTES} bytes",
                )
            body.extend(chunk)
        try:
            inputs = json.loads(body)
        except RecursionError as exc:
            raise HTTPException(
                status_code=422, detail="request JSON nesting is too deep"
            ) from exc
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            raise HTTPException(
                status_code=422, detail="request body must be valid JSON"
            ) from exc
        if not isinstance(inputs, dict):
            raise HTTPException(
                status_code=422, detail="request body must be a JSON object"
            )
        try:
            result = execute_tool(tool_id, inputs)
        except RecursionError as exc:
            raise HTTPException(
                status_code=422, detail="request JSON nesting is too deep"
            ) from exc
        except (OverflowError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "api_version": "v1",
            "tool_id": tool_id,
            "tool_version": tool["version"],
            "result": result,
        }

    return application


app = create_app()
