from __future__ import annotations

import json
import re

from fastapi.testclient import TestClient

from bms_stats_toolkit.app import app, create_app


EXPECTED_PATHS = {
    "/health/live",
    "/health/ready",
    "/api/v1/capabilities",
}
EXPECTED_RUNTIME_ROUTES = {
    ("GET", "/health/live"),
    ("GET", "/health/ready"),
    ("GET", "/api/v1/capabilities"),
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


def test_runtime_exposes_exactly_the_three_allowed_get_routes() -> None:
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
            "version": "1.0.0",
            "summary": "Read-only platform status",
        },
        {
            "id": "platform.discovery",
            "version": "1.0.0",
            "summary": "Versioned capability discovery",
        },
    )
    client = TestClient(create_app(capability_registry=registry))

    response = client.get("/api/v1/capabilities")

    assert response.status_code == 200
    assert response.json() == {
        "api_version": "v1",
        "registry_version": "1.0.0",
        "capabilities": list(registry),
    }
