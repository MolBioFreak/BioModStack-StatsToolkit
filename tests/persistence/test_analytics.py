from __future__ import annotations

import importlib
from pathlib import Path
import stat

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest


def analytics_class():
    return importlib.import_module(
        "bms_stats_toolkit.persistence.analytics"
    ).AnalyticsStore


def test_duckdb_catalog_and_registered_parquet_survive_reopen(tmp_path: Path) -> None:
    path = tmp_path / "analytics.duckdb"
    artifacts = importlib.import_module(
        "bms_stats_toolkit.persistence.artifacts"
    ).ArtifactStore(tmp_path / "artifacts")
    sink = pa.BufferOutputStream()
    pq.write_table(pa.table({"row_locator": ["a", "b"], "value": [2.0, 4.0]}), sink)
    parquet = artifacts.put_bytes(
        sink.getvalue().to_pybytes(),
        kind="dataset_parquet",
        media_type="application/vnd.apache.parquet",
    )
    first = analytics_class()(path)

    relation = first.register_dataset(
        dataset_version_id="dsv_test",
        workspace_id="ws_default",
        artifact_store=artifacts,
        artifact=parquet,
    )
    assert (
        first.register_dataset(
            dataset_version_id="dsv_test",
            workspace_id="ws_default",
            artifact_store=artifacts,
            artifact=parquet,
        )
        == relation
    )
    changed = artifacts.put_bytes(
        b"PAR1changed identityPAR1",
        kind="dataset_parquet",
        media_type="application/vnd.apache.parquet",
    )
    with pytest.raises(ValueError, match="identity"):
        first.register_dataset(
            dataset_version_id="dsv_test",
            workspace_id="ws_default",
            artifact_store=artifacts,
            artifact=changed,
        )
    first.close()
    second = analytics_class()(path)

    assert second.query_relation(relation, limit=10) == [
        {"row_locator": "a", "value": 2.0},
        {"row_locator": "b", "value": 4.0},
    ]
    assert second.verify_relation(relation, expected_rows=2)["ok"] is True
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_query_surface_rejects_unknown_identifiers_and_has_no_sql_argument(
    tmp_path: Path,
) -> None:
    store = analytics_class()(tmp_path / "analytics.duckdb")

    with pytest.raises((KeyError, ValueError)):
        store.query_relation("read_parquet('/etc/passwd')")
    with pytest.raises((KeyError, ValueError)):
        store.query_relation("x; ATTACH DATABASE '/tmp/x'")
    assert not hasattr(store, "execute")


def _base_table_names(store) -> set[str]:
    rows = store._connection.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='main' AND table_type='BASE TABLE'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def _zstd_parquet(table: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink, compression="zstd")
    return sink.getvalue().to_pybytes()


def test_analytics_store_rejects_symlink_components_and_symlink_file(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    linked_dir = tmp_path / "linked"
    linked_dir.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        analytics_class()(linked_dir / "analytics.duckdb")

    real_target = outside / "real.duckdb"
    real_target.write_bytes(b"")
    linked_file = tmp_path / "alias.duckdb"
    linked_file.symlink_to(real_target)
    with pytest.raises(ValueError, match="symlink"):
        analytics_class()(linked_file)

    safe = tmp_path / "safe" / "analytics.duckdb"
    store = analytics_class()(safe)
    try:
        assert stat.S_IMODE(safe.stat().st_mode) == 0o600
    finally:
        store.close()


def test_artifact_backed_run_relations_create_zero_physical_tables_and_roundtrip(
    tmp_path: Path,
) -> None:
    artifacts_mod = importlib.import_module("bms_stats_toolkit.persistence.artifacts")
    artifacts = artifacts_mod.ArtifactStore(tmp_path / "artifacts")
    store = analytics_class()(tmp_path / "analytics.duckdb", artifact_store=artifacts)
    legacy = analytics_class()(tmp_path / "legacy.duckdb")
    try:
        ds_pq = artifacts.put_bytes(
            _zstd_parquet(pa.table({"row_locator": ["r0", "r1"], "x": [10.0, 20.0]})),
            kind="dataset_parquet",
            media_type="application/vnd.apache.parquet",
        )
        ds_rel = store.register_dataset(
            dataset_version_id="dsv_1",
            workspace_id="ws_default",
            artifact_store=artifacts,
            artifact=ds_pq,
        )
        assert len(_base_table_names(store)) == 5

        in_table = store.normalize_arrow_for_parquet(
            pa.table(
                {
                    "run_id": ["run_1"] * 3,
                    "role": ["values"] * 3,
                    "ordinal": [0, 1, 2],
                    "row_locator": [
                        "run_1:values:0",
                        "run_1:values:1",
                        "run_1:values:2",
                    ],
                    "value": [3.0, 1.0, 2.0],
                }
            )
        )
        in_receipt = artifacts.put_bytes(
            _zstd_parquet(in_table),
            kind="table",
            media_type="application/vnd.apache.parquet",
        )
        in_rel = store.materialize_run_input(
            run_id="run_1",
            role="values",
            values=[3.0, 1.0, 2.0],
            parquet_sha256=in_receipt.sha256,
        )
        legacy_in_rel = legacy.materialize_run_input(
            run_id="run_1", role="values", values=[3.0, 1.0, 2.0]
        )

        empty_raw = pa.table(
            {
                "run_id": [],
                "role": [],
                "ordinal": [],
                "row_locator": [],
                "value": pa.array([]),
            }
        )
        empty_norm = store.normalize_arrow_for_parquet(empty_raw)
        assert pa.types.is_int32(empty_norm.schema.field("value").type)
        empty_receipt = artifacts.put_bytes(
            _zstd_parquet(empty_norm),
            kind="table",
            media_type="application/vnd.apache.parquet",
        )
        empty_rel = store.materialize_run_input(
            run_id="run_1",
            role="empty",
            values=[],
            parquet_sha256=empty_receipt.sha256,
        )
        legacy_empty_rel = legacy.materialize_run_input(
            run_id="run_1", role="empty", values=[]
        )

        out_frame = pd.DataFrame(
            {
                "ordinal": pd.Series([0, 1, 2], dtype="int64"),
                "label": pd.Series(["a", None, "c"], dtype="string"),
                "score": pd.Series([1.5, None, 3.5], dtype="float64"),
                "flag": pd.Series([True, None, False], dtype="object"),
            }
        )
        out_receipt = artifacts.put_bytes(
            _zstd_parquet(pa.Table.from_pandas(out_frame, preserve_index=False)),
            kind="table",
            media_type="application/vnd.apache.parquet",
        )
        out_rel = store.materialize_run_output(
            run_id="run_1",
            name="table_out",
            output_type="table",
            frame=out_frame,
            parquet_sha256=out_receipt.sha256,
        )
        legacy_out_rel = legacy.materialize_run_output(
            run_id="run_1",
            name="table_out",
            output_type="table",
            frame=out_frame,
        )

        base_tables = _base_table_names(store)
        assert len(base_tables) == 5
        assert not any(name.startswith(("ri_", "ro_")) for name in base_tables)

        for rel, lrel, rows in (
            (in_rel, legacy_in_rel, 3),
            (empty_rel, legacy_empty_rel, 0),
            (out_rel, legacy_out_rel, 3),
        ):
            v_art = store.verify_relation(rel, expected_rows=rows)
            v_leg = legacy.verify_relation(lrel, expected_rows=rows)
            assert v_art["ok"] is True
            assert v_art["storage_mode"] == "parquet_artifact"
            assert v_art["schema_fingerprint"] == v_leg["schema_fingerprint"]
            assert v_art["content_fingerprint"] == v_leg["content_fingerprint"]
            exported = store.export_relation_parquet(rel)
            assert exported == legacy.export_relation_parquet(lrel)
            exported_tbl = pq.read_table(pa.BufferReader(exported))
            assert not any(
                pa.types.is_large_string(f.type) for f in exported_tbl.schema
            )

        assert [r["value"] for r in store.query_relation(in_rel)] == [3.0, 1.0, 2.0]
        assert [
            r["value"]
            for r in store.query_relation(
                in_rel, offset=1, limit=2, sort_column="value", descending=True
            )
        ] == [2.0, 1.0]
        assert store.query_relation(empty_rel) == []
        assert store.read_columns_arrow(out_rel, ["ordinal", "label"]).to_pydict() == {
            "ordinal": [0, 1, 2],
            "label": ["a", None, "c"],
        }
        assert store.verify_relation(ds_rel, expected_rows=2)["ok"] is True
        status = store.integrity_status()
        assert status["ok"] is True
        assert status["relations_checked"] == 4
        assert status["issues"] == []
    finally:
        store.close()
        legacy.close()

    reopened = analytics_class()(
        tmp_path / "analytics.duckdb", artifact_store=artifacts
    )
    try:
        assert reopened._verified_parquet_fingerprints == {}
        first = reopened.integrity_status()
        assert first["ok"] is True
        assert len(reopened._verified_parquet_fingerprints) == 3
        second = reopened.integrity_status()
        assert second["ok"] is True
    finally:
        reopened.close()
        artifacts.close()


def test_artifact_backed_tamper_deletion_and_missing_store_fail_closed(
    tmp_path: Path,
) -> None:
    artifacts_mod = importlib.import_module("bms_stats_toolkit.persistence.artifacts")
    artifacts = artifacts_mod.ArtifactStore(tmp_path / "artifacts")
    db_path = tmp_path / "analytics.duckdb"
    store = analytics_class()(db_path, artifact_store=artifacts)
    try:
        in_table = store.normalize_arrow_for_parquet(
            pa.table(
                {
                    "run_id": ["run_t"] * 2,
                    "role": ["values"] * 2,
                    "ordinal": [0, 1],
                    "row_locator": ["run_t:values:0", "run_t:values:1"],
                    "value": [4.0, 5.0],
                }
            )
        )
        in_receipt = artifacts.put_bytes(
            _zstd_parquet(in_table),
            kind="table",
            media_type="application/vnd.apache.parquet",
        )
        in_rel = store.materialize_run_input(
            run_id="run_t",
            role="values",
            values=[4.0, 5.0],
            parquet_sha256=in_receipt.sha256,
        )
        out_frame = pd.DataFrame({"ordinal": [0, 1], "y": [10.0, 20.0]})
        out_receipt = artifacts.put_bytes(
            _zstd_parquet(pa.Table.from_pandas(out_frame, preserve_index=False)),
            kind="table",
            media_type="application/vnd.apache.parquet",
        )
        out_rel = store.materialize_run_output(
            run_id="run_t",
            name="preds",
            output_type="vector",
            frame=out_frame,
            parquet_sha256=out_receipt.sha256,
        )
        assert store.integrity_status()["ok"] is True
        assert in_receipt.sha256 in store._verified_parquet_fingerprints

        in_disk = artifacts.root / in_receipt.relative_path
        original_bytes = in_disk.read_bytes()
        tampered = bytearray(original_bytes)
        tampered[-1] ^= 0xFF
        in_disk.write_bytes(bytes(tampered))

        status = store.integrity_status()
        assert status["ok"] is False
        issue_map = {item["relation_name"]: item for item in status["issues"]}
        assert in_rel in issue_map
        assert issue_map[in_rel]["reason"] == "relation_unavailable"
        assert issue_map[in_rel]["mismatches"] == ["relation"]

        v_in = store.verify_relation(in_rel, expected_rows=2)
        assert v_in["ok"] is False
        assert v_in["reason"] == "relation_unavailable"
        assert v_in["mismatches"] == ["relation"]
        with pytest.raises(RuntimeError):
            store.query_relation(in_rel)

        (artifacts.root / out_receipt.relative_path).unlink()
        v_out = store.verify_relation(out_rel, expected_rows=2)
        assert v_out["ok"] is False
        assert v_out["reason"] == "relation_unavailable"
        assert v_out["mismatches"] == ["relation"]
        status_both = store.integrity_status()
        assert status_both["ok"] is False
        assert {item["relation_name"] for item in status_both["issues"]} == {
            in_rel,
            out_rel,
        }

        in_disk.write_bytes(original_bytes)
    finally:
        store.close()
        artifacts.close()

    standalone = analytics_class()(db_path)
    try:
        assert standalone.verify_relation(in_rel, expected_rows=2)["reason"] == (
            "relation_unavailable"
        )
        assert standalone.integrity_status()["ok"] is False
        with pytest.raises(RuntimeError, match="artifact store"):
            standalone.query_relation(in_rel)
    finally:
        standalone.close()


def test_profile_relation_restores_memory_limit_on_success_and_error(
    tmp_path: Path,
) -> None:
    artifacts_mod = importlib.import_module("bms_stats_toolkit.persistence.artifacts")
    artifacts = artifacts_mod.ArtifactStore(tmp_path / "artifacts")
    store = analytics_class()(tmp_path / "analytics.duckdb", artifact_store=artifacts)
    try:
        ds_pq = artifacts.put_bytes(
            _zstd_parquet(pa.table({"x": [1.0, 2.0, 3.0], "g": ["a", "b", "a"]})),
            kind="dataset_parquet",
            media_type="application/vnd.apache.parquet",
        )
        rel = store.register_dataset(
            dataset_version_id="dsv_prof",
            workspace_id="ws_default",
            artifact_store=artifacts,
            artifact=ds_pq,
        )
        cols = [
            {"column_id": "c1", "source_name": "x", "physical_type": "DOUBLE"},
            {"column_id": "c2", "source_name": "g", "physical_type": "VARCHAR"},
        ]
        before = store._connection.execute(
            "SELECT value FROM duckdb_settings() WHERE name = 'memory_limit'"
        ).fetchone()[0]
        profile = store.profile_relation(
            rel,
            columns=cols,
            max_rows=10,
            max_columns=5,
            max_top_values=5,
            max_output_cells=100,
            timeout_seconds=5,
            memory_bytes=32 * 1024 * 1024,
        )
        assert profile["row_count"] == 3
        after_ok = store._connection.execute(
            "SELECT value FROM duckdb_settings() WHERE name = 'memory_limit'"
        ).fetchone()[0]
        assert after_ok == before

        store._connection.execute("SET memory_limit='512.0 MiB'")
        with pytest.raises(ValueError, match="row limit"):
            store.profile_relation(
                rel,
                columns=cols,
                max_rows=1,
                max_columns=5,
                max_top_values=5,
                max_output_cells=100,
                timeout_seconds=5,
                memory_bytes=32 * 1024 * 1024,
            )
        after_err = store._connection.execute(
            "SELECT value FROM duckdb_settings() WHERE name = 'memory_limit'"
        ).fetchone()[0]
        assert after_err == "512.0 MiB"
    finally:
        store.close()
        artifacts.close()
