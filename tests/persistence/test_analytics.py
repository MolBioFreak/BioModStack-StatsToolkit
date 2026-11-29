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
    path = tmp_path / 'nullable.duckdb'
    store = analytics_class()(path)
    try:
        relation = store.materialize_run_output(
            run_id='run_nullable_compat',
            name='pairs',
            output_type='table',
            frame=pa.table(
                {
                    'left_group': ['alpha', 'alpha'],
                    'right_group': ['beta', 'gamma'],
                    'p_value': [0.04, 0.12],
                    'note': pa.array([None, 7], type=pa.int64()),
                    'flag': [True, False],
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
        assert receipt['ok'] is True
        assert receipt['content_fingerprint'] == expected
        assert store.integrity_status()['ok'] is True
    finally:
        store.close()
