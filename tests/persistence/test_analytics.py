from __future__ import annotations

import hashlib
import importlib
import inspect
import json
from pathlib import Path
import stat

import duckdb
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


def test_dataset_registration_has_no_external_path_or_caller_hash_surface() -> None:
    parameters = inspect.signature(analytics_class().register_dataset).parameters
    assert "parquet_path" not in parameters
    assert "parquet_sha256" not in parameters
    assert "schema_fingerprint" not in parameters


def test_ordered_inputs_and_outputs_are_materialized_with_registry_rows(
    tmp_path: Path,
) -> None:
    store = analytics_class()(tmp_path / "analytics.duckdb")

    input_relation = store.materialize_run_input(
        run_id="run_test", role="values", values=[3.0, 1.0, 2.0]
    )
    output_relation = store.materialize_run_output(
        run_id="run_test",
        name="fitted",
        output_type="vector",
        frame=pd.DataFrame({"ordinal": [0, 1], "fitted": [1.5, 2.5]}),
    )

    assert [row["value"] for row in store.query_relation(input_relation)] == [
        3.0,
        1.0,
        2.0,
    ]
    assert store.verify_relation(output_relation, expected_rows=2)["ok"] is True
    assert store.registry_status() == {
        "datasets": 0,
        "run_inputs": 1,
        "run_outputs": 1,
        "schema_version": 1,
    }


def test_nullable_mixed_output_fingerprint_is_stable_after_commit(
    tmp_path: Path,
) -> None:
    store = analytics_class()(tmp_path / "analytics.duckdb")
    # Prime the connection with another nullable statistical output. The old raw
    # Arrow IPC hash could then change solely because validity-buffer padding was
    # re-emitted differently after the next relation committed.
    store.materialize_run_output(
        run_id="run_prior",
        name="pairwise",
        output_type="table",
        frame=pd.DataFrame.from_records(
            [
                {"ordinal": 0, "estimate": 1.0, "reject": True},
                {"ordinal": 1, "estimate": None, "reject": None},
            ]
        ),
    )
    frame = pd.DataFrame.from_records(
        [
            {
                "ordinal": 0,
                "term": "factor_a",
                "degrees_of_freedom": 1.0,
                "sum_of_squares": 6.7,
                "mean_square": 6.7,
                "f_statistic": 5.05,
                "p_value": 0.044,
                "partial_eta_squared": 0.297,
                "reject": True,
            },
            {
                "ordinal": 1,
                "term": "factor_b",
                "degrees_of_freedom": 2.0,
                "sum_of_squares": 25.23,
                "mean_square": 12.615,
                "f_statistic": 9.53,
                "p_value": 0.0033,
                "partial_eta_squared": 0.614,
                "reject": True,
            },
            {
                "ordinal": 2,
                "term": "factor_a:factor_b",
                "degrees_of_freedom": 2.0,
                "sum_of_squares": 0.0,
                "mean_square": 0.0,
                "f_statistic": 0.0,
                "p_value": 1.0,
                "partial_eta_squared": 0.0,
                "reject": False,
            },
            {
                "ordinal": 3,
                "term": "residual",
                "degrees_of_freedom": 12.0,
                "sum_of_squares": 15.89,
                "mean_square": 1.324,
                "f_statistic": None,
                "p_value": None,
                "partial_eta_squared": None,
                "reject": None,
            },
        ]
    )
    relation = store.materialize_run_output(
        run_id="run_factorial", name="anova_table", output_type="table", frame=frame
    )

    receipts = [store.verify_relation(relation, expected_rows=4) for _ in range(5)]
    assert all(receipt["ok"] is True for receipt in receipts)
    assert len({receipt["content_fingerprint"] for receipt in receipts}) == 1


def test_query_surface_rejects_unknown_identifiers_and_has_no_sql_argument(
    tmp_path: Path,
) -> None:
    store = analytics_class()(tmp_path / "analytics.duckdb")

    with pytest.raises((KeyError, ValueError)):
        store.query_relation("read_parquet('/etc/passwd')")
    with pytest.raises((KeyError, ValueError)):
        store.query_relation("x; ATTACH DATABASE '/tmp/x'")
    assert not hasattr(store, "execute")


def _legacy_relation(prefix: str, *identity: str) -> str:
    digest = hashlib.sha256("\x00".join(identity).encode()).hexdigest()[:24]
    return f"{prefix}_{digest}"


def _legacy_fingerprints(
    connection: duckdb.DuckDBPyConnection, relation: str
) -> tuple[str, str]:
    described = connection.sql(f'DESCRIBE "{relation}"').fetchall()
    schema = [
        {
            "name": str(row[0]),
            "physical_type": str(row[1]),
            "nullable": str(row[2]).upper() == "YES",
        }
        for row in described
    ]
    schema_fingerprint = hashlib.sha256(
        json.dumps(schema, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    table = connection.sql(f'SELECT * FROM "{relation}"').to_arrow_table()
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table.combine_chunks())
    content_fingerprint = hashlib.sha256(sink.getvalue().to_pybytes()).hexdigest()
    return schema_fingerprint, content_fingerprint


def _exact_prior_registry_database(
    path: Path, *, omit_output_relation: bool = False
) -> dict[str, str]:
    connection = duckdb.connect(str(path))
    dataset_relation = _legacy_relation("ds", "dsv_legacy")
    input_relation = _legacy_relation("ri", "run_legacy", "primary")
    output_relation = _legacy_relation("ro", "run_legacy", "summary")
    try:
        connection.sql(
            "CREATE TABLE bms_schema_version(version INTEGER PRIMARY KEY, applied_at VARCHAR NOT NULL)"
        )
        connection.execute("INSERT INTO bms_schema_version VALUES (1, 'legacy')")
        connection.sql(
            """CREATE TABLE bms_dataset_registry (
                   dataset_version_id VARCHAR PRIMARY KEY,
                   workspace_id VARCHAR NOT NULL,
                   relation_name VARCHAR NOT NULL UNIQUE,
                   parquet_sha256 VARCHAR NOT NULL,
                   row_count BIGINT NOT NULL,
                   column_count BIGINT NOT NULL,
                   schema_fingerprint VARCHAR NOT NULL,
                   registered_at VARCHAR NOT NULL)"""
        )
        connection.sql(
            """CREATE TABLE bms_run_input_registry (
                   run_id VARCHAR NOT NULL,
                   logical_role VARCHAR NOT NULL,
                   relation_name VARCHAR NOT NULL UNIQUE,
                   source_dataset_version_id VARCHAR,
                   item_count BIGINT NOT NULL,
                   content_fingerprint VARCHAR NOT NULL,
                   PRIMARY KEY(run_id, logical_role))"""
        )
        connection.sql(
            """CREATE TABLE bms_run_output_registry (
                   run_id VARCHAR NOT NULL,
                   output_name VARCHAR NOT NULL,
                   output_type VARCHAR NOT NULL,
                   relation_name VARCHAR NOT NULL UNIQUE,
                   parquet_sha256 VARCHAR,
                   item_count BIGINT NOT NULL,
                   schema_fingerprint VARCHAR NOT NULL,
                   PRIMARY KEY(run_id, output_name))"""
        )
        connection.sql(
            f'CREATE TABLE "{dataset_relation}" AS SELECT 1::BIGINT AS x, 2.5::DOUBLE AS y'
        )
        connection.sql(
            f'''CREATE TABLE "{input_relation}" AS
                SELECT 'run_legacy:primary:0'::VARCHAR AS row_locator,
                       'run_legacy'::VARCHAR AS run_id,
                       'dsv_legacy'::VARCHAR AS source_dataset_version_id'''
        )
        if not omit_output_relation:
            connection.sql(
                f'CREATE TABLE "{output_relation}" AS SELECT 42::BIGINT AS value'
            )
        dataset_schema, _ = _legacy_fingerprints(connection, dataset_relation)
        _, input_content = _legacy_fingerprints(connection, input_relation)
        output_schema = "0" * 64
        if not omit_output_relation:
            output_schema, _ = _legacy_fingerprints(connection, output_relation)
        connection.execute(
            "INSERT INTO bms_dataset_registry VALUES (?,?,?,?,?,?,?,?)",
            [
                "dsv_legacy",
                "ws_legacy",
                dataset_relation,
                "a" * 64,
                1,
                2,
                dataset_schema,
                "legacy",
            ],
        )
        connection.execute(
            "INSERT INTO bms_run_input_registry VALUES (?,?,?,?,?,?)",
            [
                "run_legacy",
                "primary",
                input_relation,
                "dsv_legacy",
                1,
                input_content,
            ],
        )
        connection.execute(
            "INSERT INTO bms_run_output_registry VALUES (?,?,?,?,?,?,?)",
            [
                "run_legacy",
                "summary",
                "table",
                output_relation,
                "b" * 64,
                1,
                output_schema,
            ],
        )
    finally:
        connection.close()
    return {
        "dataset": dataset_relation,
        "run_input": input_relation,
        "run_output": output_relation,
    }


def test_exact_prior_registry_schema_backfills_receipts_from_relations(
    tmp_path: Path,
) -> None:
    path = tmp_path / "prior.duckdb"
    relations = _exact_prior_registry_database(path)

    store = analytics_class()(path)
    try:
        status = store.integrity_status()
        assert status["ok"] is True
        for relation in relations.values():
            receipt = store.verify_relation(relation, expected_rows=1)
            assert receipt["ok"] is True
            assert len(receipt["schema_fingerprint"]) == 64
            assert len(receipt["content_fingerprint"]) == 64
    finally:
        store.close()

    connection = duckdb.connect(str(path), read_only=True)
    try:
        for table, column in (
            ("bms_dataset_registry", "content_fingerprint"),
            ("bms_run_input_registry", "schema_fingerprint"),
            ("bms_run_output_registry", "content_fingerprint"),
        ):
            assert (
                connection.execute(
                    f'SELECT count(*) FROM "{table}" WHERE "{column}" IS NULL'
                ).fetchone()[0]
                == 0
            )
    finally:
        connection.close()


def test_prior_registry_upgrade_fails_closed_when_relation_is_missing(
    tmp_path: Path,
) -> None:
    path = tmp_path / "missing.duckdb"
    _exact_prior_registry_database(path, omit_output_relation=True)
    with pytest.raises(RuntimeError, match="backfill.*receipt|receipt.*backfill"):
        analytics_class()(path)


def test_integrity_status_verifies_receipts_for_every_registry_relation(
    tmp_path: Path,
) -> None:
    path = tmp_path / "tampered.duckdb"
    relations = _exact_prior_registry_database(path)
    migrated = analytics_class()(path)
    migrated.close()
    connection = duckdb.connect(str(path))
    try:
        for relation in relations.values():
            connection.execute(f'ALTER TABLE "{relation}" ADD COLUMN tampered BIGINT')
    finally:
        connection.close()

    store = analytics_class()(path)
    try:
        status = store.integrity_status()
        assert status["ok"] is False
        rendered = json.dumps(status, sort_keys=True)
        for relation in relations.values():
            assert relation in rendered
            assert store.verify_relation(relation, expected_rows=1)["ok"] is False
    finally:
        store.close()


def test_nullable_relation_fingerprint_matches_historical_all_column_rebuild(
    tmp_path: Path,
) -> None:
    path = tmp_path / "nullable.duckdb"
    store = analytics_class()(path)
    try:
        relation = store.materialize_run_output(
            run_id="run_nullable_compat",
            name="pairs",
            output_type="table",
            frame=pa.table(
                {
                    "left_group": ["alpha", "alpha"],
                    "right_group": ["beta", "gamma"],
                    "p_value": [0.04, 0.12],
                    "note": pa.array([None, 7], type=pa.int64()),
                    "flag": [True, False],
                }
            ),
        )
        live = store._live_relation_table(relation).combine_chunks()
        rebuilt = pa.Table.from_arrays(
            [pa.array(col.to_pylist(), type=col.type) for col in live.columns],
            schema=live.schema,
        )
        sink = pa.BufferOutputStream()
        with pa.ipc.new_stream(sink, rebuilt.schema) as writer:
            writer.write_table(rebuilt)
        expected = hashlib.sha256(sink.getvalue().to_pybytes()).hexdigest()
        receipt = store.verify_relation(relation, expected_rows=2)
        assert receipt["ok"] is True
        assert receipt["content_fingerprint"] == expected
        assert store.integrity_status()["ok"] is True
    finally:
        store.close()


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


def test_compact_analytics_store_roundtrip_dry_run_and_fail_closed(
    tmp_path: Path,
) -> None:
    from bms_stats_toolkit.config import Settings
    from bms_stats_toolkit.persistence.artifacts import ArtifactStore
    from bms_stats_toolkit.persistence.compact_analytics import (
        compact_analytics_store,
        main as compact_main,
    )
    from bms_stats_toolkit.persistence.metadata import MetadataStore
    from bms_stats_toolkit.services.coordination import MutationGate
    from bms_stats_toolkit.services.datasets import DatasetService
    from bms_stats_toolkit.services.runs import RunService

    def build_legacy_state(
        root: Path,
    ) -> tuple[Path, dict[str, list[dict[str, object]]]]:
        settings = Settings.from_root(
            root, backup_root=root.parent / f"{root.name}_bkp"
        )
        metadata = MetadataStore(
            settings.sqlite_path, application_version=settings.version
        )
        artifacts = ArtifactStore(settings.artifact_root)
        analytics = analytics_class()(settings.duckdb_path)
        gate = MutationGate(timeout_seconds=5)
        datasets = DatasetService(
            metadata, artifacts, analytics, settings=settings, coordination=gate
        )
        runs = RunService(
            metadata,
            artifacts,
            analytics,
            application_version=settings.version,
            source_revision=settings.source_revision,
            image_digest=settings.image_digest,
            datasets=datasets,
            coordination=gate,
        )
        try:
            ds = datasets.import_inline(
                workspace_id="ws_default",
                name="Compaction Sample",
                records=[
                    {"x": 1.0, "y": 2.0},
                    {"x": 2.0, "y": 4.1},
                    {"x": 3.0, "y": 5.9},
                ],
            )
            completed = runs.execute(
                {
                    "workspace_id": "ws_default",
                    "tool_id": "models.simple_ols",
                    "inputs": {
                        "x_values": [1.0, 2.0, 3.0],
                        "y_values": [2.0, 4.1, 5.9],
                    },
                }
            )
            assert completed["status"] == "completed"
            rejected = runs.execute(
                {
                    "workspace_id": "ws_default",
                    "tool_id": "inference.one_sample_t",
                    "inputs": {"values": [10.0, 10.0], "population_mean": 10.0},
                }
            )
            assert rejected["status"] == "rejected"
            rejected_run = metadata.create_run(
                workspace_id="ws_default",
                tool_id="inference.one_sample_t",
                tool_version="1.0.0",
                request_hash="c" * 64,
                actor="test",
            )
            rej_id = str(rejected_run["run_id"])
            rej_pq = artifacts.put_bytes(
                _zstd_parquet(
                    analytics.normalize_arrow_for_parquet(
                        pa.table(
                            {
                                "run_id": [rej_id, rej_id],
                                "role": ["values", "values"],
                                "ordinal": [0, 1],
                                "row_locator": [
                                    f"{rej_id}:values:0",
                                    f"{rej_id}:values:1",
                                ],
                                "value": [7.0, 8.0],
                            }
                        )
                    )
                ),
                kind="table",
                media_type="application/vnd.apache.parquet",
            )
            metadata.register_artifact(
                rej_pq.as_record(workspace_id="ws_default", run_id=rej_id)
            )
            rej_rel = analytics.materialize_run_input(
                run_id=rej_id, role="values", values=[7.0, 8.0]
            )
            rej_verify = analytics.verify_relation(rej_rel, expected_rows=2)
            metadata.record_run_input(
                {
                    "run_id": rej_id,
                    "logical_role": "values",
                    "source_type": "inline",
                    "dataset_version_id": None,
                    "duckdb_relation_key": rej_rel,
                    "duckdb_column_key": "value",
                    "row_locator_artifact_id": rej_pq.artifact_id,
                    "item_count": 2,
                    "content_fingerprint": rej_verify["content_fingerprint"],
                    "schema_fingerprint": rej_verify["schema_fingerprint"],
                    "row_locator_sha256": rej_pq.sha256,
                }
            )
            metadata.transition_run(rej_id, "accepted", "rejected", actor="test")

            pre_tables = _base_table_names(analytics)
            assert any(name.startswith("ri_") for name in pre_tables)
            assert any(name.startswith("ro_") for name in pre_tables)
            assert len(pre_tables) > 5
            expected_queries = {
                rel: analytics.query_relation(rel, limit=50)
                for rel in analytics.registered_relations()
            }
            ds_version = metadata.get_dataset_version(str(ds["dataset_version_id"]))
            assert ds_version is not None
            assert ds_version["duckdb_relation_key"] in expected_queries
            return root, expected_queries
        finally:
            analytics.close()
            artifacts.close()

    state_root, expected_queries = build_legacy_state(tmp_path / "state")
    live_db = state_root / "stats-analytics.duckdb"

    dry = compact_analytics_store(state_root, dry_run=True)
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert dry["base_table_count"] == 5
    assert dry["expected_base_table_count"] == 5
    assert dry["integrity_ok"] is True
    assert not (state_root / ".stats-analytics.duckdb.new").exists()
    assert not list((state_root / ".tmp").glob("compact-source-*"))
    check_untouched = analytics_class()(live_db)
    try:
        assert len(_base_table_names(check_untouched)) > 5
    finally:
        check_untouched.close()

    assert compact_main(["--state-root", str(state_root)]) == 0
    assert stat.S_IMODE(live_db.stat().st_mode) == 0o600
    assert not (state_root / "stats-analytics.duckdb.wal").exists()
    assert not (state_root / ".stats-analytics.duckdb.new").exists()
    assert not list((state_root / ".tmp").glob("compact-source-*"))

    artifacts = ArtifactStore(state_root / "artifacts")
    compacted = analytics_class()(live_db, artifact_store=artifacts)
    try:
        base_tables = _base_table_names(compacted)
        assert len(base_tables) == 5
        assert not any(name.startswith(("ri_", "ro_")) for name in base_tables)
        status = compacted.integrity_status()
        assert status["ok"] is True
        assert status["issues"] == []
        assert compacted.registry_status() == dry["registry_counts"]
        for rel, expected_rows in expected_queries.items():
            assert compacted.query_relation(rel, limit=50) == expected_rows
    finally:
        compacted.close()
        artifacts.close()

    again = compact_analytics_store(state_root, dry_run=False)
    assert again["ok"] is True
    assert again["base_table_count"] == 5

    bad_root, _ = build_legacy_state(tmp_path / "bad_state")
    bad_live = bad_root / "stats-analytics.duckdb"
    before_bytes = bad_live.read_bytes()
    tampered_any = False
    for candidate in sorted((bad_root / "artifacts" / "sha256").rglob("*")):
        if candidate.is_file() and candidate.read_bytes().startswith(b"PAR1"):
            raw = bytearray(candidate.read_bytes())
            raw[-1] ^= 0xFF
            candidate.write_bytes(bytes(raw))
            tampered_any = True
    assert tampered_any
    with pytest.raises(RuntimeError):
        compact_analytics_store(bad_root, dry_run=False)
    assert bad_live.read_bytes() == before_bytes
    assert not (bad_root / ".stats-analytics.duckdb.new").exists()
    assert not list((bad_root / ".tmp").glob("compact-source-*"))
