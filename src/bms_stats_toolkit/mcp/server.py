"""Bounded JSON-RPC/MCP adapter over the durable application services."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict, is_dataclass
import json
import math
import sys
from typing import Any, Final
from urllib import request as loopback_http
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
import uuid

from bms_stats_toolkit.config import Settings, get_settings
from bms_stats_toolkit.contracts import (
    transform_operation_schema as _transform_operation_schema,
)
from bms_stats_toolkit.contracts import validate_schema as _validate_schema
from bms_stats_toolkit.execution import TOOL_CONTRACTS, TOOL_HANDLERS, tool_contract
from bms_stats_toolkit.registry import CAPABILITY_REGISTRY, REGISTRY_VERSION


JSONRPC_VERSION: Final = "2.0"
MCP_PROTOCOL_VERSION: Final = "2024-11-05"
SERVER_NAME: Final = "bms-stats-toolkit"
SERVER_VERSION: Final = "1.0.0"
MAX_FRAME_OVERHEAD: Final = 65_536
MAX_LIST_LIMIT: Final = 500
MAX_ARTIFACT_LIST_LIMIT: Final = 100

_JSON_OBJECT = {"type": "object", "additionalProperties": False, "properties": {}}
_STRING_ID = {"type": "string", "minLength": 1, "maxLength": 200}
_PAGE_PROPERTIES = {
    "offset": {"type": "integer", "minimum": 0},
    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIST_LIMIT},
}
_TOOL_IDS = tuple(TOOL_HANDLERS)
_RUN_STATUSES = (
    "accepted",
    "validating",
    "prepared",
    "running",
    "materializing",
    "completed",
    "rejected",
    "failed",
    "recovery_required",
)
_UTC_BOUND = {
    "type": "string",
    "maxLength": 27,
    "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$",
}


class McpError(Exception):
    def __init__(
        self, code: int, message: str, *, data_code: str | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data_code = data_code


class ApiResponseError(Exception):
    def __init__(self, status: int, payload: Any) -> None:
        super().__init__(f"canonical API returned HTTP {status}")
        self.status = status
        self.payload = payload


class _RejectRedirects(loopback_http.HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        return None


class LoopbackApiClient:
    """Bounded client for the one canonical REST persistence owner."""

    def __init__(self, base_url: str, *, maximum_response_bytes: int) -> None:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "::1"}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("MCP API base URL must be an HTTP loopback origin")
        try:
            parsed_port = parsed.port
        except ValueError as exc:
            raise ValueError("MCP API base URL has an invalid port") from exc
        port = parsed_port if parsed_port is not None else 80
        host = (
            f"[{parsed.hostname}]" if ":" in str(parsed.hostname) else parsed.hostname
        )
        self.base_url = f"http://{host}:{port}"
        self.maximum_response_bytes = maximum_response_bytes
        self._opener = loopback_http.build_opener(
            loopback_http.ProxyHandler({}), _RejectRedirects()
        )

    def request(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        multipart: tuple[Mapping[str, str], str, bytes] | None = None,
    ) -> Any:
        if not path.startswith("/api/v1/"):
            raise ValueError("MCP API request path is outside the fixed v1 surface")
        url = self.base_url + path
        if query:
            filtered = {key: value for key, value in query.items() if value is not None}
            if filtered:
                url += "?" + urlencode(filtered)
        body: bytes | None = None
        headers: dict[str, str] = {"Accept": "application/json"}
        if json_body is not None:
            body = _canonical(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif multipart is not None:
            fields, filename, content = multipart
            boundary = "bms-stats-" + uuid.uuid4().hex
            while boundary.encode() in content:
                boundary = "bms-stats-" + uuid.uuid4().hex
            chunks: list[bytes] = []
            for name, value in fields.items():
                chunks.extend(
                    [
                        f"--{boundary}\r\n".encode(),
                        (
                            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                        ).encode(),
                        value.encode("utf-8"),
                        b"\r\n",
                    ]
                )
            safe_filename = (
                filename.replace('"', "").replace("\r", "").replace("\n", "")
            )
            chunks.extend(
                [
                    f"--{boundary}\r\n".encode(),
                    (
                        'Content-Disposition: form-data; name="file"; '
                        f'filename="{safe_filename}"\r\n'
                    ).encode(),
                    b"Content-Type: application/octet-stream\r\n\r\n",
                    content,
                    b"\r\n",
                    f"--{boundary}--\r\n".encode(),
                ]
            )
            body = b"".join(chunks)
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        request = loopback_http.Request(url, data=body, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=30) as response:
                raw = response.read(self.maximum_response_bytes + 1)
                if len(raw) > self.maximum_response_bytes:
                    raise McpError(
                        -32603, "Canonical API response exceeds the MCP limit."
                    )
                return json.loads(raw)
        except HTTPError as exc:
            raw = exc.read(self.maximum_response_bytes + 1)
            payload: Any = {}
            if len(raw) <= self.maximum_response_bytes:
                try:
                    payload = json.loads(raw)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    payload = {}
            raise ApiResponseError(exc.code, payload) from exc
        except (TimeoutError, URLError) as exc:
            raise McpError(
                -32603,
                "Canonical Stats API is unavailable.",
                data_code="api_unavailable",
            ) from exc


def _object_schema(
    properties: Mapping[str, Mapping[str, Any]],
    required: tuple[str, ...] = (),
    **extra: Any,
) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": deepcopy(dict(properties)),
        "required": list(required),
        **extra,
    }


def _tool_input_schemas() -> dict[str, dict[str, Any]]:
    return {
        tool_id: deepcopy(dict(contract["request_schema"]))
        for tool_id, contract in TOOL_CONTRACTS.items()
    }


def _run_schema() -> dict[str, Any]:
    input_schemas = _tool_input_schemas()
    branches: list[dict[str, Any]] = []
    for tool_id, input_schema in input_schemas.items():
        input_properties = input_schema["properties"]
        variables = _object_schema(
            {
                name: {
                    "type": "array",
                    "items": deepcopy(_STRING_ID),
                    "minItems": 1,
                    "maxItems": 8,
                }
                for name, value in input_properties.items()
                if value.get("type") == "array"
            }
        )
        parameters = _object_schema(
            {
                name: deepcopy(value)
                for name, value in input_properties.items()
                if value.get("type") != "array"
            }
        )
        common = {
            "schema_version": {"type": "string", "enum": ["1.0"]},
            "workspace_id": deepcopy(_STRING_ID),
            "tool_id": {"const": tool_id},
        }
        branches.extend(
            (
                _object_schema(
                    {**common, "inputs": deepcopy(input_schema)},
                    ("tool_id", "inputs"),
                ),
                _object_schema(
                    {
                        **common,
                        "dataset_version_id": deepcopy(_STRING_ID),
                        "variables": variables,
                        "parameters": parameters,
                    },
                    ("tool_id", "dataset_version_id", "variables"),
                ),
            )
        )
    return {"oneOf": branches, "x-tool-input-schemas": input_schemas}


def build_tool_definitions(settings: Settings) -> tuple[dict[str, Any], ...]:
    page = deepcopy(_PAGE_PROPERTIES)
    run_schema = _run_schema()
    artifact_page = {
        "offset": deepcopy(page["offset"]),
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_ARTIFACT_LIST_LIMIT,
        },
    }
    import_content_max = 4 * math.ceil(settings.max_upload_bytes / 3)
    definitions = (
        (
            "stats_get_capabilities",
            "Get durable service capabilities.",
            deepcopy(_JSON_OBJECT),
        ),
        (
            "stats_create_workspace",
            "Create a durable workspace.",
            _object_schema(
                {
                    "name": {"type": "string", "minLength": 1, "maxLength": 200},
                    "description": {"type": "string", "maxLength": 4000},
                },
                ("name",),
            ),
        ),
        (
            "stats_list_workspaces",
            "List durable workspaces with bounded pagination.",
            _object_schema(page),
        ),
        (
            "stats_get_workspace",
            "Get one durable workspace.",
            _object_schema({"workspace_id": deepcopy(_STRING_ID)}, ("workspace_id",)),
        ),
        (
            "stats_export_workspace",
            "Create a deterministic portable workspace bundle and download identity.",
            _object_schema({"workspace_id": deepcopy(_STRING_ID)}, ("workspace_id",)),
        ),
        (
            "stats_import_dataset",
            "Import bounded file content through the durable dataset service.",
            _object_schema(
                {
                    "workspace_id": deepcopy(_STRING_ID),
                    "name": {"type": "string", "minLength": 1, "maxLength": 500},
                    "filename": {"type": "string", "minLength": 1, "maxLength": 500},
                    "encoding": {"type": "string", "enum": ["base64", "utf8"]},
                    "content": {
                        "type": "string",
                        "maxLength": import_content_max,
                    },
                },
                ("workspace_id", "name", "filename", "encoding", "content"),
            ),
        ),
        (
            "stats_list_datasets",
            "List immutable dataset versions.",
            _object_schema({"workspace_id": deepcopy(_STRING_ID), **page}),
        ),
        (
            "stats_get_dataset",
            "Get one immutable dataset version.",
            _object_schema(
                {"dataset_version_id": deepcopy(_STRING_ID)}, ("dataset_version_id",)
            ),
        ),
        (
            "stats_get_dataset_schema",
            "Get the bounded schema for one dataset version.",
            _object_schema(
                {"dataset_version_id": deepcopy(_STRING_ID)}, ("dataset_version_id",)
            ),
        ),
        (
            "stats_profile_dataset",
            "Profile one dataset through the bounded analytical service.",
            _object_schema(
                {"dataset_version_id": deepcopy(_STRING_ID)}, ("dataset_version_id",)
            ),
        ),
        (
            "stats_preview_dataset",
            "Preview bounded dataset rows.",
            _object_schema(
                {
                    "dataset_version_id": deepcopy(_STRING_ID),
                    "offset": deepcopy(page["offset"]),
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_LIST_LIMIT,
                    },
                    "sort_column_id": deepcopy(_STRING_ID),
                    "descending": {"type": "boolean"},
                },
                ("dataset_version_id",),
            ),
        ),
        (
            "stats_transform_dataset",
            "Create an immutable child dataset with an allowlisted transform.",
            _object_schema(
                {
                    "dataset_version_id": deepcopy(_STRING_ID),
                    "operation": _transform_operation_schema(settings),
                },
                ("dataset_version_id", "operation"),
            ),
        ),
        (
            "stats_list_tools",
            "List the nine governed statistical tools.",
            deepcopy(_JSON_OBJECT),
        ),
        (
            "stats_describe_tool",
            "Describe one governed statistical tool and load only its schema.",
            _object_schema(
                {"tool_id": {"type": "string", "enum": list(_TOOL_IDS)}},
                ("tool_id",),
            ),
        ),
        (
            "stats_validate_run",
            "Validate and normalize a run without executing it.",
            run_schema,
        ),
        ("stats_run_tool", "Execute one governed tool as a durable run.", run_schema),
        (
            "stats_get_run",
            "Reload one durable run.",
            _object_schema({"run_id": deepcopy(_STRING_ID)}, ("run_id",)),
        ),
        (
            "stats_list_runs",
            "List durable runs with bounded filters and pagination.",
            _object_schema(
                {
                    "workspace_id": deepcopy(_STRING_ID),
                    "tool_id": {"type": "string", "enum": list(_TOOL_IDS)},
                    "status": {"type": "string", "enum": list(_RUN_STATUSES)},
                    "created_from": deepcopy(_UTC_BOUND),
                    "created_to": deepcopy(_UTC_BOUND),
                    **page,
                }
            ),
        ),
        (
            "stats_rerun",
            "Create a durable rerun from a stored normalized request.",
            _object_schema({"run_id": deepcopy(_STRING_ID)}, ("run_id",)),
        ),
        (
            "stats_list_run_artifacts",
            "List bounded safe artifact metadata for one run.",
            _object_schema(
                {"run_id": deepcopy(_STRING_ID), **artifact_page}, ("run_id",)
            ),
        ),
        (
            "stats_export_artifact",
            "Return bounded artifact metadata and a download identity.",
            _object_schema(
                {
                    "run_id": deepcopy(_STRING_ID),
                    "artifact_id": deepcopy(_STRING_ID),
                },
                ("run_id", "artifact_id"),
            ),
        ),
    )
    return tuple(
        {"name": name, "description": description, "inputSchema": schema}
        for name, description, schema in definitions
    )


def _json_ready(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return _json_ready(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    if hasattr(value, "item"):
        return value.item()
    return value


def _strip_storage_paths(value: Any) -> Any:
    ready = _json_ready(value)
    if isinstance(ready, dict):
        return {
            key: _strip_storage_paths(item)
            for key, item in ready.items()
            if key != "relative_path"
        }
    if isinstance(ready, list):
        return [_strip_storage_paths(item) for item in ready]
    return ready


def _canonical(value: Any) -> str:
    return json.dumps(
        _json_ready(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _dump(value: Any) -> str:
    return json.dumps(
        _strip_storage_paths(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _reject_constant(_value: str) -> None:
    raise ValueError("non-finite JSON number")


def _depth_exceeds(value: Any, maximum: int) -> bool:
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > maximum:
            return True
        if isinstance(current, dict):
            stack.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            stack.extend((item, depth + 1) for item in current)
    return False


class StdioMcpServer:
    def __init__(self, settings: Settings, api: LoopbackApiClient) -> None:
        self.settings = settings
        self.api = api
        self.tools = build_tool_definitions(settings)
        self.tool_map = {item["name"]: item for item in self.tools}
        self.max_frame_bytes = max(
            settings.max_execution_body_bytes,
            4 * math.ceil(settings.max_upload_bytes / 3) + MAX_FRAME_OVERHEAD,
        )
        self.max_result_bytes = max(settings.max_execution_body_bytes, 65_536)

    @staticmethod
    def _tool_catalog() -> dict[str, Any]:
        catalog: list[dict[str, Any]] = []
        for item in CAPABILITY_REGISTRY:
            if item.get("kind") != "tool":
                continue
            payload = dict(item)
            tool_id = str(item["id"])
            if tool_id in TOOL_HANDLERS and tool_contract(tool_id) is not None:
                payload["contract_url"] = f"/api/v1/tools/{tool_id}"
                payload["execute_url"] = f"/api/v1/tools/{tool_id}/execute"
            catalog.append(payload)
        return {
            "api_version": "v1",
            "registry_version": REGISTRY_VERSION,
            "tools": catalog,
        }

    @staticmethod
    def _tool_detail(tool_id: str) -> dict[str, Any]:
        item = next(
            (
                entry
                for entry in CAPABILITY_REGISTRY
                if entry.get("kind") == "tool" and entry.get("id") == tool_id
            ),
            None,
        )
        contract = tool_contract(tool_id)
        if item is None or contract is None or tool_id not in TOOL_HANDLERS:
            raise KeyError("tool does not exist")
        return {
            "api_version": "v1",
            "tool": dict(item),
            "execute_url": f"/api/v1/tools/{tool_id}/execute",
            **deepcopy(dict(contract)),
        }

    @staticmethod
    def _dataset_result(result: Mapping[str, Any]) -> dict[str, Any]:
        payload = {
            key: value for key, value in result.items() if not key.endswith("_artifact")
        }
        source = result.get("source_artifact")
        if source is not None:
            ready = _json_ready(source)
            payload["source"] = {"kind": ready["kind"], "sha256": ready["sha256"]}
        return _strip_storage_paths(payload)

    @staticmethod
    def _artifact_metadata(artifact: Mapping[str, Any]) -> dict[str, Any]:
        artifact_id = str(artifact["artifact_id"])
        return {
            "artifact_id": artifact_id,
            "workspace_id": artifact["workspace_id"],
            "run_id": artifact["run_id"],
            "kind": artifact["kind"],
            "media_type": artifact["media_type"],
            "size_bytes": artifact["size_bytes"],
            "created_at": artifact["created_at"],
            "availability_state": artifact["availability_state"],
            "immutable": bool(artifact["immutable"]),
            "download_identity": {
                "artifact_id": artifact_id,
                "transport": "rest",
                "route": f"/api/v1/artifacts/{artifact_id}",
            },
        }

    def _invoke(self, name: str, arguments: dict[str, Any]) -> Any:
        try:
            if name == "stats_get_capabilities":
                return self.api.request("GET", "/api/v1/capabilities")
            if name == "stats_create_workspace":
                return self.api.request(
                    "POST", "/api/v1/workspaces", json_body=arguments
                )
            if name == "stats_list_workspaces":
                return self.api.request("GET", "/api/v1/workspaces", query=arguments)
            if name == "stats_get_workspace":
                workspace_id = quote(arguments["workspace_id"], safe="")
                return self.api.request("GET", f"/api/v1/workspaces/{workspace_id}")
            if name == "stats_export_workspace":
                workspace_id = quote(arguments["workspace_id"], safe="")
                result = self.api.request(
                    "POST", f"/api/v1/workspaces/{workspace_id}/export", json_body={}
                )
                route = str(result.pop("download_url"))
                result["download_identity"] = {
                    "artifact_id": result["artifact_id"],
                    "transport": "rest",
                    "route": route,
                }
                return result
            if name == "stats_import_dataset":
                content = arguments["content"]
                if arguments["encoding"] == "base64":
                    try:
                        payload = base64.b64decode(
                            content.encode("ascii"), validate=True
                        )
                    except (UnicodeEncodeError, ValueError) as exc:
                        raise ValueError("content is not valid base64") from exc
                else:
                    payload = content.encode("utf-8")
                if len(payload) > self.settings.max_upload_bytes:
                    raise ValueError("upload exceeds configured maximum")
                result = self.api.request(
                    "POST",
                    "/api/v1/datasets/import",
                    multipart=(
                        {
                            "workspace_id": arguments["workspace_id"],
                            "name": arguments["name"],
                        },
                        arguments["filename"],
                        payload,
                    ),
                )
                return self._dataset_result(result)
            if name == "stats_list_datasets":
                return self.api.request("GET", "/api/v1/datasets", query=arguments)
            if name == "stats_get_dataset":
                version_id = quote(arguments["dataset_version_id"], safe="")
                return self.api.request("GET", f"/api/v1/datasets/{version_id}")
            if name == "stats_get_dataset_schema":
                version_id = quote(arguments["dataset_version_id"], safe="")
                return self.api.request("GET", f"/api/v1/datasets/{version_id}/schema")
            if name == "stats_profile_dataset":
                version_id = quote(arguments["dataset_version_id"], safe="")
                return self.api.request("GET", f"/api/v1/datasets/{version_id}/profile")
            if name == "stats_preview_dataset":
                version_id = quote(arguments["dataset_version_id"], safe="")
                query = {
                    key: value
                    for key, value in arguments.items()
                    if key != "dataset_version_id"
                }
                return self.api.request(
                    "GET", f"/api/v1/datasets/{version_id}/preview", query=query
                )
            if name == "stats_transform_dataset":
                version_id = quote(arguments["dataset_version_id"], safe="")
                result = self.api.request(
                    "POST",
                    f"/api/v1/datasets/{version_id}/transform",
                    json_body=arguments["operation"],
                )
                return self._dataset_result(result)
            if name == "stats_list_tools":
                return self.api.request("GET", "/api/v1/tools")
            if name == "stats_describe_tool":
                tool_id = quote(arguments["tool_id"], safe="")
                return self.api.request("GET", f"/api/v1/tools/{tool_id}")
            if name == "stats_validate_run":
                return self.api.request(
                    "POST", "/api/v1/runs/validate", json_body=arguments
                )
            if name == "stats_run_tool":
                return self.api.request("POST", "/api/v1/runs", json_body=arguments)
            if name == "stats_get_run":
                run_id = quote(arguments["run_id"], safe="")
                return self.api.request("GET", f"/api/v1/runs/{run_id}")
            if name == "stats_list_runs":
                return self.api.request("GET", "/api/v1/runs", query=arguments)
            if name == "stats_rerun":
                run_id = quote(arguments["run_id"], safe="")
                return self.api.request("POST", f"/api/v1/runs/{run_id}/rerun")
            if name in {"stats_list_run_artifacts", "stats_export_artifact"}:
                run_id = quote(arguments["run_id"], safe="")
                payload = self.api.request("GET", f"/api/v1/runs/{run_id}/artifacts")
                artifacts = payload["artifacts"]
                if name == "stats_export_artifact":
                    artifact = next(
                        (
                            item
                            for item in artifacts
                            if item["artifact_id"] == arguments["artifact_id"]
                        ),
                        None,
                    )
                    if artifact is None:
                        raise KeyError("artifact does not exist for run")
                    return self._artifact_metadata(artifact)
                offset = arguments.get("offset", 0)
                limit = arguments.get("limit", MAX_ARTIFACT_LIST_LIMIT)
                return {
                    "run_id": arguments["run_id"],
                    "offset": offset,
                    "limit": limit,
                    "total": len(artifacts),
                    "artifacts": [
                        self._artifact_metadata(item)
                        for item in artifacts[offset : offset + limit]
                    ],
                }
        except ApiResponseError as exc:
            if (
                exc.status == 409
                and isinstance(exc.payload, dict)
                and exc.payload.get("code") == "run_evidence_corrupt"
            ):
                raise McpError(
                    -32603,
                    "Canonical run evidence is corrupt.",
                    data_code="run_evidence_corrupt",
                ) from exc
            if (
                name == "stats_run_tool"
                and exc.status == 422
                and isinstance(exc.payload, dict)
                and exc.payload.get("status") == "rejected"
            ):
                return {
                    key: value for key, value in exc.payload.items() if key != "detail"
                }
            if exc.status == 404:
                raise KeyError("requested resource does not exist") from exc
            if exc.status in {409, 413, 422}:
                raise ValueError("canonical API rejected the request") from exc
            raise McpError(
                -32603,
                "Canonical Stats API could not complete the operation.",
                data_code="api_error",
            ) from exc
        raise McpError(-32602, "Unknown tool.", data_code="unknown_tool")

    def _bounded_result(self, value: Any) -> Any:
        ready = _strip_storage_paths(value)
        encoded = _dump(ready).encode("utf-8")
        if len(encoded) <= self.max_result_bytes:
            return ready
        if isinstance(ready, dict) and "run_id" in ready:
            return {
                "schema_version": ready.get("schema_version", "1.0"),
                "run_id": ready["run_id"],
                "status": ready.get("status"),
                "result_omitted": True,
                "reason": "result exceeds the MCP response limit",
            }
        raise McpError(-32603, "Result exceeds the MCP response limit.")

    def _call_tool(self, params: Any) -> dict[str, Any]:
        if not isinstance(params, dict) or set(params) - {"name", "arguments"}:
            raise McpError(-32602, "Invalid tool call.", data_code="invalid_params")
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise McpError(-32602, "Invalid tool call.", data_code="invalid_params")
        definition = self.tool_map.get(name)
        if definition is None:
            raise McpError(-32602, "Unknown tool.", data_code="unknown_tool")
        try:
            if (
                name == "stats_run_tool"
                and len(_canonical(arguments).encode("utf-8"))
                > self.settings.max_execution_body_bytes
            ):
                raise ValueError("run request exceeds configured maximum")
            _validate_schema(definition["inputSchema"], arguments, path="arguments")
            result = self._bounded_result(self._invoke(name, arguments))
        except McpError:
            raise
        except KeyError as exc:
            raise McpError(
                -32602,
                "Requested resource does not exist.",
                data_code="not_found",
            ) from exc
        except TimeoutError as exc:
            raise McpError(
                -32603, "Operation timed out.", data_code="operation_timeout"
            ) from exc
        except (OverflowError, TypeError, ValueError) as exc:
            raise McpError(
                -32602,
                "Tool arguments failed validation.",
                data_code="validation_error",
            ) from exc
        text = _dump(result)
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": result,
            "isError": False,
        }

    @staticmethod
    def _error_response(
        request_id: Any,
        code: int,
        message: str,
        *,
        data_code: str | None = None,
    ) -> dict[str, Any]:
        error: dict[str, Any] = {"code": code, "message": message}
        if data_code is not None:
            error["data"] = {"code": data_code}
        return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": error}

    def handle(self, frame: Any) -> dict[str, Any] | None:
        if not isinstance(frame, dict):
            return self._error_response(None, -32600, "Invalid Request")
        request_id = frame.get("id")
        if (
            frame.get("jsonrpc") != JSONRPC_VERSION
            or not isinstance(frame.get("method"), str)
            or set(frame) - {"jsonrpc", "id", "method", "params"}
        ):
            return self._error_response(request_id, -32600, "Invalid Request")
        notification = "id" not in frame
        method = frame["method"]
        params = frame.get("params", {})
        try:
            if method == "initialize":
                if not isinstance(params, dict):
                    raise McpError(-32602, "Invalid initialize parameters.")
                requested = params.get("protocolVersion")
                protocol = (
                    requested
                    if requested in {"2024-11-05", "2025-03-26", "2025-06-18"}
                    else MCP_PROTOCOL_VERSION
                )
                result: Any = {
                    "protocolVersion": protocol,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": "Use only the bounded durable statistical tools listed by tools/list.",
                }
            elif method == "notifications/initialized":
                if not notification:
                    result = {}
                else:
                    return None
            elif method == "ping":
                if params not in ({}, None):
                    raise McpError(-32602, "Invalid ping parameters.")
                result = {}
            elif method == "tools/list":
                if not isinstance(params, dict) or set(params) - {"cursor"}:
                    raise McpError(-32602, "Invalid list parameters.")
                if params.get("cursor") not in (None, ""):
                    raise McpError(-32602, "Invalid list cursor.")
                result = {"tools": self.tools}
            elif method == "tools/call":
                result = self._call_tool(params)
            else:
                raise McpError(-32601, "Method not found")
        except McpError as exc:
            return (
                None
                if notification
                else self._error_response(
                    request_id,
                    exc.code,
                    exc.message,
                    data_code=exc.data_code,
                )
            )
        except Exception:
            return (
                None
                if notification
                else self._error_response(request_id, -32603, "Internal error")
            )
        return (
            None
            if notification
            else {
                "jsonrpc": JSONRPC_VERSION,
                "id": request_id,
                "result": result,
            }
        )

    def serve(self) -> int:
        stdin = sys.stdin.buffer
        stdout = sys.stdout.buffer
        while True:
            line = stdin.readline(self.max_frame_bytes + 1)
            if not line:
                return 0
            if len(line) > self.max_frame_bytes:
                while line and not line.endswith(b"\n"):
                    line = stdin.readline(self.max_frame_bytes + 1)
                response = self._error_response(None, -32700, "Parse error")
            else:
                try:
                    frame = json.loads(
                        line.decode("utf-8"), parse_constant=_reject_constant
                    )
                    if _depth_exceeds(frame, self.settings.max_json_nesting + 4):
                        raise ValueError("JSON nesting exceeds configured maximum")
                except (
                    UnicodeDecodeError,
                    json.JSONDecodeError,
                    RecursionError,
                    ValueError,
                ):
                    response = self._error_response(None, -32700, "Parse error")
                else:
                    response = self.handle(frame)
            if response is None:
                continue
            try:
                stdout.write(_dump(response).encode("utf-8") + b"\n")
                stdout.flush()
            except BrokenPipeError:
                return 0


def main() -> int:
    settings = get_settings()
    try:
        maximum_response_bytes = max(settings.max_execution_body_bytes, 65_536)
        api = LoopbackApiClient(
            settings.mcp_api_base_url,
            maximum_response_bytes=maximum_response_bytes,
        )
        return StdioMcpServer(settings, api).serve()
    except (KeyboardInterrupt, BrokenPipeError):
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
