from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
import pytest

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings


_TEST_ROOT = TemporaryDirectory(prefix="bms-stats-agent-api-")
_test_path = Path(_TEST_ROOT.name)
app = create_app(
    settings=Settings.from_root(
        _test_path / "state", backup_root=_test_path / "backups"
    )
)
client = TestClient(app)
EXPECTED_TOOL_IDS = (
    "doe.fit_quadratic_response_surface",
    "doe.generate_design",
    "inference.one_sample_t",
    "inference.paired_t",
    "inference.welch_t",
    "models.simple_ols",
    "quality.individuals_capability",
    "quality.individuals_limits",
    "quality.process_capability",
)


def test_tool_catalog_advertises_agent_discovery_and_execution_urls() -> None:
    tools = client.get("/api/v1/tools").json()["tools"]

    assert [tool["id"] for tool in tools] == list(EXPECTED_TOOL_IDS)
    for tool in tools:
        tool_id = tool["id"]
        assert tool["contract_url"] == f"/api/v1/tools/{tool_id}"
        assert tool["execute_url"] == f"/api/v1/tools/{tool_id}/execute"


def test_each_tool_has_a_machine_readable_contract_and_executable_example() -> None:
    for tool_id in EXPECTED_TOOL_IDS:
        detail = client.get(f"/api/v1/tools/{tool_id}")
        assert detail.status_code == 200, tool_id
        payload = detail.json()
        assert payload["tool"]["id"] == tool_id
        assert payload["execute_url"] == f"/api/v1/tools/{tool_id}/execute"
        assert payload["request_schema"]["type"] == "object"
        assert payload["request_schema"]["additionalProperties"] is False
        assert isinstance(payload["example_request"], dict)

        executed = client.post(payload["execute_url"], json=payload["example_request"])
        assert executed.status_code == 200, (tool_id, executed.text)
        result = executed.json()
        assert result["api_version"] == "v1"
        assert result["tool_id"] == tool_id
        assert result["tool_version"] == "1.0.0"
        assert result["result"]["method_version"] == "1.0.0"


def test_agent_can_execute_one_sample_t_with_plain_json() -> None:
    response = client.post(
        "/api/v1/tools/inference.one_sample_t/execute",
        json={"values": [9, 10, 11, 12], "population_mean": 10, "alpha": 0.05},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["result"]["method"] == "scipy_one_sample_t"
    assert payload["result"]["sample_sizes"] == [4]
    assert payload["result"]["estimates"] == {
        "sample_mean": 10.5,
        "population_mean": 10.0,
    }


def test_execution_rejects_nonfinite_model_metrics() -> None:
    response = client.post(
        "/api/v1/tools/doe.fit_quadratic_response_surface/execute",
        json={
            "design_rows": [
                {"A": -1, "B": -1},
                {"A": -1, "B": 1},
                {"A": 1, "B": -1},
                {"A": 1, "B": 1},
                {"A": 0, "B": 0},
                {"A": 1, "B": 0},
                {"A": 0, "B": 1},
            ],
            "response": [5, 5, 5, 5, 5, 5, 5],
        },
    )

    assert response.status_code == 422
    assert "non-finite scientific output" in response.json()["detail"]


def test_deeply_nested_json_returns_actionable_422() -> None:
    depth = 10_000
    body = b'{"x":' + b"[" * depth + b"0" + b"]" * depth + b"}"
    response = TestClient(app, raise_server_exceptions=False).post(
        "/api/v1/tools/inference.one_sample_t/execute",
        content=body,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    assert "nesting is too deep" in response.json()["detail"]


def test_finite_extreme_inputs_cannot_return_null_scientific_metrics() -> None:
    response = client.post(
        "/api/v1/tools/quality.individuals_limits/execute",
        json={"values": [-1e308, 1e308]},
    )

    assert response.status_code == 422
    assert "non-finite scientific output" in response.json()["detail"]


def test_intentionally_undefined_capability_indices_remain_explicit() -> None:
    response = client.post(
        "/api/v1/tools/quality.process_capability/execute",
        json={
            "values": [10, 10, 10],
            "lower_specification": 9,
            "upper_specification": 11,
        },
    )

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["cp"] is None
    assert result["cpk"] is None
    assert "zero_variation_indices_undefined" in result["warnings"]


def test_execution_rejects_request_body_larger_than_one_mibibyte() -> None:
    response = client.post(
        "/api/v1/tools/inference.one_sample_t/execute",
        content=b" " * (1024 * 1024 + 1),
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413
    assert "1048576 bytes" in response.json()["detail"]


def test_execution_rejects_oversized_vectors_before_computation() -> None:
    response = client.post(
        "/api/v1/tools/quality.individuals_limits/execute",
        json={"values": [1.0] * 10_001},
    )

    assert response.status_code == 422
    assert "at most 10000 items" in response.json()["detail"]


def test_response_surface_rejects_more_than_eight_factors() -> None:
    row = {f"X{index}": 0.0 for index in range(9)}
    response = client.post(
        "/api/v1/tools/doe.fit_quadratic_response_surface/execute",
        json={"design_rows": [row, row], "response": [1.0, 2.0]},
    )

    assert response.status_code == 422
    assert "at most 8 factors" in response.json()["detail"]


def test_response_surface_accepts_exactly_five_thousand_rows() -> None:
    x_values = [index / 1000 - 2.5 for index in range(5_000)]
    response = client.post(
        "/api/v1/tools/doe.fit_quadratic_response_surface/execute",
        json={
            "design_rows": [{"A": value} for value in x_values],
            "response": [1 + 2 * value + 3 * value * value for value in x_values],
        },
    )

    assert response.status_code == 200
    assert response.json()["result"]["r_squared"] == pytest.approx(1.0)


def test_response_surface_rejects_five_thousand_and_one_rows() -> None:
    response = client.post(
        "/api/v1/tools/doe.fit_quadratic_response_surface/execute",
        json={
            "design_rows": [{"A": 0.0}] * 5_001,
            "response": [1.0] * 5_001,
        },
    )

    assert response.status_code == 422
    assert "at most 5000 items" in response.json()["detail"]


def test_numeric_overflow_returns_actionable_422() -> None:
    non_raising_client = TestClient(app, raise_server_exceptions=False)
    response = non_raising_client.post(
        "/api/v1/tools/inference.one_sample_t/execute",
        json={"values": [1, 2], "population_mean": 10**4000},
    )

    assert response.status_code == 422
    assert "supported finite float range" in response.json()["detail"]


def test_ols_contract_requires_the_three_values_enforced_by_the_kernel() -> None:
    detail = client.get("/api/v1/tools/models.simple_ols").json()

    assert detail["request_schema"]["properties"]["x_values"]["minItems"] == 3
    assert detail["request_schema"]["properties"]["y_values"]["minItems"] == 3
    assert detail["request_schema"]["properties"]["x_values"]["maxItems"] == 10_000


@pytest.mark.parametrize(
    ("path", "body", "expected_detail"),
    (
        (
            "/api/v1/tools/inference.one_sample_t/execute",
            {"values": [10, 10], "population_mean": 10},
            "t-test is undefined for zero-variance data",
        ),
        (
            "/api/v1/tools/inference.one_sample_t/execute",
            {"values": [9, 10, 11], "population_mean": 10, "unexpected": True},
            "unexpected",
        ),
    ),
)
def test_invalid_agent_requests_return_actionable_422(
    path: str, body: dict[str, object], expected_detail: str
) -> None:
    response = client.post(path, json=body)

    assert response.status_code == 422
    assert expected_detail in response.json()["detail"]


def test_unknown_or_non_tool_ids_are_not_executable() -> None:
    assert client.get("/api/v1/tools/not.registered").status_code == 404
    assert (
        client.post("/api/v1/tools/not.registered/execute", json={}).status_code == 404
    )
    assert client.get("/api/v1/tools/platform.status").status_code == 404
    assert (
        client.post("/api/v1/tools/platform.status/execute", json={}).status_code == 404
    )
