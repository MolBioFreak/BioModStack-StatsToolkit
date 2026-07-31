from __future__ import annotations

import importlib
from pathlib import Path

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
    parquet = tmp_path / "dataset.parquet"
    pq.write_table(pa.table({"row_locator": ["a", "b"], "value": [2.0, 4.0]}), parquet)
    first = analytics_class()(path)

    relation = first.register_dataset(
        dataset_version_id="dsv_test",
        workspace_id="ws_default",
        parquet_path=parquet,
        parquet_sha256="a" * 64,
        schema_fingerprint="b" * 64,
    )
    first.close()
    second = analytics_class()(path)

    assert second.query_relation(relation, limit=10) == [
        {"row_locator": "a", "value": 2.0},
        {"row_locator": "b", "value": 4.0},
    ]
    assert second.verify_relation(relation, expected_rows=2)["ok"] is True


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


def test_query_surface_rejects_unknown_identifiers_and_has_no_sql_argument(
    tmp_path: Path,
) -> None:
    store = analytics_class()(tmp_path / "analytics.duckdb")

    with pytest.raises((KeyError, ValueError)):
        store.query_relation("read_parquet('/etc/passwd')")
    with pytest.raises((KeyError, ValueError)):
        store.query_relation("x; ATTACH DATABASE '/tmp/x'")
    assert not hasattr(store, "execute")
