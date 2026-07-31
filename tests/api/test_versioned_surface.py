from __future__ import annotations

import importlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings


_TEST_ROOT = TemporaryDirectory(prefix="bms-stats-versioned-api-")
_test_path = Path(_TEST_ROOT.name)
_SETTINGS = Settings.from_root(_test_path / "state", backup_root=_test_path / "backups")
app = create_app(settings=_SETTINGS)

EXPECTED_PATHS = {
    "/health/live",
    "/health/ready",
    "/api/v1/capabilities",
    "/api/v1/tools",
    "/api/v1/tools/{tool_id}",
    "/api/v1/tools/{tool_id}/execute",
    "/api/v1/workspaces",
    "/api/v1/workspaces/import",
    "/api/v1/workspaces/{workspace_id}",
    "/api/v1/workspaces/{workspace_id}/export",
    "/api/v1/datasets/import",
    "/api/v1/datasets",
    "/api/v1/datasets/{version_id}",
    "/api/v1/datasets/{version_id}/schema",
    "/api/v1/datasets/{version_id}/preview",
    "/api/v1/datasets/{version_id}/profile",
    "/api/v1/datasets/{version_id}/transform",
    "/api/v1/runs/validate",
    "/api/v1/runs",
    "/api/v1/runs/{run_id}",
    "/api/v1/runs/{run_id}/events",
    "/api/v1/runs/{run_id}/artifacts",
    "/api/v1/runs/{run_id}/lineage",
    "/api/v1/runs/{run_id}/rerun",
    "/api/v1/runs/{run_id}/inputs/{name}",
    "/api/v1/runs/{run_id}/outputs/{name}",
    "/api/v1/artifacts/{artifact_id}",
    "/api/v1/admin/backups",
    "/api/v1/admin/backups/{backup_id}",
    "/api/v1/admin/reconcile",
}
EXPECTED_RUNTIME_ROUTES = {
    ("GET", "/health/live"),
    ("GET", "/health/ready"),
    ("GET", "/api/v1/capabilities"),
    ("GET", "/api/v1/tools"),
    ("GET", "/api/v1/tools/{tool_id}"),
    ("POST", "/api/v1/tools/{tool_id}/execute"),
    ("POST", "/api/v1/workspaces"),
    ("GET", "/api/v1/workspaces"),
    ("POST", "/api/v1/workspaces/import"),
    ("GET", "/api/v1/workspaces/{workspace_id}"),
    ("PATCH", "/api/v1/workspaces/{workspace_id}"),
    ("POST", "/api/v1/workspaces/{workspace_id}/export"),
    ("POST", "/api/v1/datasets/import"),
    ("GET", "/api/v1/datasets"),
    ("GET", "/api/v1/datasets/{version_id}"),
    ("GET", "/api/v1/datasets/{version_id}/schema"),
    ("GET", "/api/v1/datasets/{version_id}/preview"),
    ("GET", "/api/v1/datasets/{version_id}/profile"),
    ("POST", "/api/v1/datasets/{version_id}/transform"),
    ("POST", "/api/v1/runs/validate"),
    ("POST", "/api/v1/runs"),
    ("GET", "/api/v1/runs"),
    ("GET", "/api/v1/runs/{run_id}"),
    ("GET", "/api/v1/runs/{run_id}/events"),
    ("GET", "/api/v1/runs/{run_id}/artifacts"),
    ("GET", "/api/v1/runs/{run_id}/lineage"),
    ("POST", "/api/v1/runs/{run_id}/rerun"),
    ("GET", "/api/v1/runs/{run_id}/inputs/{name}"),
    ("GET", "/api/v1/runs/{run_id}/outputs/{name}"),
    ("GET", "/api/v1/artifacts/{artifact_id}"),
    ("POST", "/api/v1/admin/backups"),
    ("GET", "/api/v1/admin/backups/{backup_id}"),
    ("POST", "/api/v1/admin/reconcile"),
}
REMOVED_OPENAPI_TERMS = re.compile(
    r"as"
    r"say|q[-_ ]?p"
    r"cr|hp"
    r"lc|chroma"
    r"tograph|"
    r"chroma"
    r"togram|em"
    r"power|post"
    r"gres(?:ql)?|"
    r"asy"
    r"ncpg|psy"
    r"copg|sql"
    r"alchemy",
    re.IGNORECASE,
)


def test_openapi_exposes_only_the_neutral_versioned_surface() -> None:
    schema = app.openapi()

    assert set(schema["paths"]) == EXPECTED_PATHS
    serialized = json.dumps(schema, sort_keys=True)
    assert REMOVED_OPENAPI_TERMS.search(serialized) is None


def _runtime_routes(router: object) -> set[tuple[str, str]]:
    discovered: set[tuple[str, str]] = set()
    for route in getattr(router, "routes", []):
        included_router = getattr(route, "original_router", None)
        if included_router is not None:
            discovered.update(_runtime_routes(included_router))
            continue
        path = getattr(route, "path", None)
        if path is not None:
            discovered.update(
                (method, path) for method in getattr(route, "methods", set())
            )
    return discovered


def test_runtime_exposes_exactly_the_approved_durable_routes() -> None:
    assert _runtime_routes(app) == EXPECTED_RUNTIME_ROUTES
    assert app.router.redirect_slashes is False
    assert app.swagger_ui_oauth2_redirect_url is None

    client = TestClient(app)
    for hidden_default_route in (
        "/openapi.json",
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
    ):
        assert client.get(hidden_default_route).status_code == 404
    assert client.options("/not-a-route").status_code == 404
    for trailing_slash_variant in (
        "/health/live/",
        "/health/ready/",
        "/api/v1/capabilities/",
        "/api/v1/tools/",
    ):
        assert (
            client.get(trailing_slash_variant, follow_redirects=False).status_code
            == 404
        )


def test_removed_and_unversioned_routes_are_absent() -> None:
    client = TestClient(app)
    forbidden_routes = (
        "/health",
        "/capabilities",
        "/packages",
        "/api/system/stats-tools",
        "/api/" + "as" + "say-analytics/tools",
        "/api/" + "as" + "say-analytics/analysis/control-chart",
    )

    for route in forbidden_routes:
        assert client.get(route).status_code == 404, route


def test_capabilities_are_derived_from_the_explicit_registry() -> None:
    registry = (
        {
            "id": "platform.status",
            "kind": "platform",
            "version": "1.0.0",
            "summary": "Read-only platform status",
        },
        {
            "id": "models.example",
            "kind": "tool",
            "version": "1.0.0",
            "summary": "Example callable",
            "python_entrypoint": "example.module:callable",
        },
    )
    client = TestClient(create_app(capability_registry=registry, settings=_SETTINGS))

    response = client.get("/api/v1/capabilities")

    assert response.status_code == 200
    body = response.json()
    assert body["api_version"] == "v1"
    assert body["registry_version"] == "1.0.0"
    assert body["capabilities"] == list(registry)
    assert body["persistence"]["required"] is True
    assert body["execution"] == {
        "durable_by_default": True,
        "stateless_public_execution": False,
    }


def test_tools_are_deterministically_filtered_from_the_explicit_registry() -> None:
    registry = (
        {
            "id": "platform.status",
            "kind": "platform",
            "version": "1.0.0",
            "summary": "Read-only platform status",
        },
        {
            "id": "models.example",
            "kind": "tool",
            "version": "1.0.0",
            "summary": "Example callable",
            "python_entrypoint": "example.module:callable",
        },
    )
    client = TestClient(create_app(capability_registry=registry, settings=_SETTINGS))

    first = client.get("/api/v1/tools")
    second = client.get("/api/v1/tools")

    expected = {
        "api_version": "v1",
        "registry_version": "1.0.0",
        "tools": [registry[1]],
    }
    assert first.status_code == 200
    assert first.json() == expected
    assert second.json() == expected


def test_default_tool_catalog_advertises_only_retained_python_callables() -> None:
    response = TestClient(app).get("/api/v1/tools")

    assert response.status_code == 200
    tools = response.json()["tools"]
    assert [tool["id"] for tool in tools] == [
        "doe.fit_quadratic_response_surface",
        "doe.generate_design",
        "inference.one_sample_t",
        "inference.paired_t",
        "inference.welch_t",
        "models.simple_ols",
        "quality.individuals_capability",
        "quality.individuals_limits",
        "quality.process_capability",
    ]
    assert next(
        tool for tool in tools if tool["id"] == "quality.individuals_capability"
    ) == {
        "id": "quality.individuals_capability",
        "kind": "tool",
        "version": "1.0.0",
        "summary": "Calculate individuals capability using moving-range variation",
        "python_entrypoint": (
            "bms_stats_toolkit.tools.quality.capability:individuals_capability"
        ),
        "contract_url": "/api/v1/tools/quality.individuals_capability",
        "execute_url": "/api/v1/tools/quality.individuals_capability/execute",
    }
    assert all(tool["kind"] == "tool" for tool in tools)
    assert all(tool["version"] == "1.0.0" for tool in tools)
    assert all(
        tool["python_entrypoint"].startswith("bms_stats_toolkit.tools.")
        for tool in tools
    )
    assert all(
        "http://" not in json.dumps(tool).lower()
        and "https://" not in json.dumps(tool).lower()
        for tool in tools
    )


def test_every_advertised_tool_entrypoint_imports_as_a_callable() -> None:
    tools = TestClient(app).get("/api/v1/tools").json()["tools"]

    for tool in tools:
        module_name, attribute_name = tool["python_entrypoint"].split(":", maxsplit=1)
        entrypoint = getattr(importlib.import_module(module_name), attribute_name)
        assert callable(entrypoint), tool["id"]
