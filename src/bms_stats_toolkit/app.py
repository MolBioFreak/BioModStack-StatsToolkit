"""Versioned durable BioModStack Stats Toolkit API."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.types import Message

from bms_stats_toolkit.config import Settings, get_settings
from bms_stats_toolkit.execution import TOOL_CONTRACTS, TOOL_HANDLERS, tool_contract
from bms_stats_toolkit.registry import (
    CAPABILITY_REGISTRY,
    EXPECTED_TOOL_IDS,
    REGISTRY_VERSION,
)
from bms_stats_toolkit.routers.health import ReadinessCheck, build_health_router
from bms_stats_toolkit.persistence.metadata import RunRevisionConflict, SCHEMA_VERSION, _UNSET
from bms_stats_toolkit.services.container import ServiceContainer
from bms_stats_toolkit.services.runs import IdempotencyConflict

MAX_EXECUTION_BODY_BYTES = 16 * 1024 * 1024
MAX_MULTIPART_FIELDS = 2
MAX_MULTIPART_FILES = 1
MAX_MULTIPART_FIELD_BYTES = 4096
MAX_UPLOAD_FILENAME_CHARS = 255


def _content_length(request: Request) -> int | None:
    raw = request.headers.get("content-length")
    if raw is None:
        return None
    try:
        value = int(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="invalid Content-Length") from exc
    if value < 0:
        raise HTTPException(status_code=422, detail="invalid Content-Length")
    return value


def _bounded_request(request: Request, maximum_bytes: int) -> Request:
    declared = _content_length(request)
    if declared is not None and declared > maximum_bytes:
        raise HTTPException(
            status_code=413, detail="request body exceeds configured maximum"
        )
    consumed = 0
    receive = request.receive

    async def bounded_receive() -> Message:
        nonlocal consumed
        message = await receive()
        if message.get("type") == "http.request":
            consumed += len(message.get("body", b""))
            if consumed > maximum_bytes:
                raise HTTPException(
                    status_code=413, detail="request body exceeds configured maximum"
                )
        return message

    return Request(request.scope, receive=bounded_receive)


async def _bounded_upload_form(request: Request, maximum_bytes: int) -> Any:
    form = await _bounded_request(request, maximum_bytes).form(
        max_files=MAX_MULTIPART_FILES,
        max_fields=MAX_MULTIPART_FIELDS,
        max_part_size=min(maximum_bytes, MAX_MULTIPART_FIELD_BYTES),
    )
    if set(form) - {"workspace_id", "name", "file"}:
        await form.close()
        raise HTTPException(status_code=422, detail="unexpected multipart field")
    return form


def create_app(
    *,
    capability_registry: Sequence[Mapping[str, str]] = CAPABILITY_REGISTRY,
    readiness_checks: Mapping[str, ReadinessCheck] | None = None,
    settings: Settings | None = None,
    services: ServiceContainer | None = None,
) -> FastAPI:
    configured = settings or get_settings()
    registered_tool_ids = frozenset(
        str(item["id"]) for item in capability_registry if item.get("kind") == "tool"
    )
    registry_ready = (
        registered_tool_ids
        == EXPECTED_TOOL_IDS
        == frozenset(TOOL_HANDLERS)
        == frozenset(TOOL_CONTRACTS)
    )
    registry_detail = (
        f"{len(registered_tool_ids)} allowlisted tools loaded"
        if registry_ready
        else (
            f"registry mismatch: {len(registered_tool_ids)} registered, "
            f"{len(TOOL_HANDLERS)} handlers, {len(TOOL_CONTRACTS)} contracts"
        )
    )
    service_error: str | None = None
    if services is None:
        try:
            services = ServiceContainer.build(configured)
        except Exception as exc:
            if settings is not None:
                raise
            service_error = f"durable stores unavailable: {type(exc).__name__}"

    checks: dict[str, ReadinessCheck] = dict(readiness_checks or {})
    if services is not None and readiness_checks is None:
        checks = {
            "sqlite": lambda: (
                bool(services.metadata.readiness_status()["ok"]),
                "metadata schema and read-only integrity verified",
            ),
            "duckdb": lambda: (
                bool(services.analytics.readiness_status()["ok"]),
                "analytical schema and query verified",
            ),
            "artifacts": lambda: (
                bool(services.artifacts.readiness_status()["ok"]),
                "immutable artifact write/read/remove probe verified",
            ),
            "reconciliation": lambda: (
                services.reconciliation_complete,
                "startup reconciliation complete",
            ),
            "registry": lambda: (
                registry_ready,
                registry_detail,
            ),
        }
    elif services is None:
        checks = {
            **checks,
            "persistence": lambda: (
                False,
                service_error or "durable stores unavailable",
            ),
        }

    application = FastAPI(
        title=configured.service_name,
        description="Versioned durable statistical workspaces and run history service.",
        version=configured.version,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
        redirect_slashes=False,
    )
    application.state.services = services
    application.state.service_error = service_error
    application.include_router(build_health_router(configured, checks))

    @application.exception_handler(Exception)
    async def internal_error_boundary(_: Request, __: Exception) -> JSONResponse:
        message = "The service could not complete the request."
        return JSONResponse(
            status_code=500,
            content={
                "detail": message,
                "error": {"code": "internal_error", "message": message},
            },
        )

    def require_services() -> ServiceContainer:
        current = application.state.services
        if current is None:
            raise HTTPException(
                status_code=503,
                detail=application.state.service_error or "durable stores unavailable",
            )
        return current

    async def json_object(
        request: Request, *, maximum: int
    ) -> tuple[dict[str, Any], bytes]:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > maximum:
                raise HTTPException(
                    status_code=413,
                    detail=f"request body must not exceed {maximum} bytes",
                )
            body.extend(chunk)
        try:
            parsed = json.loads(body)
        except RecursionError as exc:
            raise HTTPException(
                status_code=422, detail="request JSON nesting is too deep"
            ) from exc
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            raise HTTPException(
                status_code=422, detail="request body must be valid JSON"
            ) from exc
        if not isinstance(parsed, dict):
            raise HTTPException(
                status_code=422, detail="request body must be a JSON object"
            )
        return parsed, bytes(body)

    def require_private_admin(request: Request) -> None:
        host = request.client.host if request.client is not None else ""
        if host not in {"127.0.0.1", "::1", "testclient"}:
            raise HTTPException(status_code=403, detail="admin route is private")
        if request.query_params:
            raise HTTPException(status_code=422, detail="admin routes accept no query")

    async def empty_admin_body(request: Request) -> None:
        require_private_admin(request)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 64 * 1024:
                raise HTTPException(status_code=413, detail="admin body is too large")
            body.extend(chunk)
        if not body.strip():
            return
        try:
            parsed = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            raise HTTPException(
                status_code=422, detail="admin body must be JSON"
            ) from exc
        if parsed != {}:
            raise HTTPException(status_code=422, detail="admin body must be empty")

    @application.post("/api/v1/admin/backups", status_code=201)
    async def create_backup(request: Request) -> dict[str, Any]:
        await empty_admin_body(request)
        try:
            return await run_in_threadpool(require_services().recovery.create_backup)
        except TimeoutError as exc:
            raise HTTPException(
                status_code=503, detail="write barrier timed out"
            ) from exc

    @application.get("/api/v1/admin/backups/{backup_id}")
    def get_backup(backup_id: str, request: Request) -> dict[str, Any]:
        require_private_admin(request)
        try:
            return require_services().recovery.verify_backup(backup_id)
        except (KeyError, ValueError) as exc:
            raise HTTPException(
                status_code=404, detail="backup does not exist"
            ) from exc
        except RuntimeError as exc:
            raise HTTPException(
                status_code=409, detail="backup verification failed"
            ) from exc

    @application.post("/api/v1/admin/reconcile")
    async def reconcile(request: Request) -> dict[str, Any]:
        await empty_admin_body(request)
        try:
            return await run_in_threadpool(require_services().reconciler.reconcile)
        except TimeoutError as exc:
            raise HTTPException(
                status_code=503, detail="write barrier timed out"
            ) from exc

    @application.get("/api/v1/capabilities")
    def capabilities() -> dict[str, Any]:
        return {
            "api_version": "v1",
            "registry_version": REGISTRY_VERSION,
            "capabilities": [dict(item) for item in capability_registry],
            "persistence": {
                "required": True,
                "sqlite": {
                    "role": "metadata_control",
                    "schema_version": SCHEMA_VERSION,
                    "ready": True,
                },
                "duckdb": {
                    "role": "analytical",
                    "schema_version": 1,
                    "ready": True,
                },
                "artifacts": {
                    "role": "immutable_bytes",
                    "ready": True,
                },
            },
            "execution": {
                "durable_by_default": True,
                "stateless_public_execution": False,
            },
            "deployment": {
                "source_revision": configured.source_revision,
                "image_digest": configured.image_digest,
            },
            "datasets": {
                "import_formats": ["csv", "tsv", "xlsx", "parquet", "jsonl", "inline"]
            },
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

    def execution_response(payload: dict[str, Any]) -> dict[str, Any] | JSONResponse:
        if payload.get("status") == "rejected":
            payload = {**payload, "detail": payload["error"]["message"]}
            return JSONResponse(payload, status_code=422)
        if payload.get("status") == "failed":
            payload = {**payload, "detail": payload["error"]["message"]}
            return JSONResponse(payload, status_code=500)
        if payload.get("status") == "recovery_required":
            recovery = payload.get("recovery")
            detail = (
                recovery.get("summary")
                if isinstance(recovery, dict)
                and isinstance(recovery.get("summary"), str)
                else "Recorded execution evidence requires operator recovery."
            )
            return JSONResponse({**payload, "detail": detail}, status_code=409)
        return payload

    @application.post("/api/v1/tools/{tool_id}/execute")
    async def execute(tool_id: str, request: Request) -> Any:
        tool = registered_tool(tool_id)
        if tool_contract(tool_id) is None or tool_id not in TOOL_HANDLERS:
            raise HTTPException(
                status_code=404, detail=f"tool is not executable: {tool_id}"
            )
        inputs, raw = await json_object(
            request, maximum=configured.max_execution_body_bytes
        )
        try:
            payload = await run_in_threadpool(
                require_services().runs.execute_legacy,
                tool_id=tool_id,
                inputs=inputs,
                original_bytes=raw,
                idempotency_key=request.headers.get("Idempotency-Key"),
            )
        except IdempotencyConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        payload["tool_version"] = tool["version"]
        return execution_response(payload)

    @application.post("/api/v1/workspaces", status_code=201)
    async def create_workspace(request: Request) -> dict[str, Any]:
        body, _ = await json_object(request, maximum=64 * 1024)
        name = body.get("name")
        if not isinstance(name, str):
            raise HTTPException(status_code=422, detail="name is required")
        description = body.get("description", "")
        if not isinstance(description, str):
            raise HTTPException(status_code=422, detail="description must be a string")
        try:
            return await run_in_threadpool(
                require_services().workspaces.create, name, description
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.get("/api/v1/workspaces")
    def list_workspaces(offset: int = 0, limit: int = 100) -> dict[str, Any]:
        try:
            items = require_services().workspaces.list(offset=offset, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"offset": offset, "limit": limit, "workspaces": items}

    @application.post("/api/v1/workspaces/{workspace_id}/export", status_code=201)
    async def export_workspace(workspace_id: str, request: Request) -> dict[str, Any]:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 64 * 1024:
                raise HTTPException(status_code=413, detail="request body is too large")
            body.extend(chunk)
        if body:
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError as exc:
                raise HTTPException(
                    status_code=422, detail="body must be empty JSON"
                ) from exc
            if parsed != {}:
                raise HTTPException(
                    status_code=422, detail="body must be an empty object"
                )
        try:
            return await run_in_threadpool(
                require_services().portable.export_workspace, workspace_id
            )
        except KeyError as exc:
            raise HTTPException(
                status_code=404, detail="workspace does not exist"
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except (RuntimeError, TimeoutError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.post("/api/v1/workspaces/import", status_code=201)
    async def import_workspace(request: Request) -> dict[str, Any]:
        media_type = request.headers.get("content-type", "").split(";", 1)[0].strip()
        if media_type != "application/vnd.bms-stats-workspace":
            raise HTTPException(
                status_code=415,
                detail="Content-Type must be application/vnd.bms-stats-workspace",
            )
        idempotency_key = request.headers.get("Idempotency-Key")
        if idempotency_key is None:
            raise HTTPException(status_code=422, detail="Idempotency-Key is required")
        body = bytearray()
        bounded = _bounded_request(request, configured.max_upload_bytes)
        async for chunk in bounded.stream():
            if len(body) + len(chunk) > configured.max_upload_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=(
                        "portable bundle must not exceed "
                        f"{configured.max_upload_bytes} bytes"
                    ),
                )
            body.extend(chunk)
        try:
            return await run_in_threadpool(
                require_services().portable.import_workspace,
                bytes(body),
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            status = 409 if "conflict" in str(exc) else 422
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        except TimeoutError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.get("/api/v1/workspaces/{workspace_id}")
    def get_workspace(workspace_id: str) -> dict[str, Any]:
        item = require_services().workspaces.get(workspace_id)
        if item is None:
            raise HTTPException(status_code=404, detail="workspace does not exist")
        return item

    @application.patch("/api/v1/workspaces/{workspace_id}")
    async def update_workspace(workspace_id: str, request: Request) -> dict[str, Any]:
        body, _ = await json_object(request, maximum=64 * 1024)
        allowed = {"name", "description", "status", "expected_revision"}
        if set(body) - allowed:
            raise HTTPException(
                status_code=422, detail="unknown workspace update field"
            )
        try:
            return await run_in_threadpool(
                require_services().workspaces.update, workspace_id, **body
            )
        except KeyError as exc:
            raise HTTPException(
                status_code=404, detail="workspace does not exist"
            ) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.post("/api/v1/datasets/import", status_code=201)
    async def import_dataset(request: Request) -> dict[str, Any]:
        current = require_services()
        content_type = request.headers.get("content-type", "")
        try:
            if content_type.split(";", 1)[0].strip().lower() == "application/json":
                body, _ = await json_object(
                    request, maximum=configured.max_upload_bytes
                )
                has_records = "records" in body
                has_local = "local_path" in body or "expected_sha256" in body
                if has_records and has_local:
                    raise ValueError("records and local_path are mutually exclusive")
                if has_local:
                    if set(body) - {
                        "workspace_id",
                        "name",
                        "local_path",
                        "expected_sha256",
                    }:
                        raise ValueError("unknown local parquet dataset field")
                    local_path = body.get("local_path")
                    expected_sha256 = body.get("expected_sha256")
                    if not isinstance(local_path, str) or not local_path:
                        raise ValueError("local_path must be a non-empty string")
                    if not isinstance(expected_sha256, str) or not expected_sha256:
                        raise ValueError(
                            "expected_sha256 must be a 64-character hex string"
                        )
                    workspace_id = body.get("workspace_id", "ws_default")
                    if not isinstance(workspace_id, str) or not workspace_id:
                        raise ValueError("workspace_id must be a non-empty string")
                    raw_name = body.get("name")
                    if raw_name is not None and not isinstance(raw_name, str):
                        raise ValueError("name must be a string")
                    result = await run_in_threadpool(
                        current.datasets.register_local_parquet,
                        workspace_id=workspace_id,
                        name=raw_name or "Local Parquet dataset",
                        local_path=local_path,
                        expected_sha256=expected_sha256,
                    )
                    result["source"] = {
                        "kind": "local_parquet",
                        "sha256": result["parquet"]["sha256"],
                    }
                    return result
                if set(body) - {"workspace_id", "name", "records"}:
                    raise ValueError("unknown inline dataset field")
                records = body.get("records")
                if not isinstance(records, list):
                    raise ValueError("records must be an array")
                result = await run_in_threadpool(
                    current.datasets.import_inline,
                    workspace_id=str(body.get("workspace_id", "ws_default")),
                    name=str(body.get("name", "Imported dataset")),
                    records=records,
                )
                result["source"] = {
                    "kind": "inline",
                    "sha256": result["source_artifact"].sha256,
                }
                return result
            form = await _bounded_upload_form(request, configured.max_upload_bytes)
            try:
                upload: Any = form.get("file")
                if upload is None or not hasattr(upload, "read"):
                    raise ValueError("multipart import requires a file")
                filename = str(getattr(upload, "filename", "dataset"))
                if len(filename) > MAX_UPLOAD_FILENAME_CHARS:
                    raise ValueError("upload filename is too long")
                workspace_id = str(form.get("workspace_id", "ws_default"))
                dataset_name = str(
                    form.get("name", getattr(upload, "filename", "Imported dataset"))
                )
                data = await upload.read(configured.max_upload_bytes + 1)
            finally:
                await form.close()
            result = await run_in_threadpool(
                current.datasets.import_bytes,
                workspace_id=workspace_id,
                name=dataset_name,
                filename=filename,
                payload=data,
            )
            result["source"] = {
                "kind": result["source_artifact"].kind,
                "sha256": result["source_artifact"].sha256,
            }
            return result
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.get("/api/v1/datasets")
    def list_datasets(
        workspace_id: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        try:
            items = require_services().datasets.list(
                workspace_id=workspace_id, offset=offset, limit=limit
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"offset": offset, "limit": limit, "datasets": items}

    @application.get("/api/v1/datasets/{version_id}")
    def get_dataset(version_id: str) -> dict[str, Any]:
        item = require_services().datasets.get(version_id)
        if item is None:
            raise HTTPException(
                status_code=404, detail="dataset version does not exist"
            )
        return item

    @application.get("/api/v1/datasets/{version_id}/schema")
    def dataset_schema(version_id: str) -> dict[str, Any]:
        item = require_services().datasets.get(version_id)
        if item is None:
            raise HTTPException(
                status_code=404, detail="dataset version does not exist"
            )
        return {
            "dataset_version_id": version_id,
            "columns": item["columns"],
        }

    @application.get("/api/v1/datasets/{version_id}/preview")
    def dataset_preview(
        version_id: str,
        offset: int = 0,
        limit: int = 100,
        sort_column_id: str | None = None,
        descending: bool = False,
    ) -> dict[str, Any]:
        try:
            return require_services().datasets.preview(
                version_id,
                offset=offset,
                limit=limit,
                sort_column_id=sort_column_id,
                descending=descending,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.get("/api/v1/datasets/{version_id}/profile")
    def dataset_profile(version_id: str) -> dict[str, Any]:
        try:
            return require_services().datasets.profile(version_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.post("/api/v1/datasets/{version_id}/transform", status_code=201)
    async def transform_dataset(version_id: str, request: Request) -> dict[str, Any]:
        body, _ = await json_object(request, maximum=256 * 1024)
        try:
            return await run_in_threadpool(
                require_services().datasets.transform, version_id, body
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.post("/api/v1/runs/validate")
    async def validate_run(request: Request) -> dict[str, Any]:
        body, _ = await json_object(
            request, maximum=configured.max_execution_body_bytes
        )
        try:
            return await run_in_threadpool(require_services().runs.validate, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        except (OverflowError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.post("/api/v1/runs")
    async def create_run(request: Request) -> Any:
        body, raw = await json_object(
            request, maximum=configured.max_execution_body_bytes
        )
        try:
            payload = await run_in_threadpool(
                require_services().runs.execute,
                body,
                original_bytes=raw,
                idempotency_key=request.headers.get("Idempotency-Key"),
            )
        except IdempotencyConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        except (OverflowError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return execution_response(payload)

    @application.get("/api/v1/runs")
    def list_runs(
        workspace_id: str | None = None,
        tool_id: str | None = None,
        status: str | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        try:
            runs = require_services().runs.list(
                workspace_id=workspace_id,
                tool_id=tool_id,
                status=status,
                created_from=created_from,
                created_to=created_to,
                offset=offset,
                limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"offset": offset, "limit": limit, "runs": runs}

    @application.get("/api/v1/runs/{run_id}")
    def get_run(run_id: str) -> Any:
        try:
            return require_services().runs.get(run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        except RuntimeError:
            return JSONResponse(
                {
                    "detail": "run evidence is unavailable",
                    "code": "run_evidence_corrupt",
                },
                status_code=409,
            )

    @application.patch("/api/v1/runs/{run_id}")
    async def update_run_metadata(run_id: str, request: Request) -> Any:
        body, _ = await json_object(request, maximum=128 * 1024)
        allowed = {
            "title",
            "notes",
            "figure_settings",
            "figure_settings_patch",
            "expected_revision",
        }
        if set(body) - allowed:
            raise HTTPException(
                status_code=422, detail="unknown run metadata update field"
            )
        kwargs: dict[str, Any] = {}
        if "title" in body:
            kwargs["title"] = body["title"]
        if "notes" in body:
            kwargs["notes"] = body["notes"]
        if "figure_settings" in body:
            kwargs["figure_settings"] = body["figure_settings"]
        if "figure_settings_patch" in body:
            kwargs["figure_settings_patch"] = body["figure_settings_patch"]
        if "expected_revision" in body:
            kwargs["expected_revision"] = body["expected_revision"]
        try:
            return await run_in_threadpool(
                require_services().runs.update_metadata,
                run_id,
                **kwargs,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        except RunRevisionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RuntimeError:
            return JSONResponse(
                {
                    "detail": "run evidence is unavailable",
                    "code": "run_evidence_corrupt",
                },
                status_code=409,
            )

    @application.get("/api/v1/runs/{run_id}/events")
    def run_events(run_id: str) -> dict[str, Any]:
        try:
            return {"run_id": run_id, "events": require_services().runs.events(run_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc

    @application.get("/api/v1/runs/{run_id}/artifacts")
    def run_artifacts(run_id: str) -> dict[str, Any]:
        try:
            return {
                "run_id": run_id,
                "artifacts": require_services().runs.artifacts_for_run(run_id),
            }
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc

    @application.get("/api/v1/runs/{run_id}/lineage")
    def run_lineage(run_id: str) -> dict[str, Any]:
        try:
            return require_services().runs.lineage(run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc

    @application.post("/api/v1/runs/{run_id}/rerun")
    def rerun(run_id: str, request: Request) -> Any:
        try:
            return execution_response(
                require_services().runs.rerun(
                    run_id,
                    idempotency_key=request.headers.get("Idempotency-Key"),
                )
            )
        except IdempotencyConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.get("/api/v1/runs/{run_id}/inputs/{name}")
    def run_input(
        run_id: str, name: str, offset: int = 0, limit: int = 500
    ) -> dict[str, Any]:
        try:
            return require_services().runs.query_input(
                run_id, name, offset=offset, limit=limit
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.get("/api/v1/runs/{run_id}/outputs/{name}")
    def run_output(
        run_id: str, name: str, offset: int = 0, limit: int = 500
    ) -> dict[str, Any]:
        try:
            return require_services().runs.query_output(
                run_id, name, offset=offset, limit=limit
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.get("/api/v1/artifacts/{artifact_id}")
    def get_artifact(artifact_id: str) -> Response:
        current = require_services()
        artifact = current.metadata.get_artifact(artifact_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact does not exist")
        try:
            data = current.artifacts.read_verified(artifact)
        except RuntimeError as exc:
            raise HTTPException(
                status_code=409,
                detail="artifact evidence is unavailable or failed verification",
            ) from exc
        return Response(
            content=data,
            media_type=artifact["media_type"],
            headers={
                "ETag": f'"sha256:{artifact["sha256"]}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @application.on_event("shutdown")
    def close_services() -> None:
        current = application.state.services
        if current is not None:
            current.close()

    return application


app = create_app()
