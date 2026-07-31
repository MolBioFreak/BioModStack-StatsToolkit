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

from bms_stats_toolkit.config import Settings, get_settings
from bms_stats_toolkit.execution import TOOL_CONTRACTS, TOOL_HANDLERS, tool_contract
from bms_stats_toolkit.registry import CAPABILITY_REGISTRY, REGISTRY_VERSION
from bms_stats_toolkit.services.container import ServiceContainer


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


class McpError(Exception):
    def __init__(
        self, code: int, message: str, *, data_code: str | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data_code = data_code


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
    variable_names = sorted(
        {
            name
            for schema in input_schemas.values()
            for name, value in schema["properties"].items()
            if value.get("type") == "array"
        }
    )
    parameter_properties: dict[str, dict[str, Any]] = {}
    for schema in input_schemas.values():
        for name, value in schema["properties"].items():
            if value.get("type") != "array":
                parameter_properties.setdefault(name, deepcopy(value))
    properties: dict[str, dict[str, Any]] = {
        "schema_version": {"type": "string", "enum": ["1.0"]},
        "workspace_id": deepcopy(_STRING_ID),
        "dataset_version_id": deepcopy(_STRING_ID),
        "tool_id": {"type": "string", "enum": list(_TOOL_IDS)},
        "inputs": {
            "oneOf": [
                {"tool_id": tool_id, **deepcopy(schema)}
                for tool_id, schema in input_schemas.items()
            ]
        },
        "variables": _object_schema(
            {
                name: {
                    "type": "array",
                    "items": deepcopy(_STRING_ID),
                    "minItems": 1,
                    "maxItems": 8,
                }
                for name in variable_names
            }
        ),
        "parameters": _object_schema(parameter_properties),
    }
    return _object_schema(
        properties,
        ("tool_id",),
        **{"x-tool-input-schemas": input_schemas},
    )


def _transform_operation_schema(settings: Settings) -> dict[str, Any]:
    column_ids = {
        "type": "array",
        "items": deepcopy(_STRING_ID),
        "minItems": 1,
        "maxItems": settings.max_import_columns,
    }
    metric = _object_schema(
        {
            "name": {"type": "string", "minLength": 1, "maxLength": 500},
            "column_id": deepcopy(_STRING_ID),
            "function": {
                "type": "string",
                "enum": ["count", "mean", "median", "min", "max", "sum", "std"],
            },
        },
        ("name", "column_id", "function"),
    )
    return _object_schema(
        {
            "type": {
                "type": "string",
                "enum": [
                    "filter",
                    "select",
                    "rename",
                    "derive",
                    "sort",
                    "cast",
                    "impute",
                    "aggregate",
                    "group_aggregate",
                    "melt",
                    "pivot",
                    "bin",
                    "date_part",
                    "append",
                    "join",
                ],
            },
            "column_id": deepcopy(_STRING_ID),
            "column_ids": deepcopy(column_ids),
            "operator": {
                "type": "string",
                "enum": [
                    "eq",
                    "ne",
                    "gt",
                    "gte",
                    "lt",
                    "lte",
                    "in",
                    "not_in",
                    "contains",
                    "add",
                    "subtract",
                    "multiply",
                    "divide",
                ],
            },
            "value": {},
            "mapping": {
                "type": "object",
                "additionalProperties": {"type": "string", "maxLength": 500},
                "maxProperties": settings.max_import_columns,
            },
            "left_column_id": deepcopy(_STRING_ID),
            "right_column_id": deepcopy(_STRING_ID),
            "name": {"type": "string", "minLength": 1, "maxLength": 500},
            "descending": {"type": "boolean"},
            "target_type": {
                "type": "string",
                "enum": ["string", "integer", "float", "boolean", "datetime"],
            },
            "method": {
                "type": "string",
                "enum": ["mean", "median", "mode", "constant"],
            },
            "group_by": deepcopy(column_ids),
            "metrics": {
                "type": "array",
                "items": metric,
                "minItems": 1,
                "maxItems": settings.max_import_columns,
            },
            "id_vars": deepcopy(column_ids),
            "value_vars": deepcopy(column_ids),
            "variable_name": {"type": "string", "maxLength": 500},
            "value_name": {"type": "string", "maxLength": 500},
            "index": deepcopy(column_ids),
            "columns": deepcopy(_STRING_ID),
            "values": deepcopy(_STRING_ID),
            "function": {
                "type": "string",
                "enum": ["count", "mean", "median", "min", "max", "sum", "std"],
            },
            "bins": {"type": "integer", "minimum": 1, "maximum": 1000},
            "part": {
                "type": "string",
                "enum": ["year", "quarter", "month", "day", "weekday", "hour"],
            },
            "right_version_id": deepcopy(_STRING_ID),
            "left_on": deepcopy(column_ids),
            "right_on": deepcopy(column_ids),
            "how": {"type": "string", "enum": ["inner", "left", "right", "outer"]},
            "validate": {
                "type": "string",
                "enum": ["one_to_one", "one_to_many", "many_to_one", "many_to_many"],
            },
        },
        ("type",),
    )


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


def _validate_schema(schema: Mapping[str, Any], value: Any, *, path: str) -> None:
    alternatives = schema.get("oneOf")
    if isinstance(alternatives, list):
        matches = 0
        for alternative in alternatives:
            try:
                _validate_schema(alternative, value, path=path)
            except ValueError:
                continue
            matches += 1
        if matches == 0:
            raise ValueError(f"{path} does not match an allowed shape")
        return
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(value, dict):
            raise ValueError(f"{path} must be an object")
        required = set(schema.get("required", ()))
        if required - set(value):
            raise ValueError(f"{path} is missing required fields")
        properties = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        for key, item in value.items():
            child = properties.get(key)
            if child is None:
                if additional is False:
                    raise ValueError(f"{path} has unexpected fields")
                child = additional if isinstance(additional, Mapping) else None
            if isinstance(child, Mapping):
                _validate_schema(child, item, path=f"{path}.{key}")
        maximum = schema.get("maxProperties")
        if maximum is not None and len(value) > maximum:
            raise ValueError(f"{path} contains too many fields")
    elif expected == "array":
        if not isinstance(value, list):
            raise ValueError(f"{path} must be an array")
        minimum = schema.get("minItems")
        maximum = schema.get("maxItems")
        if minimum is not None and len(value) < minimum:
            raise ValueError(f"{path} contains too few items")
        if maximum is not None and len(value) > maximum:
            raise ValueError(f"{path} contains too many items")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(value):
                _validate_schema(item_schema, item, path=f"{path}[{index}]")
    elif expected == "string":
        if not isinstance(value, str):
            raise ValueError(f"{path} must be a string")
        if len(value) < int(schema.get("minLength", 0)):
            raise ValueError(f"{path} is too short")
        if len(value) > int(schema.get("maxLength", len(value))):
            raise ValueError(f"{path} is too long")
    elif expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{path} must be an integer")
    elif expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{path} must be a number")
        try:
            if not math.isfinite(float(value)):
                raise ValueError(f"{path} must be finite")
        except OverflowError as exc:
            raise ValueError(f"{path} must be finite") from exc
    elif expected == "boolean" and not isinstance(value, bool):
        raise ValueError(f"{path} must be a boolean")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path} is outside the allowlist")
    if expected in {"integer", "number"}:
        if "minimum" in schema and value < schema["minimum"]:
            raise ValueError(f"{path} is below the minimum")
        if "maximum" in schema and value > schema["maximum"]:
            raise ValueError(f"{path} exceeds the maximum")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            raise ValueError(f"{path} is below the exclusive minimum")
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            raise ValueError(f"{path} exceeds the exclusive maximum")


class StdioMcpServer:
    def __init__(self, settings: Settings, services: ServiceContainer) -> None:
        self.settings = settings
        self.services = services
        self.tools = build_tool_definitions(settings)
        self.tool_map = {item["name"]: item for item in self.tools}
        self.max_frame_bytes = max(
            settings.max_execution_body_bytes,
            4 * math.ceil(settings.max_upload_bytes / 3) + MAX_FRAME_OVERHEAD,
        )
        self.max_result_bytes = max(settings.max_execution_body_bytes, 65_536)

    def _capabilities(self) -> dict[str, Any]:
        def ready(probe: Any) -> bool:
            try:
                return bool(probe()["ok"])
            except Exception:
                return False

        return {
            "api_version": "v1",
            "registry_version": REGISTRY_VERSION,
            "capabilities": [dict(item) for item in CAPABILITY_REGISTRY],
            "persistence": {
                "required": True,
                "sqlite": {
                    "role": "metadata_control",
                    "schema_version": 3,
                    "ready": ready(self.services.metadata.integrity_status),
                },
                "duckdb": {
                    "role": "analytical",
                    "schema_version": 1,
                    "ready": ready(self.services.analytics.integrity_status),
                },
                "artifacts": {
                    "role": "immutable_bytes",
                    "ready": ready(self.services.artifacts.integrity_status),
                },
            },
            "execution": {
                "durable_by_default": True,
                "stateless_public_execution": False,
            },
            "datasets": {
                "import_formats": ["csv", "tsv", "xlsx", "parquet", "jsonl", "inline"]
            },
        }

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
        if name == "stats_get_capabilities":
            return self._capabilities()
        if name == "stats_create_workspace":
            return self.services.workspaces.create(
                arguments["name"], arguments.get("description", "")
            )
        if name == "stats_list_workspaces":
            offset = arguments.get("offset", 0)
            limit = arguments.get("limit", 100)
            return {
                "offset": offset,
                "limit": limit,
                "workspaces": self.services.workspaces.list(offset=offset, limit=limit),
            }
        if name == "stats_get_workspace":
            item = self.services.workspaces.get(arguments["workspace_id"])
            if item is None:
                raise KeyError("workspace does not exist")
            return item
        if name == "stats_import_dataset":
            content = arguments["content"]
            if arguments["encoding"] == "base64":
                try:
                    payload = base64.b64decode(content.encode("ascii"), validate=True)
                except (UnicodeEncodeError, ValueError) as exc:
                    raise ValueError("content is not valid base64") from exc
            else:
                payload = content.encode("utf-8")
            if len(payload) > self.settings.max_upload_bytes:
                raise ValueError("upload exceeds configured maximum")
            result = self.services.datasets.import_bytes(
                workspace_id=arguments["workspace_id"],
                name=arguments["name"],
                filename=arguments["filename"],
                payload=payload,
            )
            return self._dataset_result(result)
        if name == "stats_list_datasets":
            offset = arguments.get("offset", 0)
            limit = arguments.get("limit", 100)
            return {
                "offset": offset,
                "limit": limit,
                "datasets": self.services.datasets.list(
                    workspace_id=arguments.get("workspace_id"),
                    offset=offset,
                    limit=limit,
                ),
            }
        if name == "stats_get_dataset":
            item = self.services.datasets.get(arguments["dataset_version_id"])
            if item is None:
                raise KeyError("dataset version does not exist")
            return item
        if name == "stats_get_dataset_schema":
            item = self.services.datasets.get(arguments["dataset_version_id"])
            if item is None:
                raise KeyError("dataset version does not exist")
            return {
                "dataset_version_id": arguments["dataset_version_id"],
                "columns": item["columns"],
            }
        if name == "stats_profile_dataset":
            return self.services.datasets.profile(arguments["dataset_version_id"])
        if name == "stats_preview_dataset":
            return self.services.datasets.preview(
                arguments["dataset_version_id"],
                offset=arguments.get("offset", 0),
                limit=arguments.get("limit", 100),
                sort_column_id=arguments.get("sort_column_id"),
                descending=arguments.get("descending", False),
            )
        if name == "stats_transform_dataset":
            result = self.services.datasets.transform(
                arguments["dataset_version_id"], arguments["operation"]
            )
            return self._dataset_result(result)
        if name == "stats_list_tools":
            return self._tool_catalog()
        if name == "stats_describe_tool":
            return self._tool_detail(arguments["tool_id"])
        if name == "stats_validate_run":
            return self.services.runs.validate(arguments)
        if name == "stats_run_tool":
            original = _canonical(arguments).encode("utf-8")
            return self.services.runs.execute(
                arguments,
                original_bytes=original,
                actor="mcp",
            )
        if name == "stats_get_run":
            return self.services.runs.get(arguments["run_id"])
        if name == "stats_list_runs":
            offset = arguments.get("offset", 0)
            limit = arguments.get("limit", 100)
            return {
                "offset": offset,
                "limit": limit,
                "runs": self.services.runs.list(
                    workspace_id=arguments.get("workspace_id"),
                    tool_id=arguments.get("tool_id"),
                    status=arguments.get("status"),
                    offset=offset,
                    limit=limit,
                ),
            }
        if name == "stats_rerun":
            return self.services.runs.rerun(arguments["run_id"], actor="mcp")
        if name == "stats_list_run_artifacts":
            offset = arguments.get("offset", 0)
            limit = arguments.get("limit", MAX_ARTIFACT_LIST_LIMIT)
            artifacts = self.services.runs.artifacts_for_run(arguments["run_id"])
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
        if name == "stats_export_artifact":
            artifact = self.services.metadata.get_artifact(arguments["artifact_id"])
            if artifact is None or artifact["run_id"] != arguments["run_id"]:
                raise KeyError("artifact does not exist for run")
            self.services.artifacts.verify(artifact)
            return self._artifact_metadata(artifact)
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
            if name != "stats_run_tool":
                _validate_schema(definition["inputSchema"], arguments, path="arguments")
            elif (
                len(_canonical(arguments).encode("utf-8"))
                > self.settings.max_execution_body_bytes
            ):
                raise ValueError("run request exceeds configured maximum")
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
    services: ServiceContainer | None = None
    try:
        services = ServiceContainer.build(settings)
        return StdioMcpServer(settings, services).serve()
    except (KeyboardInterrupt, BrokenPipeError):
        return 0
    except Exception:
        return 1
    finally:
        if services is not None:
            services.close()


if __name__ == "__main__":
    raise SystemExit(main())
