"""Shared executable JSON contracts for dataset operations and MCP payloads."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import math
from typing import Any

from bms_stats_toolkit.config import Settings


_STRING_ID = {"type": "string", "minLength": 1, "maxLength": 200}


def _object_schema(
    properties: Mapping[str, Mapping[str, Any]],
    required: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": deepcopy(dict(properties)),
        "required": list(required),
    }


def validate_schema(schema: Mapping[str, Any], value: Any, *, path: str) -> None:
    """Validate the bounded JSON Schema subset published by the MCP adapter."""

    alternatives = schema.get("oneOf")
    if isinstance(alternatives, list):
        matches = 0
        for alternative in alternatives:
            try:
                validate_schema(alternative, value, path=path)
            except ValueError:
                continue
            matches += 1
        if matches != 1:
            raise ValueError(f"{path} does not match exactly one allowed shape")
        return

    if "const" in schema and value != schema["const"]:
        raise ValueError(f"{path} does not match the required value")

    expected = schema.get("type")
    if isinstance(expected, list):
        if value is None and "null" in expected:
            return
        non_null = [t for t in expected if t != "null"]
        last_error: ValueError | None = None
        for candidate_type in non_null:
            try:
                validate_schema({**schema, "type": candidate_type}, value, path=path)
                return
            except ValueError as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise ValueError(f"{path} has unsupported type")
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
                validate_schema(child, item, path=f"{path}.{key}")
        minimum = schema.get("minProperties")
        maximum = schema.get("maxProperties")
        if minimum is not None and len(value) < minimum:
            raise ValueError(f"{path} contains too few fields")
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
                validate_schema(item_schema, item, path=f"{path}[{index}]")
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


def transform_operation_schema(settings: Settings) -> dict[str, Any]:
    """Return the exact bounded operation union executed by ``DatasetService``."""

    column_id = deepcopy(_STRING_ID)
    name = {"type": "string", "minLength": 1, "maxLength": 500}
    column_ids = {
        "type": "array",
        "items": deepcopy(column_id),
        "minItems": 1,
        "maxItems": settings.max_import_columns,
    }
    number_array = {
        "type": "array",
        "items": {"type": "number"},
        "minItems": 2,
        "maxItems": settings.max_vector_items,
    }
    mapping = {
        "type": "object",
        "additionalProperties": {},
        "maxProperties": settings.max_import_columns,
    }
    rename_mapping = {
        "type": "object",
        "additionalProperties": {"type": "string", "maxLength": 500},
        "maxProperties": settings.max_import_columns,
    }
    metric = _object_schema(
        {
            "name": deepcopy(name),
            "column_id": deepcopy(column_id),
            "function": {
                "type": "string",
                "enum": ["count", "mean", "median", "min", "max", "sum", "std"],
            },
        },
        ("name", "column_id", "function"),
    )
    metrics = {
        "type": "array",
        "items": metric,
        "minItems": 1,
        "maxItems": settings.max_import_columns,
    }

    def operation(
        kind: str,
        properties: Mapping[str, Mapping[str, Any]],
        required: tuple[str, ...],
    ) -> dict[str, Any]:
        return _object_schema(
            {"type": {"const": kind}, **properties},
            ("type", *required),
        )

    branches = [
        operation(
            "filter",
            {
                "column_id": deepcopy(column_id),
                "operator": {
                    "type": "string",
                    "enum": ["eq", "ne", "gt", "gte", "lt", "lte"],
                },
                "value": {},
            },
            ("column_id", "operator", "value"),
        ),
        operation(
            "filter",
            {
                "column_id": deepcopy(column_id),
                "operator": {"const": "in"},
                "value": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": settings.max_vector_items,
                },
            },
            ("column_id", "operator", "value"),
        ),
        operation(
            "filter",
            {
                "column_id": deepcopy(column_id),
                "operator": {"type": "string", "enum": ["is_null", "not_null"]},
            },
            ("column_id", "operator"),
        ),
        operation("select", {"column_ids": deepcopy(column_ids)}, ("column_ids",)),
        operation("rename", {"mapping": rename_mapping}, ("mapping",)),
        operation(
            "derive",
            {
                "left_column_id": deepcopy(column_id),
                "operator": {
                    "type": "string",
                    "enum": ["add", "subtract", "multiply", "divide"],
                },
                "value": {},
                "name": deepcopy(name),
            },
            ("left_column_id", "operator", "value", "name"),
        ),
        operation(
            "derive",
            {
                "left_column_id": deepcopy(column_id),
                "right_column_id": deepcopy(column_id),
                "operator": {
                    "type": "string",
                    "enum": ["add", "subtract", "multiply", "divide"],
                },
                "name": deepcopy(name),
            },
            ("left_column_id", "right_column_id", "operator", "name"),
        ),
        operation(
            "sort",
            {"column_ids": deepcopy(column_ids), "descending": {"type": "boolean"}},
            ("column_ids",),
        ),
        operation(
            "cast",
            {
                "column_id": deepcopy(column_id),
                "target_type": {
                    "type": "string",
                    "enum": ["string", "integer", "float", "boolean", "datetime"],
                },
            },
            ("column_id", "target_type"),
        ),
        operation(
            "recode",
            {"column_id": deepcopy(column_id), "mapping": mapping},
            ("column_id", "mapping"),
        ),
        operation(
            "impute",
            {
                "column_id": deepcopy(column_id),
                "method": {"const": "value"},
                "value": {},
            },
            ("column_id", "method", "value"),
        ),
        operation(
            "impute",
            {
                "column_id": deepcopy(column_id),
                "method": {"type": "string", "enum": ["mean", "median", "mode"]},
            },
            ("column_id", "method"),
        ),
        operation(
            "aggregate",
            {"group_by": deepcopy(column_ids), "metrics": deepcopy(metrics)},
            ("metrics",),
        ),
        operation(
            "group_aggregate",
            {"group_by": deepcopy(column_ids), "metrics": deepcopy(metrics)},
            ("metrics",),
        ),
        operation(
            "melt",
            {
                "id_vars": deepcopy(column_ids),
                "value_vars": deepcopy(column_ids),
                "variable_name": deepcopy(name),
                "value_name": deepcopy(name),
            },
            ("value_vars",),
        ),
        operation(
            "pivot",
            {
                "index": deepcopy(column_ids),
                "columns": deepcopy(column_id),
                "values": deepcopy(column_id),
                "function": {
                    "type": "string",
                    "enum": ["first", "sum", "mean", "min", "max", "count"],
                },
            },
            ("columns", "values"),
        ),
        operation(
            "bin",
            {
                "column_id": deepcopy(column_id),
                "boundaries": number_array,
                "labels": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 500},
                    "minItems": 1,
                    "maxItems": settings.max_vector_items,
                },
                "name": deepcopy(name),
            },
            ("column_id", "boundaries"),
        ),
        operation(
            "date_part",
            {
                "column_id": deepcopy(column_id),
                "part": {
                    "type": "string",
                    "enum": ["year", "month", "day", "dayofweek", "hour"],
                },
                "name": deepcopy(name),
            },
            ("column_id", "part"),
        ),
        operation(
            "sample",
            {
                "seed": {"type": "integer"},
                "n": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": settings.max_import_rows,
                },
            },
            ("seed", "n"),
        ),
        operation(
            "sample",
            {
                "seed": {"type": "integer"},
                "fraction": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "maximum": 1,
                },
            },
            ("seed", "fraction"),
        ),
        operation(
            "append",
            {"right_version_id": deepcopy(_STRING_ID)},
            ("right_version_id",),
        ),
        operation(
            "join",
            {
                "right_version_id": deepcopy(_STRING_ID),
                "left_on": deepcopy(column_ids),
                "right_on": deepcopy(column_ids),
                "how": {
                    "type": "string",
                    "enum": ["inner", "left", "right", "outer"],
                },
                "validate": {
                    "type": "string",
                    "enum": [
                        "one_to_one",
                        "one_to_many",
                        "many_to_one",
                        "many_to_many",
                    ],
                },
            },
            ("right_version_id", "left_on", "right_on"),
        ),
    ]
    return {
        "oneOf": branches,
        "x-operation-types": sorted(
            {str(branch["properties"]["type"]["const"]) for branch in branches}
        ),
    }


def validate_transform_operation(
    settings: Settings, operation: Mapping[str, Any]
) -> None:
    validate_schema(transform_operation_schema(settings), operation, path="operation")
