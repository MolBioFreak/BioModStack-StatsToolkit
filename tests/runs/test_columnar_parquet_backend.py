"""Tests for columnar Parquet/Arrow execution, zero-copy local Parquet, and visualization fields."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.execution import execute_tool, validate_tool_request
from bms_stats_toolkit.services.container import ServiceContainer
from bms_stats_toolkit.tools.inference.distributions import distribution_comparison
from bms_stats_toolkit.tools.multivariate.ordination import pca
from bms_stats_toolkit.tools.ranking.screening import pareto_front


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _make_large_table(n_rows: int = 150_000, seed: int = 42) -> pa.Table:
    rng = np.random.default_rng(seed)
    f1 = rng.normal(loc=10.0, scale=2.0, size=n_rows)
    f2 = 0.85 * f1 + rng.normal(loc=0.0, scale=0.8, size=n_rows)
    f3 = rng.normal(loc=5.0, scale=1.5, size=n_rows)
    f4 = -0.6 * f1 + 0.4 * f3 + rng.normal(loc=0.0, scale=0.5, size=n_rows)
    sample_b = rng.normal(loc=11.5, scale=2.2, size=n_rows)
    logits = 0.9 * (f1 - 10.0) - 0.5 * (f3 - 5.0)
    probs = 1.0 / (1.0 + np.exp(-np.clip(logits, -30.0, 30.0)))
    labels = (rng.random(n_rows) < probs).astype(np.int64)
    scores = np.clip(probs + rng.normal(0.0, 0.12, size=n_rows), 0.0, 1.0)
    # Stationary noisy series for convergence diagnostics
    ts_vals = np.sin(np.linspace(0.0, 20.0 * np.pi, n_rows)) * 0.2 + rng.normal(
        0.0, 1.0, size=n_rows
    )
    ts_times = np.arange(n_rows, dtype=np.float64) * 0.1
    return pa.table(
        {
            "f1": pa.array(f1, type=pa.float64()),
            "f2": pa.array(f2, type=pa.float64()),
            "f3": pa.array(f3, type=pa.float64()),
            "f4": pa.array(f4, type=pa.float64()),
            "sample_b": pa.array(sample_b, type=pa.float64()),
            "y_bin": pa.array(labels, type=pa.int64()),
            "score": pa.array(scores, type=pa.float64()),
            "series": pa.array(ts_vals, type=pa.float64()),
            "time_ns": pa.array(ts_times, type=pa.float64()),
        }
    )


def _col_map(dataset_payload: dict[str, Any]) -> dict[str, str]:
    return {
        str(col["display_name"]): str(col["column_id"])
        for col in dataset_payload["columns"]
        if col["source_name"] != "row_locator"
    }


def test_multipart_200k_parquet_and_150k_csv_streaming_import(tmp_path: Path) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    app = create_app(settings=settings)

    # 200,000-row Parquet upload
    n_pq = 200_000
    rng = np.random.default_rng(7)
    tbl = pa.table(
        {
            "x": pa.array(rng.normal(0.0, 1.0, size=n_pq), type=pa.float64()),
            "y": pa.array(rng.normal(5.0, 2.0, size=n_pq), type=pa.float64()),
        }
    )
    sink = pa.BufferOutputStream()
    pq.write_table(tbl, sink, compression="zstd")
    pq_bytes = sink.getvalue().to_pybytes()

    # 150,000-row CSV upload
    n_csv = 150_000
    csv_lines = ["a,b"] + [f"{i},{i * 0.5}" for i in range(n_csv)]
    csv_bytes = (chr(10).join(csv_lines) + chr(10)).encode("utf-8")

    with TestClient(app) as client:
        pq_resp = client.post(
            "/api/v1/datasets/import",
            data={"workspace_id": "ws_default", "name": "200k Parquet"},
            files={"file": ("big.parquet", pq_bytes, "application/octet-stream")},
        )
        assert pq_resp.status_code == 201, pq_resp.text
        pq_ds = pq_resp.json()
        assert pq_ds["shape"]["rows"] == n_pq
        pq_vid = pq_ds["dataset_version_id"]

        prev = client.get(
            f"/api/v1/datasets/{pq_vid}/preview", params={"offset": 1000, "limit": 5}
        )
        assert prev.status_code == 200
        assert len(prev.json()["rows"]) == 5

        prof = client.get(f"/api/v1/datasets/{pq_vid}/profile")
        assert prof.status_code == 200
        assert prof.json()["row_count"] == n_pq

        # Run descriptive.summary on the 200k multipart parquet dataset
        cols = _col_map(pq_ds)
        run_resp = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "descriptive.summary",
                "dataset_version_id": pq_vid,
                "variables": {"columns": [cols["x"], cols["y"]]},
                "parameters": {},
            },
        )
        assert run_resp.status_code == 200, run_resp.text
        res = run_resp.json()["result"]
        assert res["columns"]["x"]["count"] == n_pq
        assert res["columns"]["y"]["count"] == n_pq

        # Streaming 150k CSV import
        csv_resp = client.post(
            "/api/v1/datasets/import",
            data={"workspace_id": "ws_default", "name": "150k CSV"},
            files={"file": ("big.csv", csv_bytes, "text/csv")},
        )
        assert csv_resp.status_code == 201, csv_resp.text
        csv_ds = csv_resp.json()
        assert csv_ds["shape"]["rows"] == n_csv
        csv_prof = client.get(
            f"/api/v1/datasets/{csv_ds['dataset_version_id']}/profile"
        )
        assert csv_prof.status_code == 200
        assert csv_prof.json()["row_count"] == n_csv


def test_local_parquet_zero_copy_registration_and_security_guards(
    tmp_path: Path,
) -> None:
    allowed_dir = tmp_path / "allowed_data"
    outside_dir = tmp_path / "outside_data"
    allowed_dir.mkdir()
    outside_dir.mkdir()

    valid_pq = allowed_dir / "valid.parquet"
    tbl = pa.table({"v1": [1.0, 2.0, 3.0, 4.0], "v2": [10.0, 20.0, 30.0, 40.0]})
    pq.write_table(tbl, valid_pq, compression="zstd")
    valid_sha = _sha256_file(valid_pq)

    outside_pq = outside_dir / "secret.parquet"
    pq.write_table(tbl, outside_pq)
    outside_sha = _sha256_file(outside_pq)

    escaping_link = allowed_dir / "escape.parquet"
    escaping_link.symlink_to(outside_pq)

    not_parquet = allowed_dir / "notes.txt"
    not_parquet.write_text("hello")
    not_pq_sha = _sha256_file(not_parquet)

    # 1. Disabled by default (empty allowed_local_parquet_roots)
    disabled_settings = Settings.from_root(
        tmp_path / "state_disabled", backup_root=tmp_path / "bkp_disabled"
    )
    with TestClient(create_app(settings=disabled_settings)) as client:
        resp = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "blocked",
                "local_path": str(valid_pq),
                "expected_sha256": valid_sha,
            },
        )
        assert resp.status_code == 422

    # 2. Enabled with allowlisted root
    enabled_settings = Settings.from_root(
        tmp_path / "state_enabled",
        backup_root=tmp_path / "bkp_enabled",
        allowed_local_parquet_roots=(str(allowed_dir.resolve()),),
    )
    app = create_app(settings=enabled_settings)
    with TestClient(app) as client:
        # Reject outside root
        r_out = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "outside",
                "local_path": str(outside_pq),
                "expected_sha256": outside_sha,
            },
        )
        assert r_out.status_code == 422

        # Reject symlink escape
        r_sym = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "symlink",
                "local_path": str(escaping_link),
                "expected_sha256": outside_sha,
            },
        )
        assert r_sym.status_code == 422

        # Reject .. traversal outside root
        r_trav = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "traversal",
                "local_path": str(
                    allowed_dir / ".." / "outside_data" / "secret.parquet"
                ),
                "expected_sha256": outside_sha,
            },
        )
        assert r_trav.status_code == 422

        # Reject non-.parquet file
        r_ext = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "txt",
                "local_path": str(not_parquet),
                "expected_sha256": not_pq_sha,
            },
        )
        assert r_ext.status_code == 422

        # Reject checksum mismatch
        r_bad_sha = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "badsha",
                "local_path": str(valid_pq),
                "expected_sha256": "0" * 64,
            },
        )
        assert r_bad_sha.status_code == 422

        # Reject malformed sha256
        r_malformed_sha = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "malformed",
                "local_path": str(valid_pq),
                "expected_sha256": "not-hex",
            },
        )
        assert r_malformed_sha.status_code == 422

        # Reject mutually exclusive records + local_path
        r_both = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "both",
                "records": [{"a": 1}],
                "local_path": str(valid_pq),
                "expected_sha256": valid_sha,
            },
        )
        assert r_both.status_code == 422

        # Succeed on valid allowlisted local parquet
        r_ok = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "ZeroCopyValid",
                "local_path": str(valid_pq),
                "expected_sha256": valid_sha,
            },
        )
        assert r_ok.status_code == 201, r_ok.text
        ds = r_ok.json()
        assert ds["source"] == {"kind": "local_parquet", "sha256": valid_sha}
        assert ds["shape"]["rows"] == 4
        vid = ds["dataset_version_id"]

        # Zero-copy verification: no DuckDB dataset table registered
        assert app.state.services.analytics.registry_status()["datasets"] == 0

        # Preview (unsorted and sorted) & profile work directly on local Parquet
        p1 = client.get(
            f"/api/v1/datasets/{vid}/preview", params={"offset": 1, "limit": 2}
        )
        assert p1.status_code == 200
        assert [r["v1"] for r in p1.json()["rows"]] == [2.0, 3.0]

        p2 = client.get(
            f"/api/v1/datasets/{vid}/preview",
            params={
                "offset": 0,
                "limit": 2,
                "sort_column_id": _col_map(ds)["v1"],
                "descending": True,
            },
        )
        assert p2.status_code == 200
        assert [r["v1"] for r in p2.json()["rows"]] == [4.0, 3.0]

        prof = client.get(f"/api/v1/datasets/{vid}/profile")
        assert prof.status_code == 200
        assert prof.json()["row_count"] == 4


def test_all_seven_tools_and_logistic_on_150k_zero_copy_local_parquet(
    tmp_path: Path,
) -> None:
    allowed_dir = tmp_path / "parquet_root"
    allowed_dir.mkdir()
    pq_path = allowed_dir / "bench_150k.parquet"
    n_rows = 150_000
    pq.write_table(_make_large_table(n_rows=n_rows), pq_path, compression="zstd")
    sha = _sha256_file(pq_path)
    pq_size = pq_path.stat().st_size

    settings = Settings.from_root(
        tmp_path / "state",
        backup_root=tmp_path / "backups",
        allowed_local_parquet_roots=(str(allowed_dir.resolve()),),
    )
    app = create_app(settings=settings)

    with TestClient(app) as client:
        reg = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "NGS 150k",
                "local_path": str(pq_path),
                "expected_sha256": sha,
            },
        )
        assert reg.status_code == 201, reg.text
        ds = reg.json()
        vid = ds["dataset_version_id"]
        cols = _col_map(ds)
        assert ds["shape"]["rows"] == n_rows
        assert app.state.services.analytics.registry_status()["datasets"] == 0

        # Verify zero-copy: no artifact file on disk is even close to pq_size
        for art_file in settings.artifact_root.rglob("*"):
            if art_file.is_file():
                assert art_file.stat().st_size < min(65_536, pq_size)

        # Validate endpoint returns compact receipt without dumping 150k arrays
        val = client.post(
            "/api/v1/runs/validate",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "descriptive.summary",
                "dataset_version_id": vid,
                "variables": {"columns": [cols["f1"], cols["f2"]]},
                "parameters": {},
            },
        )
        assert val.status_code == 200, val.text
        val_json = val.json()
        assert val_json["valid"] is True
        assert "inputs" not in val_json["normalized_request"]
        assert len(json.dumps(val_json)) < 8_192

        # 1. descriptive.summary (150k rows)
        r_sum = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "descriptive.summary",
                "dataset_version_id": vid,
                "variables": {"columns": [cols["f1"], cols["f2"], cols["f3"]]},
                "parameters": {"histogram_bins": 20},
            },
        )
        assert r_sum.status_code == 200, r_sum.text
        sum_payload = r_sum.json()
        assert sum_payload["result"]["columns"]["f1"]["count"] == n_rows
        assert len(sum_payload["result"]["columns"]["f1"]["histogram"]["counts"]) >= 1

        # Verify compact persistence: request_normalized artifact is tiny and no DuckDB input table dumped
        run_row = app.state.services.metadata.get_run(sum_payload["run_id"])
        assert run_row is not None
        norm_art = app.state.services.metadata.get_artifact(
            run_row["normalized_request_artifact_id"]
        )
        assert norm_art is not None
        assert int(norm_art["size_bytes"]) < 4_096
        assert app.state.services.analytics.registry_status()["run_inputs"] == 0

        # 2. inference.correlation_matrix (150k rows)
        r_corr = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "inference.correlation_matrix",
                "dataset_version_id": vid,
                "variables": {"columns": [cols["f1"], cols["f2"], cols["f3"]]},
                "parameters": {"method": "pearson"},
            },
        )
        assert r_corr.status_code == 200, r_corr.text
        corr_res = r_corr.json()["result"]
        assert corr_res["n"] == n_rows
        assert corr_res["correlation_matrix"][0][1] > 0.8

        # 3. inference.distribution_comparison (150k rows, continuous + histograms)
        r_dist = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "inference.distribution_comparison",
                "dataset_version_id": vid,
                "variables": {"sample_a": [cols["f1"]], "sample_b": [cols["sample_b"]]},
                "parameters": {"mode": "continuous", "histogram_bins": 25},
            },
        )
        assert r_dist.status_code == 200, r_dist.text
        dist_res = r_dist.json()["result"]
        assert dist_res["mode"] == "continuous"
        assert dist_res["ks_statistic"] > 0.0
        assert dist_res["wasserstein_distance"] > 0.0
        assert dist_res["histogram_edges"] is not None
        assert dist_res["histogram_a"] is not None
        assert dist_res["histogram_b"] is not None
        assert len(dist_res["histogram_edges"]) == 26
        assert len(dist_res["histogram_a"]) == 25
        assert len(dist_res["histogram_b"]) == 25
        assert sum(dist_res["histogram_a"]) == n_rows
        assert sum(dist_res["histogram_b"]) == n_rows

        # 4. ranking.classification_metrics (150k rows, using y_true / y_score aliases)
        r_cls = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "ranking.classification_metrics",
                "dataset_version_id": vid,
                "variables": {"y_true": [cols["y_bin"]], "y_score": [cols["score"]]},
                "parameters": {},
            },
        )
        assert r_cls.status_code == 200, r_cls.text
        cls_res = r_cls.json()["result"]
        assert cls_res["n"] == n_rows
        assert cls_res["roc_auc"] > 0.8
        assert cls_res["pr_auc"] > 0.75
        assert 2 <= len(cls_res["roc_curve"]) <= 200
        assert 2 <= len(cls_res["pr_curve"]) <= 200
        assert set(cls_res["roc_curve"][0].keys()) == {"fpr", "tpr", "threshold"}
        assert set(cls_res["pr_curve"][0].keys()) == {
            "recall",
            "precision",
            "threshold",
        }

        # 5. ranking.pareto_front (2D on 150k rows via fast O(N log N) sweep)
        r_par = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "ranking.pareto_front",
                "dataset_version_id": vid,
                "variables": {"objectives": [cols["f1"], cols["f3"]]},
                "parameters": {
                    "objectives": [
                        {"key": "f1", "direction": "max", "weight": 1.0},
                        {"key": "f3", "direction": "min", "weight": 1.0},
                    ]
                },
            },
        )
        assert r_par.status_code == 200, r_par.text
        par_res = r_par.json()["result"]
        assert par_res["n_rows"] == n_rows
        assert par_res["pareto_count"] >= 1
        assert par_res["is_pareto_front"] == []
        assert par_res["plot_points"] is not None
        assert 1 <= len(par_res["plot_points"]) <= 500
        sample_pt = par_res["plot_points"][0]
        assert {"index", "f1", "f3", "is_pareto_front", "front_rank"} <= set(
            sample_pt.keys()
        )

        # Also test auto-synthesized objectives when parameters.objectives omitted
        r_par_auto = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "ranking.pareto_front",
                "dataset_version_id": vid,
                "variables": {"objectives": [cols["f1"], cols["f3"]]},
                "parameters": {},
            },
        )
        assert r_par_auto.status_code == 200, r_par_auto.text
        assert r_par_auto.json()["result"]["n_rows"] == n_rows

        # 6. timeseries.convergence_diagnostics (150k rows with times)
        r_ts = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "timeseries.convergence_diagnostics",
                "dataset_version_id": vid,
                "variables": {"values": [cols["series"]], "times": [cols["time_ns"]]},
                "parameters": {},
            },
        )
        assert r_ts.status_code == 200, r_ts.text
        ts_res = r_ts.json()["result"]
        assert ts_res["n"] == n_rows
        assert ts_res["effective_sample_size"] > 100.0
        assert len(ts_res["block_curve"]) >= 2

        # 7. multivariate.pca (150k rows x 4 features)
        r_pca = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "multivariate.pca",
                "dataset_version_id": vid,
                "variables": {
                    "matrix": [cols["f1"], cols["f2"], cols["f3"], cols["f4"]]
                },
                "parameters": {"n_components": 2, "standardize": True},
            },
        )
        assert r_pca.status_code == 200, r_pca.text
        pca_res = r_pca.json()["result"]
        assert pca_res["n_samples"] == n_rows
        assert pca_res["n_features"] == 4
        assert pca_res["feature_names"] == ["f1", "f2", "f3", "f4"]
        assert pca_res["scores"] == []
        assert pca_res["plot_scores"] is not None
        assert len(pca_res["plot_scores"]) == 1000
        assert len(pca_res["plot_scores"][0]) == 2

        # 8. models.logistic_regression (150k rows, using X / y aliases)
        r_log = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "models.logistic_regression",
                "dataset_version_id": vid,
                "variables": {"X": [cols["f1"], cols["f3"]], "y": [cols["y_bin"]]},
                "parameters": {},
            },
        )
        assert r_log.status_code == 200, r_log.text
        log_res = r_log.json()["result"]
        assert log_res["n"] == n_rows
        assert log_res["converged"] is True
        assert [c["name"] for c in log_res["coefficients"]] == ["intercept", "f1", "f3"]
        assert log_res["roc_auc"] > 0.8


def test_pareto_2d_fast_sweep_matches_quadratic_reference_with_ties_and_duplicates() -> (
    None
):
    rng = np.random.default_rng(12345)
    # Deliberately create coarse grid values to produce many ties and exact duplicates
    raw_a = rng.integers(-4, 5, size=180).astype(np.float64)
    raw_b = rng.integers(-4, 5, size=180).astype(np.float64)
    rows = [{"a": float(a), "b": float(b)} for a, b in zip(raw_a, raw_b, strict=True)]
    objectives = [
        {"key": "a", "direction": "max", "weight": 1.0},
        {"key": "b", "direction": "min", "weight": 2.0},
    ]

    # Run fast 2D path (both row-oriented and columnar dict)
    res_rows = pareto_front(rows, objectives)
    res_col = pareto_front({"a": raw_a, "b": raw_b}, objectives)
    assert res_rows.front_ranks == res_col.front_ranks
    assert res_rows.is_pareto_front == res_col.is_pareto_front
    assert res_rows.pareto_indices == res_col.pareto_indices
    assert res_rows.crowding_distances == pytest.approx(res_col.crowding_distances)
    assert res_rows.desirability_scores == pytest.approx(res_col.desirability_scores)

    # Reference O(N^2) non-dominated sorting in maximizing space
    n = len(rows)
    m = np.column_stack([raw_a, -raw_b])
    dominated_by_count = np.zeros(n, dtype=int)
    dominates: list[list[int]] = [[] for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            if np.all(m[i] >= m[j]) and np.any(m[i] > m[j]):
                dominates[i].append(j)
                dominated_by_count[j] += 1
    expected_ranks = [0] * n
    front = [i for i in range(n) if dominated_by_count[i] == 0]
    rank = 1
    while front:
        nxt: list[int] = []
        for idx in front:
            expected_ranks[idx] = rank
            for j in dominates[idx]:
                dominated_by_count[j] -= 1
                if dominated_by_count[j] == 0:
                    nxt.append(j)
        front = nxt
        rank += 1

    assert res_rows.front_ranks == expected_ranks
    assert res_rows.is_pareto_front == [r == 1 for r in expected_ranks]
    assert res_rows.pareto_indices == [
        i for i, r in enumerate(expected_ranks) if r == 1
    ]
    assert res_rows.plot_points is not None
    assert len(res_rows.plot_points) == n


def test_additive_visualization_fields_backward_compatibility() -> None:
    # 1. distribution_comparison discrete mode keeps histogram fields None
    disc = distribution_comparison(
        mode="discrete", counts_a=[10, 20, 30], counts_b=[15, 25, 20]
    )
    assert disc.histogram_edges is None
    assert disc.histogram_a is None
    assert disc.histogram_b is None

    # 2. PCA small (<= 1000): full scores, plot_scores None
    rng = np.random.default_rng(99)
    small_x = rng.normal(size=(40, 3))
    small_pca = pca(small_x, n_components=2)
    assert len(small_pca.scores) == 40
    assert small_pca.plot_scores is None

    # 3. PCA medium (1000 < n <= 5000): BOTH full scores AND plot_scores (1000 pts)
    med_x = rng.normal(size=(1500, 3))
    med_pca = pca(med_x, n_components=2)
    assert len(med_pca.scores) == 1500
    assert med_pca.plot_scores is not None
    assert len(med_pca.plot_scores) == 1000

    # 4. PCA 1-component edge case with n > 1000
    one_comp = pca(med_x, n_components=1)
    assert one_comp.plot_scores is not None
    assert len(one_comp.plot_scores) == 1000
    assert len(one_comp.plot_scores[0]) == 1


def test_columnar_resolution_display_name_collision_fallback(tmp_path: Path) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    services = ServiceContainer.build(settings)
    try:
        ds = services.datasets.import_inline(
            workspace_id="ws_default",
            name="Collision",
            records=[{"a": 1.0, "b": 2.0}, {"a": 3.0, "b": 4.0}],
        )
        vid = ds["dataset_version_id"]
        col_a = next(c["column_id"] for c in ds["columns"] if c["source_name"] == "a")
        col_b = next(c["column_id"] for c in ds["columns"] if c["source_name"] == "b")
        # Rename b display_name to 'a' directly in metadata to simulate display-name collision
        with services.metadata._connect() as conn:
            conn.execute(
                "UPDATE columns SET display_name = 'a' WHERE dataset_version_id = ? AND column_id = ?",
                (vid, col_b),
            )
        resolved = services.datasets.resolve_variables_columnar(
            vid, {"columns": [col_a, col_b]}, tool_id="descriptive.summary"
        )
        # Colliding display_name falls back to immutable column_id
        assert set(resolved["columns"].keys()) == {col_a, col_b}
        assert isinstance(resolved["columns"][col_a], np.ndarray)
    finally:
        services.close()


def test_vectorized_validation_and_quadratic_complexity_guards() -> None:
    # Valid NumPy and PyArrow arrays pass vectorized validation
    arr = np.linspace(1.0, 100.0, 500, dtype=np.float64)
    validate_tool_request(
        "inference.one_sample_t",
        {"values": arr, "population_mean": 50.0},
        is_columnar=True,
    )
    validate_tool_request(
        "inference.one_sample_t",
        {"values": pa.array(arr), "population_mean": 50.0},
        is_columnar=True,
    )

    # NaN, Inf, bool, and null rejected cleanly
    with pytest.raises(ValueError, match="finite"):
        validate_tool_request(
            "inference.one_sample_t",
            {"values": np.array([1.0, np.nan, 3.0]), "population_mean": 1.0},
            is_columnar=True,
        )
    with pytest.raises(ValueError, match="finite"):
        validate_tool_request(
            "inference.one_sample_t",
            {"values": pa.array([1.0, float("inf"), 3.0]), "population_mean": 1.0},
            is_columnar=True,
        )
    with pytest.raises(ValueError, match="number"):
        validate_tool_request(
            "inference.one_sample_t",
            {"values": np.array([True, False, True]), "population_mean": 0.5},
            is_columnar=True,
        )
    with pytest.raises(ValueError, match="null"):
        validate_tool_request(
            "inference.one_sample_t",
            {
                "values": pa.array([1.0, None, 3.0], type=pa.float64()),
                "population_mean": 1.0,
            },
            is_columnar=True,
        )

    # Inline JSON (is_columnar=False) still enforces 10,000 vector cap
    with pytest.raises(ValueError, match="at most 10000"):
        validate_tool_request(
            "inference.one_sample_t",
            {"values": np.arange(10_001, dtype=np.float64), "population_mean": 0.0},
            is_columnar=False,
        )

    # Quadratic complexity guard 1: distance_clustering <= 1000x1000 even in columnar mode
    too_big_dist = np.zeros((1001, 1001), dtype=np.float64)
    with pytest.raises(ValueError, match="1000"):
        validate_tool_request(
            "multivariate.distance_clustering",
            {"distance_matrix": too_big_dist},
            is_columnar=True,
        )

    # Quadratic complexity guard 2: pareto_front >2 objectives capped at 10,000 rows even in columnar mode
    n_over = 10_001
    rng = np.random.default_rng(1)
    three_obj = {
        "a": rng.random(n_over),
        "b": rng.random(n_over),
        "c": rng.random(n_over),
    }
    objs_3d = [
        {"key": "a", "direction": "max"},
        {"key": "b", "direction": "max"},
        {"key": "c", "direction": "max"},
    ]
    with pytest.raises(ValueError, match="10000"):
        execute_tool(
            "ranking.pareto_front",
            {"rows": three_obj, "objectives": objs_3d},
            is_columnar=True,
        )
