from __future__ import annotations

import importlib
import inspect
import math
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.execution import (
    TOOL_CONTRACTS,
    TOOL_HANDLERS,
    execute_tool,
    validate_tool_request,
)
from bms_stats_toolkit.registry import CAPABILITY_REGISTRY, REGISTRY_VERSION


def _assert_finite_json(value: Any) -> None:
    if isinstance(value, float):
        assert math.isfinite(value)
    elif isinstance(value, dict):
        for child in value.values():
            _assert_finite_json(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _assert_finite_json(child)


def test_registry_handlers_contracts_and_examples_are_consistent_and_executable() -> (
    None
):
    registry_tools = {
        str(item["id"]) for item in CAPABILITY_REGISTRY if item.get("kind") == "tool"
    }
    assert REGISTRY_VERSION == "1.4.0"
    assert len(registry_tools) == 35
    assert set(TOOL_HANDLERS) == registry_tools
    assert set(TOOL_CONTRACTS) == registry_tools

    for item in CAPABILITY_REGISTRY:
        if item["kind"] != "tool":
            continue
        module_name, attr_name = str(item["python_entrypoint"]).split(":", 1)
        assert callable(getattr(importlib.import_module(module_name), attr_name))
        tool_id = str(item["id"])
        sig = inspect.signature(TOOL_HANDLERS[tool_id])
        assert set(TOOL_CONTRACTS[tool_id]["request_schema"]["properties"]) <= set(
            sig.parameters
        )
        example = TOOL_CONTRACTS[tool_id]["example_request"]
        validate_tool_request(tool_id, example)
        result = execute_tool(tool_id, example)
        assert isinstance(result, dict) and result
        _assert_finite_json(result)


def test_openapi_and_discovery_endpoints_expose_versioned_surface(
    tmp_path: Path,
) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    app = create_app(settings=settings)
    paths = set(app.openapi()["paths"])
    assert {
        "/health/live",
        "/health/ready",
        "/api/v1/capabilities",
        "/api/v1/tools",
        "/api/v1/runs",
        "/api/v1/datasets/import",
        "/api/v1/workspaces",
    } <= paths
    assert all(p.startswith(("/health/", "/api/v1/")) for p in paths)

    with TestClient(app) as client:
        caps = client.get("/api/v1/capabilities")
        assert caps.status_code == 200
        assert caps.json()["registry_version"] == REGISTRY_VERSION
        tools = client.get("/api/v1/tools").json()["tools"]
        assert len(tools) == 35
        assert all("contract_url" in item and "execute_url" in item for item in tools)


@pytest.mark.parametrize(
    "tool_id", ["models.multiple_ols", "models.linear_mixed_effects"]
)
def test_model_contracts_do_not_expose_formula_execution(tool_id: str) -> None:
    properties = TOOL_CONTRACTS[tool_id]["request_schema"]["properties"]
    assert "formula" not in properties
    assert "expression" not in properties
    with pytest.raises(ValueError, match="unexpected fields"):
        validate_tool_request(
            tool_id,
            {**TOOL_CONTRACTS[tool_id]["example_request"], "formula": "__import__(os)"},
        )


def test_resampling_contracts_require_seed_and_bound_resamples() -> None:
    for tool_id in ("inference.permutation_test", "inference.bootstrap_interval"):
        schema = TOOL_CONTRACTS[tool_id]["request_schema"]
        assert schema["properties"]["seed"]["type"] == "integer"
        assert "seed" in schema["required"]
        assert schema["properties"]["n_resamples"]["maximum"] == 50_000
        with pytest.raises(ValueError):
            validate_tool_request(
                tool_id,
                {**TOOL_CONTRACTS[tool_id]["example_request"], "n_resamples": 50_001},
            )
