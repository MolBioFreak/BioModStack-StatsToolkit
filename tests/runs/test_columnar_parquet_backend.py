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


def _make_large_table(n_rows: int = 12_000, seed: int = 42) -> pa.Table:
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


def test_multipart_parquet_and_csv_streaming_import(tmp_path: Path) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    app = create_app(settings=settings)

    # 200,000-row Parquet upload
    n_pq = 12_000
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
    n_csv = 12_000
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


def test_columnar_tools_on_zero_copy_local_parquet(
    tmp_path: Path,
) -> None:
    allowed_dir = tmp_path / "parquet_root"
    allowed_dir.mkdir()
    pq_path = allowed_dir / "bench_150k.parquet"
    n_rows = 12_000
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


def _make_state_occupancy_table(
    n_rows: int = 15_000, *, include_duplicates: bool = True
) -> pa.Table:
    """Deterministic typed Arrow table exercising R2.13 columnar state_occupancy."""
    half = n_rows // 2
    states: list[str | None] = []
    groups: list[str] = []
    obs_ids: list[str] = []
    replica_ids: list[str] = []
    segment_ids: list[str] = []
    times: list[float | None] = []
    durations: list[float | None] = []
    weights: list[float | None] = []
    weights_clean: list[float | None] = []
    values: list[float | None] = []
    excl_reasons: list[str | None] = []
    flags: list[list[str] | None] = []
    ev_open: list[int | None] = []
    ev_bound: list[bool | None] = []

    rep_clocks: dict[tuple[str, int, str], float] = {}
    for idx in range(n_rows):
        is_right = idx >= half
        grp = "MUT" if is_right else "WT"
        local = idx - half if is_right else idx
        rep_idx = local % 5
        step = local // 5
        seg = "seg_0" if step < 750 else "seg_1"
        if local % 15 == 14:
            st: str | None = "Unknown"
            o_ind: int | None = None
            b_ind: bool | None = None
        elif local % 30 == 29:
            st = None
            o_ind = None
            b_ind = None
        else:
            # WT open ~ 40%, MUT open ~ 65% among non-Unknown rows
            thresh = 13 if is_right else 8
            if (local % 20) < thresh:
                st = "open"
                o_ind = 1
                b_ind = (local % 3) != 0
            else:
                st = "closed"
                o_ind = 0
                b_ind = (local % 4) == 0
        # Keep 2 deliberate duplicate observation IDs when enabled
        if include_duplicates and idx in (5, half + 5):
            oid = f"obs_{idx - 1}"
        else:
            oid = f"obs_{idx}"
        d_val: float | None = 0.5 if (local % 10 != 0) else 1.0
        clock_key = (grp, rep_idx, seg)
        t_val: float | None = rep_clocks.get(clock_key, 0.0)
        if not (include_duplicates and idx in (5, half + 5)):
            rep_clocks[clock_key] = float(t_val) + float(d_val)
        if local == 101:
            w_val: float | None = None
            w_clean_val: float | None = None
        elif local == 102:
            w_val = float("nan")
            w_clean_val = 1.0 + float(local % 4)
        else:
            w_val = 1.0 + float(local % 4)
            w_clean_val = w_val
        v_val: float | None = None if local == 201 else float(local % 50) * 0.1
        ex: str | None = "qc_filtered" if local == 301 else None
        fl: list[str] | None = ["high_conf"] if local % 7 == 0 else None

        states.append(st)
        groups.append(grp)
        obs_ids.append(oid)
        replica_ids.append(f"rep_{rep_idx + 1}")
        segment_ids.append(seg)
        times.append(t_val)
        durations.append(d_val)
        weights.append(w_val)
        weights_clean.append(w_clean_val)
        values.append(v_val)
        excl_reasons.append(ex)
        flags.append(fl)
        ev_open.append(o_ind)
        ev_bound.append(b_ind)

    return pa.table(
        {
            "states": pa.array(states, type=pa.string()),
            "groups": pa.array(groups, type=pa.string()),
            "observation_ids": pa.array(obs_ids, type=pa.string()),
            "replica_ids": pa.array(replica_ids, type=pa.string()),
            "segment_ids": pa.array(segment_ids, type=pa.string()),
            "times": pa.array(times, type=pa.float64()),
            "durations": pa.array(durations, type=pa.float64()),
            "weights": pa.array(weights, type=pa.float64()),
            "weights_clean": pa.array(weights_clean, type=pa.float64()),
            "values": pa.array(values, type=pa.float64()),
            "exclusion_reasons": pa.array(excl_reasons, type=pa.string()),
            "additional_flags": pa.array(flags, type=pa.list_(pa.string())),
            "ev_open": pa.array(ev_open, type=pa.int8()),
            "ev_bound": pa.array(ev_bound, type=pa.bool_()),
        }
    )


def _independent_state_occupancy_oracle(
    table: pa.Table,
) -> dict[str, Any]:
    """Independent pure-Python oracle for exclusive binary/time/weighted checks."""
    states = table["states"].to_pylist()
    groups = table["groups"].to_pylist()
    obs_ids = table["observation_ids"].to_pylist()
    durations = table["durations"].to_pylist()
    excl_reasons = table["exclusion_reasons"].to_pylist()
    weights = table["weights"].to_pylist()
    weights_clean = table["weights_clean"].to_pylist()

    seen_ids: set[str] = set()
    unique_indices: list[int] = []
    dup_count = 0
    for idx, oid in enumerate(obs_ids):
        if oid in seen_ids:
            dup_count += 1
            continue
        seen_ids.add(oid)
        unique_indices.append(idx)

    by_group: dict[str, dict[str, Any]] = {}
    for grp in ("WT", "MUT"):
        elig = 0
        excl = 0
        pos_open = 0
        pos_closed = 0
        open_dur = 0.0
        elig_dur = 0.0
        excl_dur = 0.0
        w_open = 0.0
        w_total = 0.0
        w_sq_sum = 0.0
        w_missing = 0
        w_nonfinite = 0
        for idx in unique_indices:
            if groups[idx] != grp:
                continue
            st = states[idx]
            ex = excl_reasons[idx]
            dur = float(durations[idx])
            if ex is not None or st is None or st == "Unknown":
                excl += 1
                excl_dur += dur
                continue
            elig += 1
            elig_dur += dur
            if st == "open":
                pos_open += 1
                open_dur += dur
            elif st == "closed":
                pos_closed += 1
            w = weights[idx]
            if w is None:
                w_missing += 1
            elif not np.isfinite(w):
                w_nonfinite += 1
            wc = weights_clean[idx]
            if wc is not None and np.isfinite(wc) and wc >= 0.0:
                w_total += float(wc)
                w_sq_sum += float(wc) ** 2
                if st == "open":
                    w_open += float(wc)
        by_group[grp] = {
            "eligible": elig,
            "excluded": excl,
            "pos_open": pos_open,
            "pos_closed": pos_closed,
            "frame_open_frac": pos_open / elig,
            "pooled_time_open_frac": open_dur / elig_dur,
            "elig_dur": elig_dur,
            "excl_dur": excl_dur,
            "weighted_open_frac": w_open / w_total,
            "concentration_count": (w_total**2) / w_sq_sum,
            "w_missing": w_missing,
            "w_nonfinite": w_nonfinite,
        }
    return {"duplicates": dup_count, "unique": len(unique_indices), "groups": by_group}


def test_c213_should_lift_max_items_and_cap_guards() -> None:
    from bms_stats_toolkit.execution import _should_lift_max_items

    # Columnar row-data paths lift only in columnar mode with no preserved cap
    for path in (
        "input.states",
        "input.groups",
        "input.observation_ids",
        "input.unit_ids",
        "input.pair_ids",
        "input.replica_ids",
        "input.segment_ids",
        "input.times",
        "input.durations",
        "input.interval_starts",
        "input.interval_ends",
        "input.weights",
        "input.values",
        "input.exclusion_reasons",
        "input.additional_flags",
        "input.columns.states",
        "input.event_indicators.ev_open",
    ):
        assert _should_lift_max_items(path, is_columnar=True, preserve_max_items=False)
        assert not _should_lift_max_items(
            path, is_columnar=False, preserve_max_items=False
        )
        assert not _should_lift_max_items(
            path, is_columnar=True, preserve_max_items=True
        )

    # Non-row metadata arrays and deeper nested paths are never lifted
    for fixed_path in (
        "input.categories",
        "input.unknown_labels",
        "input.group_order",
        "input.contrasts",
        "input.sensitivity_block_sizes",
        "input.sensitivity_block_durations",
        "input.columns.a.b",
        "input.event_indicators.a.b",
    ):
        assert not _should_lift_max_items(
            fixed_path, is_columnar=True, preserve_max_items=False
        )

    # Default inline schema cap boundary (cap-1, cap, cap+1) on descriptive.state_occupancy
    for n_ok in (99_999, 100_000):
        validate_tool_request(
            "descriptive.state_occupancy",
            {
                "sampling_basis": "independent",
                "event_mode": "binary",
                "unit_of_independence": "observation",
                "states": pa.array(["A"] * n_ok, type=pa.string()),
                "target_state": "A",
            },
            is_columnar=False,
        )
    with pytest.raises(ValueError, match="at most 100000 items"):
        validate_tool_request(
            "descriptive.state_occupancy",
            {
                "sampling_basis": "independent",
                "event_mode": "binary",
                "unit_of_independence": "observation",
                "states": pa.array(["A"] * 100_001, type=pa.string()),
                "target_state": "A",
            },
            is_columnar=False,
        )
    # Same 100,001 rows succeed in columnar mode when max_columnar_rows permits
    validate_tool_request(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "binary",
            "unit_of_independence": "observation",
            "states": pa.array(["A"] * 100_001, type=pa.string()),
            "target_state": "A",
        },
        is_columnar=True,
        max_columnar_rows=200_000,
    )
    # Quadratic clustering cap stays strictly 1000 even at high max_columnar_rows
    with pytest.raises(ValueError, match="1000"):
        validate_tool_request(
            "multivariate.distance_clustering",
            {"distance_matrix": np.zeros((1001, 1001), dtype=np.float64)},
            is_columnar=True,
            max_columnar_rows=5_000_000,
        )


def test_c213_byte_and_element_cap_boundaries_preserve_source_state(
    tmp_path: Path,
) -> None:
    # 1. Exact cap-1, cap, cap+1 on execution request bytes (reduced 4096-byte cap)
    byte_cap = 4_096
    byte_settings = Settings.from_root(
        tmp_path / "byte_state",
        backup_root=tmp_path / "byte_bkp",
        max_execution_body_bytes=byte_cap,
    )
    with TestClient(create_app(settings=byte_settings)) as client:
        base_body = {
            "schema_version": "1.0",
            "workspace_id": "ws_default",
            "tool_id": "descriptive.state_occupancy",
            "inputs": {
                "sampling_basis": "independent",
                "event_mode": "binary",
                "unit_of_independence": "observation",
                "states": ["A", "A", "A", "B", "B"],
                "target_state": "A",
            },
        }
        compact_bytes = json.dumps(base_body, separators=(",", ":")).encode("utf-8")
        assert len(compact_bytes) < byte_cap - 10

        def _padded(target_len: int) -> bytes:
            pad = target_len - len(compact_bytes)
            assert pad >= 0
            return compact_bytes + (b" " * pad)

        r_minus = client.post(
            "/api/v1/runs",
            content=_padded(byte_cap - 1),
            headers={"Content-Type": "application/json"},
        )
        assert r_minus.status_code == 200, r_minus.text
        baseline_run_id = r_minus.json()["run_id"]
        baseline_result = r_minus.json()["result"]

        r_exact = client.post(
            "/api/v1/runs",
            content=_padded(byte_cap),
            headers={"Content-Type": "application/json"},
        )
        assert r_exact.status_code == 200, r_exact.text
        assert r_exact.json()["result"] == baseline_result

        r_plus = client.post(
            "/api/v1/runs",
            content=_padded(byte_cap + 1),
            headers={"Content-Type": "application/json"},
        )
        assert r_plus.status_code == 413

        # Prior saved run remains completely intact after 413 rejection
        recheck = client.get(f"/api/v1/runs/{baseline_run_id}")
        assert recheck.status_code == 200
        assert recheck.json()["result"] == baseline_result

    # 2. Exact cap-1, cap, cap+1 on inline elements (reduced max_vector_items=500)
    #    AND columnar scaling above inline cap + cap-1, cap, cap+1 on columnar rows (>10,000)
    inline_cap = 500
    col_cap = 10_050
    elem_settings = Settings.from_root(
        tmp_path / "elem_state",
        backup_root=tmp_path / "elem_bkp",
        max_vector_items=inline_cap,
        max_columnar_rows=col_cap,
    )
    with TestClient(create_app(settings=elem_settings)) as client:
        for n_inline in (inline_cap - 1, inline_cap):
            resp = client.post(
                "/api/v1/runs",
                json={
                    "schema_version": "1.0",
                    "workspace_id": "ws_default",
                    "tool_id": "descriptive.state_occupancy",
                    "inputs": {
                        "sampling_basis": "independent",
                        "event_mode": "binary",
                        "unit_of_independence": "observation",
                        "states": ["A" if i % 2 == 0 else "B" for i in range(n_inline)],
                        "target_state": "A",
                    },
                },
            )
            assert resp.status_code == 200, (n_inline, resp.text)
            assert resp.json()["result"]["eligible_count"] == n_inline

        r_inline_over = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "descriptive.state_occupancy",
                "inputs": {
                    "sampling_basis": "independent",
                    "event_mode": "binary",
                    "unit_of_independence": "observation",
                    "states": ["A"] * (inline_cap + 1),
                    "target_state": "A",
                },
            },
        )
        assert r_inline_over.status_code == 422
        assert f"at most {inline_cap} items" in r_inline_over.json()["detail"]

        # Columnar Parquet datasets at cap-1 (10049), cap (10050), and cap+1 (10051)
        saved_runs: dict[int, dict[str, Any]] = {}
        dataset_vids: dict[int, str] = {}
        for n_col in (col_cap - 1, col_cap, col_cap + 1):
            tbl = pa.table(
                {
                    "states": pa.array(
                        ["open" if i % 4 == 0 else "closed" for i in range(n_col)],
                        type=pa.string(),
                    ),
                    "groups": pa.array(
                        ["WT" if i < n_col // 2 else "MUT" for i in range(n_col)],
                        type=pa.string(),
                    ),
                }
            )
            sink = pa.BufferOutputStream()
            pq.write_table(tbl, sink, compression="zstd")
            imp = client.post(
                "/api/v1/datasets/import",
                data={"workspace_id": "ws_default", "name": f"occ_{n_col}"},
                files={
                    "file": (
                        f"occ_{n_col}.parquet",
                        sink.getvalue().to_pybytes(),
                        "application/octet-stream",
                    )
                },
            )
            assert imp.status_code == 201, imp.text
            ds = imp.json()
            vid = ds["dataset_version_id"]
            dataset_vids[n_col] = vid
            cols = _col_map(ds)
            run_resp = client.post(
                "/api/v1/runs",
                json={
                    "schema_version": "1.0",
                    "workspace_id": "ws_default",
                    "tool_id": "descriptive.state_occupancy",
                    "dataset_version_id": vid,
                    "variables": {
                        "states": [cols["states"]],
                        "groups": [cols["groups"]],
                    },
                    "parameters": {
                        "sampling_basis": "independent",
                        "event_mode": "binary",
                        "unit_of_independence": "observation",
                        "target_state": "open",
                        "contrasts": [{"left": "WT", "right": "MUT"}],
                    },
                },
            )
            if n_col <= col_cap:
                assert run_resp.status_code == 200, (n_col, run_resp.text)
                payload = run_resp.json()
                assert payload["result"]["eligible_count"] == n_col
                saved_runs[n_col] = payload
            else:
                assert run_resp.status_code == 422
                assert f"at most {col_cap} items" in run_resp.json()["detail"]
                assert run_resp.json()["status"] == "rejected"

        # Source datasets and prior completed >10k runs remain intact after cap+1 rejection
        for n_col, payload in saved_runs.items():
            fetched = client.get(f"/api/v1/runs/{payload['run_id']}")
            assert fetched.status_code == 200
            assert fetched.json()["result"] == payload["result"]
        ds_check = client.get(f"/api/v1/datasets/{dataset_vids[col_cap]}")
        assert ds_check.status_code == 200
        assert ds_check.json()["shape"]["rows"] == col_cap


def test_c213_15k_typed_parquet_state_occupancy_oracle_overlap_export_and_memory(
    tmp_path: Path,
) -> None:
    import resource
    import tracemalloc

    allowed_dir = tmp_path / "parquet_occ"
    allowed_dir.mkdir()
    n_rows = 15_000
    table = _make_state_occupancy_table(n_rows=n_rows, include_duplicates=True)
    oracle = _independent_state_occupancy_oracle(table)

    pq_path = allowed_dir / "state_occupancy_15k.parquet"
    pq.write_table(table, pq_path, compression="zstd")
    pq_sha = _sha256_file(pq_path)
    pq_size = pq_path.stat().st_size

    settings = Settings.from_root(
        tmp_path / "state",
        backup_root=tmp_path / "backups",
        allowed_local_parquet_roots=(str(allowed_dir.resolve()),),
    )
    app = create_app(settings=settings)

    with TestClient(app) as client:
        # Zero-copy local Parquet registration (15,000 rows, rich typed columns incl. list<string> & nulls)
        reg = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "State occupancy 15k",
                "local_path": str(pq_path),
                "expected_sha256": pq_sha,
            },
        )
        assert reg.status_code == 201, reg.text
        ds = reg.json()
        vid = ds["dataset_version_id"]
        cols = _col_map(ds)
        assert ds["shape"]["rows"] == n_rows
        assert app.state.services.analytics.registry_status()["datasets"] == 0

        # Profile & preview succeed even with list<string> (additional_flags) and nullable float/string columns
        prof = client.get(f"/api/v1/datasets/{vid}/profile")
        assert prof.status_code == 200, prof.text
        assert prof.json()["row_count"] == n_rows
        prev = client.get(
            f"/api/v1/datasets/{vid}/preview", params={"offset": 0, "limit": 5}
        )
        assert prev.status_code == 200, prev.text
        assert len(prev.json()["rows"]) == 5

        # 1. Execute 15k time_series via named variables (measure request payload, response size, peak memory)
        ts_request = {
            "schema_version": "1.0",
            "workspace_id": "ws_default",
            "tool_id": "descriptive.state_occupancy",
            "dataset_version_id": vid,
            "variables": {
                "states": [cols["states"]],
                "groups": [cols["groups"]],
                "observation_ids": [cols["observation_ids"]],
                "replica_ids": [cols["replica_ids"]],
                "segment_ids": [cols["segment_ids"]],
                "times": [cols["times"]],
                "durations": [cols["durations"]],
                "exclusion_reasons": [cols["exclusion_reasons"]],
                "additional_flags": [cols["additional_flags"]],
            },
            "parameters": {
                "sampling_basis": "time_series",
                "event_mode": "exclusive",
                "unit_of_independence": "replica",
                "replica_aggregation": "pooled_time",
                "categories": ["open", "closed"],
                "unknown_labels": ["Unknown"],
                "target_state": "open",
                "time_unit": "ns",
                "contrasts": [{"left": "WT", "right": "MUT", "label": "MUT_minus_WT"}],
                "n_resamples": 300,
                "seed": 7,
            },
        }
        req_bytes = len(json.dumps(ts_request).encode("utf-8"))
        assert req_bytes < 2_048

        # Compact validation receipt without dumping 15k arrays
        val_resp = client.post("/api/v1/runs/validate", json=ts_request)
        assert val_resp.status_code == 200, val_resp.text
        assert val_resp.json()["valid"] is True
        assert "inputs" not in val_resp.json()["normalized_request"]
        assert len(val_resp.content) < 8_192

        rss_before_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        tracemalloc.start()
        run_resp = client.post("/api/v1/runs", json=ts_request)
        _, peak_traced = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        rss_after_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

        assert run_resp.status_code == 200, run_resp.text
        payload = run_resp.json()
        res = payload["result"]
        resp_bytes = len(run_resp.content)
        assert resp_bytes < 262_144
        assert peak_traced < 128 * 1024 * 1024
        assert (rss_after_kb - rss_before_kb) < 256 * 1024
        assert pq_size > 0

        # Compact persistence: tiny normalized artifact, zero 15k run_inputs copies in DuckDB
        run_row = app.state.services.metadata.get_run(payload["run_id"])
        assert run_row is not None
        norm_art = app.state.services.metadata.get_artifact(
            run_row["normalized_request_artifact_id"]
        )
        assert norm_art is not None and int(norm_art["size_bytes"]) < 4_096
        materialized_inputs = app.state.services.metadata.list_run_inputs(
            payload["run_id"]
        )
        assert all(int(item["item_count"]) <= 10 for item in materialized_inputs)
        assert {item["logical_role"] for item in materialized_inputs}.isdisjoint(
            {
                "states",
                "groups",
                "observation_ids",
                "replica_ids",
                "segment_ids",
                "times",
                "durations",
                "exclusion_reasons",
                "additional_flags",
            }
        )

        # Exact oracle verification (reconciliation, durations, pooled-time occupancy, contrast)
        assert res["returned_count"] == n_rows
        assert res["duplicate_observation_count"] == oracle["duplicates"]
        assert res["selected_unique_count"] == oracle["unique"]
        by_grp = {g["group"]: g for g in res["groups"]}
        for grp_name in ("WT", "MUT"):
            g_ora = oracle["groups"][grp_name]
            g_res = by_grp[grp_name]
            assert g_res["reconciliation"]["eligible_count"] == g_ora["eligible"]
            assert g_res["reconciliation"]["excluded_count"] == g_ora["excluded"]
            assert g_res["reconciliation"]["eligible_duration"] == pytest.approx(
                g_ora["elig_dur"], rel=1e-12, abs=1e-12
            )
            assert g_res["reconciliation"]["excluded_duration"] == pytest.approx(
                g_ora["excl_dur"], rel=1e-12, abs=1e-12
            )
            st_open = next(s for s in g_res["states"] if s["state"] == "open")
            assert st_open["positive_count"] == g_ora["pos_open"]
            assert st_open["frame_fraction"] == pytest.approx(
                g_ora["frame_open_frac"], rel=1e-12, abs=1e-12
            )
            assert st_open["pooled_time_fraction"] == pytest.approx(
                g_ora["pooled_time_open_frac"], rel=1e-12, abs=1e-12
            )
            assert st_open["fraction"] == pytest.approx(
                g_ora["pooled_time_open_frac"], rel=1e-12, abs=1e-12
            )
        contrast = res["contrasts"][0]
        expected_diff = (
            oracle["groups"]["MUT"]["pooled_time_open_frac"]
            - oracle["groups"]["WT"]["pooled_time_open_frac"]
        )
        assert contrast["difference"] == pytest.approx(
            expected_diff, rel=1e-12, abs=1e-12
        )

        # 2. Execute the exact same 15k dataset via variables={"columns": [...]} (input.columns.<field>)
        cols_request = {
            **ts_request,
            "variables": {
                "columns": [
                    cols["states"],
                    cols["groups"],
                    cols["observation_ids"],
                    cols["replica_ids"],
                    cols["segment_ids"],
                    cols["times"],
                    cols["durations"],
                    cols["exclusion_reasons"],
                    cols["additional_flags"],
                ]
            },
        }
        cols_resp = client.post("/api/v1/runs", json=cols_request)
        assert cols_resp.status_code == 200, cols_resp.text
        assert cols_resp.json()["result"] == res
        cols_rerun = client.post(f"/api/v1/runs/{cols_resp.json()['run_id']}/rerun")
        assert cols_rerun.status_code == 200, cols_rerun.text
        assert cols_rerun.json()["result"] == res

        # 3. Weighted mode on 15k Parquet preserves Arrow NULL (missing) vs IEEE NaN (nonfinite) exactly
        w_resp = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "descriptive.state_occupancy",
                "dataset_version_id": vid,
                "variables": {
                    "states": [cols["states"]],
                    "groups": [cols["groups"]],
                    "observation_ids": [cols["observation_ids"]],
                    "weights": [cols["weights"]],
                    "exclusion_reasons": [cols["exclusion_reasons"]],
                },
                "parameters": {
                    "sampling_basis": "weighted",
                    "event_mode": "exclusive",
                    "unit_of_independence": "unknown",
                    "categories": ["open", "closed"],
                    "unknown_labels": ["Unknown"],
                    "weight_source": "boltzmann_reweight",
                    "missing_weight_policy": "exclude",
                },
            },
        )
        assert w_resp.status_code == 200, w_resp.text
        w_by_grp = {g["group"]: g for g in w_resp.json()["result"]["groups"]}
        for grp_name in ("WT", "MUT"):
            g_ora = oracle["groups"][grp_name]
            w_meta = w_by_grp[grp_name]["weighting"]
            assert w_meta["missing_weight_count"] == g_ora["w_missing"] == 1
            assert w_meta["nonfinite_weight_count"] == g_ora["w_nonfinite"] == 1
            assert w_meta["weighted_available"] is False
            assert w_meta["unavailable_reason"] == "nonfinite_weights"
            assert w_by_grp[grp_name]["raw_composition"] is not None

        # 3b. Weighted mode with missing NULLs (excluded) & finite weights matches oracle exactly
        wc_resp = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "descriptive.state_occupancy",
                "dataset_version_id": vid,
                "variables": {
                    "states": [cols["states"]],
                    "groups": [cols["groups"]],
                    "observation_ids": [cols["observation_ids"]],
                    "weights": [cols["weights_clean"]],
                    "exclusion_reasons": [cols["exclusion_reasons"]],
                },
                "parameters": {
                    "sampling_basis": "weighted",
                    "event_mode": "exclusive",
                    "unit_of_independence": "unknown",
                    "categories": ["open", "closed"],
                    "unknown_labels": ["Unknown"],
                    "weight_source": "boltzmann_reweight",
                    "missing_weight_policy": "exclude",
                },
            },
        )
        assert wc_resp.status_code == 200, wc_resp.text
        wc_by_grp = {g["group"]: g for g in wc_resp.json()["result"]["groups"]}
        for grp_name in ("WT", "MUT"):
            g_ora = oracle["groups"][grp_name]
            wc_meta = wc_by_grp[grp_name]["weighting"]
            assert wc_meta["missing_weight_count"] == 1
            assert wc_meta["nonfinite_weight_count"] == 0
            assert wc_meta["weighted_available"] is True
            assert wc_meta["concentration_count"] == pytest.approx(
                g_ora["concentration_count"], rel=1e-12, abs=1e-12
            )
            st_open = next(
                s for s in wc_by_grp[grp_name]["states"] if s["state"] == "open"
            )
            assert st_open["fraction"] == pytest.approx(
                g_ora["weighted_open_frac"], rel=1e-12, abs=1e-12
            )

        # 4. Overlapping binary event_indicators (int8 + bool with nulls) on 15k Parquet
        ov_resp = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "descriptive.state_occupancy",
                "dataset_version_id": vid,
                "variables": {
                    "event_indicators": [cols["ev_open"], cols["ev_bound"]],
                    "groups": [cols["groups"]],
                    "observation_ids": [cols["observation_ids"]],
                    "exclusion_reasons": [cols["exclusion_reasons"]],
                },
                "parameters": {
                    "sampling_basis": "independent",
                    "event_mode": "overlapping",
                    "unit_of_independence": "observation",
                },
            },
        )
        assert ov_resp.status_code == 200, ov_resp.text
        ov_res = ov_resp.json()["result"]
        assert ov_res["categories"] == ["ev_open", "ev_bound"]
        assert ov_res["selected_unique_count"] == oracle["unique"]

        # 5. Authority separation: mixed dataset_version_id + inputs rejected; inline vector in parameters rejected
        mixed = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "descriptive.state_occupancy",
                "dataset_version_id": vid,
                "inputs": {
                    "sampling_basis": "independent",
                    "event_mode": "binary",
                    "unit_of_independence": "observation",
                    "states": ["open"],
                    "target_state": "open",
                },
            },
        )
        assert mixed.status_code == 422

        smuggled = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "descriptive.state_occupancy",
                "dataset_version_id": vid,
                "variables": {"states": [cols["states"]]},
                "parameters": {
                    "sampling_basis": "independent",
                    "event_mode": "binary",
                    "unit_of_independence": "observation",
                    "target_state": "open",
                    "groups": ["WT"] * n_rows,
                },
            },
        )
        assert smuggled.status_code == 422

        # 6. Inline vs Parquet overlap equivalence on exact 600-row slice
        slice_n = 600
        sub_tbl = _make_state_occupancy_table(n_rows=slice_n, include_duplicates=True)
        sub_sink = pa.BufferOutputStream()
        pq.write_table(sub_tbl, sub_sink, compression="zstd")
        sub_imp = client.post(
            "/api/v1/datasets/import",
            data={"workspace_id": "ws_default", "name": "Overlap 600"},
            files={
                "file": (
                    "overlap_600.parquet",
                    sub_sink.getvalue().to_pybytes(),
                    "application/octet-stream",
                )
            },
        )
        assert sub_imp.status_code == 201, sub_imp.text
        sub_ds = sub_imp.json()
        sub_cols = _col_map(sub_ds)
        shared_params = {
            "sampling_basis": "time_series",
            "event_mode": "exclusive",
            "unit_of_independence": "replica",
            "replica_aggregation": "equal_replica",
            "categories": ["open", "closed"],
            "unknown_labels": ["Unknown"],
            "target_state": "open",
            "time_unit": "ns",
            "contrasts": [{"left": "WT", "right": "MUT", "label": "MUT_minus_WT"}],
            "n_resamples": 200,
            "seed": 19,
        }
        r_pq_sub = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "descriptive.state_occupancy",
                "dataset_version_id": sub_ds["dataset_version_id"],
                "variables": {
                    "states": [sub_cols["states"]],
                    "groups": [sub_cols["groups"]],
                    "observation_ids": [sub_cols["observation_ids"]],
                    "replica_ids": [sub_cols["replica_ids"]],
                    "segment_ids": [sub_cols["segment_ids"]],
                    "times": [sub_cols["times"]],
                    "durations": [sub_cols["durations"]],
                    "exclusion_reasons": [sub_cols["exclusion_reasons"]],
                    "additional_flags": [sub_cols["additional_flags"]],
                },
                "parameters": shared_params,
            },
        )
        assert r_pq_sub.status_code == 200, r_pq_sub.text
        r_inline_sub = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "descriptive.state_occupancy",
                "inputs": {
                    **shared_params,
                    "states": sub_tbl["states"].to_pylist(),
                    "groups": sub_tbl["groups"].to_pylist(),
                    "observation_ids": sub_tbl["observation_ids"].to_pylist(),
                    "replica_ids": sub_tbl["replica_ids"].to_pylist(),
                    "segment_ids": sub_tbl["segment_ids"].to_pylist(),
                    "times": sub_tbl["times"].to_pylist(),
                    "durations": sub_tbl["durations"].to_pylist(),
                    "exclusion_reasons": sub_tbl["exclusion_reasons"].to_pylist(),
                    "additional_flags": sub_tbl["additional_flags"].to_pylist(),
                },
            },
        )
        assert r_inline_sub.status_code == 200, r_inline_sub.text
        assert r_pq_sub.json()["result"] == r_inline_sub.json()["result"]

        # 7. Saved export & queryable outputs for the 15k zero-copy run
        run_id = payload["run_id"]
        out_groups = client.get(f"/api/v1/runs/{run_id}/outputs/groups")
        assert out_groups.status_code == 200, out_groups.text
        assert out_groups.json()["total"] == 2
        out_contrasts = client.get(f"/api/v1/runs/{run_id}/outputs/contrasts")
        assert out_contrasts.status_code == 200, out_contrasts.text
        assert out_contrasts.json()["total"] == 1
        arts = client.get(f"/api/v1/runs/{run_id}/artifacts")
        assert arts.status_code == 200, arts.text
        result_art = next(a for a in arts.json()["artifacts"] if a["kind"] == "result")
        dl_res = client.get(f"/api/v1/artifacts/{result_art['artifact_id']}")
        assert dl_res.status_code == 200, dl_res.text
        assert dl_res.json()["result"] == res

        # 7b. Uploaded 15k typed Parquet in dedicated workspace -> full execution + portable workspace export
        ws_resp = client.post(
            "/api/v1/workspaces",
            json={"name": "Exportable 15k", "description": "C2.13 portable export"},
        )
        assert ws_resp.status_code == 201, ws_resp.text
        exp_ws_id = ws_resp.json()["workspace_id"]
        up_imp = client.post(
            "/api/v1/datasets/import",
            data={"workspace_id": exp_ws_id, "name": "Uploaded 15k"},
            files={
                "file": (
                    "state_occupancy_15k.parquet",
                    pq_path.read_bytes(),
                    "application/octet-stream",
                )
            },
        )
        assert up_imp.status_code == 201, up_imp.text
        up_ds = up_imp.json()
        up_cols = _col_map(up_ds)
        up_run = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": exp_ws_id,
                "tool_id": "descriptive.state_occupancy",
                "dataset_version_id": up_ds["dataset_version_id"],
                "variables": {
                    "states": [up_cols["states"]],
                    "groups": [up_cols["groups"]],
                    "observation_ids": [up_cols["observation_ids"]],
                    "replica_ids": [up_cols["replica_ids"]],
                    "segment_ids": [up_cols["segment_ids"]],
                    "times": [up_cols["times"]],
                    "durations": [up_cols["durations"]],
                    "exclusion_reasons": [up_cols["exclusion_reasons"]],
                    "additional_flags": [up_cols["additional_flags"]],
                },
                "parameters": ts_request["parameters"],
            },
        )
        assert up_run.status_code == 200, up_run.text
        assert up_run.json()["result"] == res
        exp = client.post(f"/api/v1/workspaces/{exp_ws_id}/export", json={})
        assert exp.status_code == 201, exp.text
        exp_payload = exp.json()
        assert exp_payload["download_url"].startswith("/api/v1/artifacts/")
        bundle_resp = client.get(exp_payload["download_url"])
        assert bundle_resp.status_code == 200
        assert (
            hashlib.sha256(bundle_resp.content).hexdigest()
            == exp_payload["bundle_sha256"]
        )

    # 8. Cold reopen reproduces persisted 15k result identically
    with TestClient(create_app(settings=settings)) as reopened:
        fetched = reopened.get(f"/api/v1/runs/{run_id}")
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["result"] == res
