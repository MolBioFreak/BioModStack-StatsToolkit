"""Unit, contract, and durable execution tests for descriptive.summary and descriptive.hierarchical_summary."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
import statistics
from typing import Any

from fastapi.testclient import TestClient
import numpy as np
import pytest

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.execution import execute_tool
from bms_stats_toolkit.tools.descriptive.summary import descriptive_summary


def _reference_cm_sample_variance(values: Sequence[float]) -> float | None:
    return statistics.variance(values) if len(values) >= 2 else None


def _reference_cm_hierarchical(
    values: Mapping[tuple[str, str], float],
    expected: Mapping[str, Sequence[str]],
) -> dict[str, Any] | None:
    """Reference copy of BMS conformational_mapping/analysis.py _hierarchical."""
    strata: dict[str, dict[str, Any]] = {}
    stratum_means: list[float] = []
    valid_count = 0
    for outer, expected_inner in expected.items():
        valid = [
            values[(outer, inner)]
            for inner in expected_inner
            if (outer, inner) in values
        ]
        valid_count += len(valid)
        if valid:
            mean = sum(valid) / len(valid)
            stratum_means.append(mean)
            strata[outer] = {
                "expected_inner": list(expected_inner),
                "valid_inner": [
                    inner for inner in expected_inner if (outer, inner) in values
                ],
                "mean": mean,
                "variance": _reference_cm_sample_variance(valid),
                "range": [min(valid), max(valid)],
                "median": statistics.median(valid),
            }
        else:
            strata[outer] = {
                "expected_inner": list(expected_inner),
                "valid_inner": [],
                "mean": None,
                "variance": None,
                "range": None,
                "median": None,
            }
    if not stratum_means:
        return None
    expected_count = sum(len(value) for value in expected.values())
    sorted_means = sorted(stratum_means)
    q1, q3 = (
        (
            statistics.quantiles(sorted_means, n=4, method="inclusive")[0],
            statistics.quantiles(sorted_means, n=4, method="inclusive")[2],
        )
        if len(sorted_means) >= 2
        else (sorted_means[0], sorted_means[0])
    )
    return {
        "mean": sum(stratum_means) / len(stratum_means),
        "strata": strata,
        "outer_support_fraction": len(stratum_means) / len(expected),
        "coordinate_support_fraction": valid_count / expected_count,
        "valid_coordinate_count": valid_count,
        "expected_coordinate_count": expected_count,
        "between_variance": _reference_cm_sample_variance(stratum_means),
        "between_range": [min(stratum_means), max(stratum_means)],
        "stratum_mean_median": statistics.median(stratum_means),
        "stratum_mean_iqr": q3 - q1,
    }


def _reference_cm_hierarchical_fraction(
    values: Mapping[tuple[str, str], bool],
    expected: Mapping[str, Sequence[str]],
) -> dict[str, Any] | None:
    numeric = {key: 1.0 if value else 0.0 for key, value in values.items()}
    return _reference_cm_hierarchical(numeric, expected)


def _client(tmp_path: Path) -> TestClient:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    return TestClient(create_app(settings=settings))


def test_descriptive_summary_matches_numpy_reference_to_1e_12() -> None:
    vals = [1.25, 2.5, 3.0, 4.75, 5.5, 8.0, 12.25]
    res = execute_tool(
        "descriptive.summary",
        {
            "columns": {
                "metric_a": [1.25, None, 2.5, 3.0, 4.75, 5.5, 8.0, 12.25],
                "single": [42.0],
                "constant": [7.0, 7.0, 7.0, 7.0],
                "empty": [None, None],
                "truly_empty": [],
            },
            "histogram_bins": 4,
            "shared_bins": False,
        },
    )
    assert res["method_version"] == "1.0.0"
    assert res["sd_convention"] == "sample_ddof_1"
    assert res["quantile_method"] == "type_7_linear"

    arr = np.asarray(vals, dtype=np.float64)
    q1, med, q3 = np.quantile(arr, [0.25, 0.5, 0.75], method="linear")
    col_a = res["columns"]["metric_a"]
    assert col_a["count"] == 7
    assert col_a["total_count"] == 8
    assert col_a["missing_count"] == 1
    assert col_a["non_finite_count"] == 0
    assert col_a["mean"] == pytest.approx(float(np.mean(arr)), abs=1e-12)
    assert col_a["std"] == pytest.approx(float(np.std(arr, ddof=1)), abs=1e-12)
    assert col_a["variance"] == pytest.approx(float(np.var(arr, ddof=1)), abs=1e-12)
    assert col_a["min"] == pytest.approx(float(np.min(arr)), abs=1e-12)
    assert col_a["max"] == pytest.approx(float(np.max(arr)), abs=1e-12)
    assert col_a["q1"] == pytest.approx(float(q1), abs=1e-12)
    assert col_a["median"] == pytest.approx(float(med), abs=1e-12)
    assert col_a["q3"] == pytest.approx(float(q3), abs=1e-12)
    assert col_a["iqr"] == pytest.approx(float(q3 - q1), abs=1e-12)
    assert col_a["histogram"]["bins"] == 4
    assert sum(col_a["histogram"]["counts"]) == 7
    assert len(col_a["histogram"]["edges"]) == 5

    single = res["columns"]["single"]
    assert single["count"] == 1
    assert single["std"] is None
    assert single["variance"] is None
    assert single["iqr"] == 0.0
    assert single["mean"] == 42.0

    const = res["columns"]["constant"]
    assert const["count"] == 4
    assert const["std"] == 0.0
    assert const["variance"] == 0.0
    assert const["iqr"] == 0.0
    assert sum(const["histogram"]["counts"]) == 4

    for empty_key in ("empty", "truly_empty"):
        col_e = res["columns"][empty_key]
        assert col_e["count"] == 0
        assert col_e["mean"] is None
        assert col_e["std"] is None
        assert col_e["histogram"] is None


def test_descriptive_summary_shared_bins_and_explicit_range_and_nonfinite_python() -> (
    None
):
    res = execute_tool(
        "descriptive.summary",
        {
            "columns": {"a": [1.0, 2.0, 3.0], "b": [4.0, 5.0, 6.0]},
            "histogram_bins": 5,
            "shared_bins": True,
        },
    )
    assert res["shared_edges"] is not None
    assert res["columns"]["a"]["histogram"]["edges"] == res["shared_edges"]
    assert res["columns"]["b"]["histogram"]["edges"] == res["shared_edges"]

    ranged = execute_tool(
        "descriptive.summary",
        {
            "columns": {"a": [1.0, 2.0, 3.0]},
            "histogram_bins": 4,
            "histogram_range": [0.0, 4.0],
        },
    )
    assert ranged["columns"]["a"]["histogram"]["edges"] == [0.0, 1.0, 2.0, 3.0, 4.0]

    direct = descriptive_summary({"x": [1.0, float("nan"), float("inf"), None, 3.0]})
    assert direct.columns["x"]["count"] == 2
    assert direct.columns["x"]["missing_count"] == 1
    assert direct.columns["x"]["non_finite_count"] == 2


def test_descriptive_summary_100k_vector_and_durable_run(tmp_path: Path) -> None:
    # C01 + C02: 100,000-value column succeeds via execute AND durable /api/v1/runs
    values_100k = [round((i % 997) * 0.1234, 4) for i in range(100_000)]
    arr = np.asarray(values_100k, dtype=np.float64)
    with _client(tmp_path) as client:
        ws = client.post("/api/v1/workspaces", json={"name": "Descriptive Test"}).json()
        workspace_id = ws["workspace_id"]

        run_resp = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": workspace_id,
                "tool_id": "descriptive.summary",
                "inputs": {
                    "columns": {"frustra_all": values_100k},
                    "histogram_bins": 20,
                },
            },
        )
        assert run_resp.status_code == 200, run_resp.text
        run = run_resp.json()
        assert run["status"] == "completed"
        col = run["result"]["columns"]["frustra_all"]
        assert col["count"] == 100_000
        assert col["mean"] == pytest.approx(float(np.mean(arr)), abs=1e-12)
        assert col["std"] == pytest.approx(float(np.std(arr, ddof=1)), abs=1e-12)
        assert sum(col["histogram"]["counts"]) == 100_000

        # GET persisted run outputs must return 200 and identical result
        fetched = client.get(f"/api/v1/runs/{run['run_id']}")
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["result"] == run["result"]

        # Artifacts, outputs, and events endpoints succeed
        assert client.get(f"/api/v1/runs/{run['run_id']}/artifacts").status_code == 200
        assert (
            client.get(f"/api/v1/runs/{run['run_id']}/outputs/keys").status_code == 200
        )
        assert client.get(f"/api/v1/runs/{run['run_id']}/events").status_code == 200

        # >100,000 items rejected with 422
        oversized = client.post(
            "/api/v1/tools/descriptive.summary/execute",
            json={"columns": {"too_big": [1.0] * 100_001}},
        )
        assert oversized.status_code == 422
        assert "100000" in oversized.json()["detail"]

        # Boolean inside column rejected
        bad_bool = client.post(
            "/api/v1/tools/descriptive.summary/execute",
            json={"columns": {"bad": [1.0, True]}},
        )
        assert bad_bool.status_code == 422


def test_hierarchical_summary_reproduces_cm_reference_to_1e_9(tmp_path: Path) -> None:
    # C03: exact equivalence to CM _hierarchical and _hierarchical_fraction
    expected = {
        "conformer_1": ["seed_1", "seed_2", "seed_3", "seed_4"],
        "conformer_2": ["seed_1", "seed_2", "seed_3"],
        "conformer_3": ["seed_1", "seed_2"],
        "conformer_4": ["seed_1", "seed_2"],
    }
    raw_pairs = {
        ("conformer_1", "seed_1"): 0.82,
        ("conformer_1", "seed_2"): 0.91,
        ("conformer_1", "seed_3"): 0.77,
        ("conformer_2", "seed_1"): 1.45,
        ("conformer_2", "seed_3"): 1.60,
        ("conformer_4", "seed_2"): 0.50,
    }
    ref = _reference_cm_hierarchical(raw_pairs, expected)
    assert ref is not None

    nested_values: dict[str, dict[str, float]] = {}
    for (outer, inner), val in raw_pairs.items():
        nested_values.setdefault(outer, {})[inner] = val

    got = execute_tool(
        "descriptive.hierarchical_summary",
        {"expected": expected, "values": nested_values, "value_mode": "numeric"},
    )
    assert got["has_valid_data"] is True
    assert got["mean"] == pytest.approx(ref["mean"], abs=1e-12)
    assert got["outer_support_fraction"] == pytest.approx(
        ref["outer_support_fraction"], abs=1e-12
    )
    assert got["coordinate_support_fraction"] == pytest.approx(
        ref["coordinate_support_fraction"], abs=1e-12
    )
    assert got["valid_coordinate_count"] == ref["valid_coordinate_count"]
    assert got["expected_coordinate_count"] == ref["expected_coordinate_count"]
    assert got["between_variance"] == pytest.approx(ref["between_variance"], abs=1e-12)
    assert got["between_range"] == pytest.approx(ref["between_range"], abs=1e-12)
    assert got["stratum_mean_median"] == pytest.approx(
        ref["stratum_mean_median"], abs=1e-12
    )
    assert got["stratum_mean_iqr"] == pytest.approx(ref["stratum_mean_iqr"], abs=1e-12)

    for outer, ref_stratum in ref["strata"].items():
        got_stratum = got["strata"][outer]
        assert got_stratum["expected_inner"] == ref_stratum["expected_inner"]
        assert got_stratum["valid_inner"] == ref_stratum["valid_inner"]
        if ref_stratum["mean"] is None:
            assert got_stratum["mean"] is None
            assert got_stratum["variance"] is None
            assert got_stratum["range"] is None
            assert got_stratum["median"] is None
        else:
            assert got_stratum["mean"] == pytest.approx(ref_stratum["mean"], abs=1e-12)
            if ref_stratum["variance"] is None:
                assert got_stratum["variance"] is None
            else:
                assert got_stratum["variance"] == pytest.approx(
                    ref_stratum["variance"], abs=1e-12
                )
            assert got_stratum["range"] == pytest.approx(
                ref_stratum["range"], abs=1e-12
            )
            assert got_stratum["median"] == pytest.approx(
                ref_stratum["median"], abs=1e-12
            )

    # Boolean fraction equivalence
    bool_pairs = {
        ("conformer_1", "seed_1"): True,
        ("conformer_1", "seed_2"): False,
        ("conformer_1", "seed_3"): True,
        ("conformer_2", "seed_1"): False,
        ("conformer_2", "seed_2"): False,
        ("conformer_4", "seed_1"): True,
    }
    ref_frac = _reference_cm_hierarchical_fraction(bool_pairs, expected)
    assert ref_frac is not None
    nested_flags: dict[str, dict[str, bool]] = {}
    for (outer, inner), flag in bool_pairs.items():
        nested_flags.setdefault(outer, {})[inner] = flag

    got_frac = execute_tool(
        "descriptive.hierarchical_summary",
        {
            "expected": expected,
            "values": nested_flags,
            "value_mode": "boolean_fraction",
        },
    )
    assert got_frac["mean"] == pytest.approx(ref_frac["mean"], abs=1e-12)
    assert got_frac["between_variance"] == pytest.approx(
        ref_frac["between_variance"], abs=1e-12
    )
    assert got_frac["stratum_mean_iqr"] == pytest.approx(
        ref_frac["stratum_mean_iqr"], abs=1e-12
    )

    # Empty / all-missing grid returns has_valid_data=False cleanly
    empty_res = execute_tool(
        "descriptive.hierarchical_summary",
        {"expected": expected, "values": {}, "value_mode": "numeric"},
    )
    assert empty_res["has_valid_data"] is False
    assert empty_res["mean"] is None
    assert empty_res["valid_coordinate_count"] == 0

    # Batched series mode + durable run round-trip
    with _client(tmp_path) as client:
        ws = client.post("/api/v1/workspaces", json={"name": "CM Test"}).json()
        batch_resp = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": ws["workspace_id"],
                "tool_id": "descriptive.hierarchical_summary",
                "inputs": {
                    "expected": expected,
                    "series": {
                        "item_1": nested_values,
                        "item_empty": {},
                    },
                    "value_mode": "numeric",
                },
            },
        )
        assert batch_resp.status_code == 200, batch_resp.text
        batch_run = batch_resp.json()
        assert batch_run["status"] == "completed"
        assert batch_run["result"]["series_results"]["item_1"]["mean"] == pytest.approx(
            ref["mean"], abs=1e-12
        )
        assert (
            batch_run["result"]["series_results"]["item_empty"]["has_valid_data"]
            is False
        )
        fetched = client.get(f"/api/v1/runs/{batch_run['run_id']}")
        assert fetched.status_code == 200
        assert fetched.json()["result"] == batch_run["result"]


def test_hierarchical_summary_rejects_invalid_inputs() -> None:
    expected = {"a": ["x", "y"]}
    with pytest.raises(ValueError, match="exactly one of values or series"):
        execute_tool("descriptive.hierarchical_summary", {"expected": expected})
    with pytest.raises(ValueError, match="exactly one of values or series"):
        execute_tool(
            "descriptive.hierarchical_summary",
            {"expected": expected, "values": {}, "series": {"s1": {}}},
        )
    with pytest.raises(ValueError, match="finite number or null"):
        execute_tool(
            "descriptive.hierarchical_summary",
            {
                "expected": expected,
                "values": {"a": {"x": True}},
                "value_mode": "numeric",
            },
        )
    with pytest.raises(ValueError, match="boolean or 0/1"):
        execute_tool(
            "descriptive.hierarchical_summary",
            {
                "expected": expected,
                "values": {"a": {"x": 2.5}},
                "value_mode": "boolean_fraction",
            },
        )
