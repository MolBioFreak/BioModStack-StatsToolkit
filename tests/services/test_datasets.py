from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import threading
import zipfile

from openpyxl import Workbook
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.persistence.analytics import AnalyticsStore
from bms_stats_toolkit.persistence.artifacts import ArtifactStore
from bms_stats_toolkit.persistence.metadata import MetadataStore


def services(tmp_path: Path, **settings_overrides: object):
    from bms_stats_toolkit.services.datasets import DatasetService
    from bms_stats_toolkit.services.workspaces import WorkspaceService

    settings = Settings.from_root(
        tmp_path / "state", backup_root=tmp_path / "backup", **settings_overrides
    )
    metadata = MetadataStore(settings.sqlite_path, application_version="test")
    artifacts = ArtifactStore(settings.artifact_root)
    analytics = AnalyticsStore(settings.duckdb_path)
    return (
        WorkspaceService(metadata),
        DatasetService(metadata, artifacts, analytics, settings=settings),
        artifacts,
    )


def xlsx_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["group", "value"])
    sheet.append(["A", 1])
    sheet.append(["B", 2])
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def parquet_bytes() -> bytes:
    stream = pa.BufferOutputStream()
    pq.write_table(pa.table({"group": ["A", "B"], "value": [1, 2]}), stream)
    return stream.getvalue().to_pybytes()


@pytest.mark.parametrize(
    ("filename", "payload", "kind"),
    [
        ("data.csv", b"group,value\nA,1\nB,2\n", "csv"),
        ("data.tsv", b"group\tvalue\nA\t1\nB\t2\n", "tsv"),
        ("data.jsonl", b'{"group":"A","value":1}\n{"group":"B","value":2}\n', "jsonl"),
        ("data.parquet", parquet_bytes(), "parquet"),
        ("data.xlsx", xlsx_bytes(), "xlsx"),
    ],
)
def test_all_file_imports_preserve_original_and_normalize_parquet(
    tmp_path: Path, filename: str, payload: bytes, kind: str
) -> None:
    _, datasets, artifacts = services(tmp_path)

    manifest = datasets.import_bytes(
        workspace_id="ws_default",
        name="Measurements",
        filename=filename,
        payload=payload,
    )

    assert manifest["source"]["kind"] == kind
    assert manifest["shape"] == {"rows": 2, "columns": 3}  # stable locator + 2 inputs
    assert artifacts.read_verified(manifest["source_artifact"]) == payload
    normalized = pq.read_table(
        BytesIO(artifacts.read_verified(manifest["parquet_artifact"]))
    )
    assert normalized.column_names[0] == "row_locator"
    assert normalized.num_rows == 2


def test_preview_profile_and_transform_create_immutable_child_version(
    tmp_path: Path,
) -> None:
    _, datasets, _ = services(tmp_path)
    parent = datasets.import_inline(
        workspace_id="ws_default",
        name="Inline",
        records=[
            {"group": "A", "value": 1.0},
            {"group": "B", "value": 3.0},
            {"group": "A", "value": None},
        ],
    )
    value_column = next(
        column["column_id"]
        for column in parent["columns"]
        if column["display_name"] == "value"
    )

    preview = datasets.preview(parent["dataset_version_id"], limit=2)
    profile = datasets.profile(parent["dataset_version_id"])
    child = datasets.transform(
        parent["dataset_version_id"],
        {
            "type": "filter",
            "column_id": value_column,
            "operator": "gte",
            "value": 2,
        },
    )

    assert len(preview["rows"]) == 2
    assert profile["row_count"] == 3
    assert child["parent_version_id"] == parent["dataset_version_id"]
    assert child["shape"]["rows"] == 1
    assert datasets.preview(parent["dataset_version_id"], limit=10)["total"] == 3
    assert datasets.preview(child["dataset_version_id"], limit=10)["total"] == 1


def test_multi_column_roles_are_keyed_by_immutable_column_ids(
    tmp_path: Path,
) -> None:
    _, datasets, _ = services(tmp_path)
    version = datasets.import_inline(
        workspace_id="ws_default",
        name="Predictors",
        records=[
            {"input dose": 1.0, "batch": "A", "response": 2.2},
            {"input dose": 2.0, "batch": "B", "response": 4.1},
            {"input dose": 3.0, "batch": "A", "response": 6.3},
        ],
    )
    columns = {item["display_name"]: item["column_id"] for item in version["columns"]}

    resolved = datasets.resolve_variables(
        version["dataset_version_id"],
        {
            "response": [columns["response"]],
            "predictors": [columns["input dose"], columns["batch"]],
        },
    )

    assert resolved["response"] == [2.2, 4.1, 6.3]
    assert resolved["predictors"] == [
        {columns["input dose"]: 1.0, columns["batch"]: "A"},
        {columns["input dose"]: 2.0, columns["batch"]: "B"},
        {columns["input dose"]: 3.0, columns["batch"]: "A"},
    ]
    single_predictor = datasets.resolve_variables(
        version["dataset_version_id"],
        {"numeric_predictors": [columns["input dose"]]},
    )
    assert single_predictor["numeric_predictors"] == [
        {columns["input dose"]: 1.0},
        {columns["input dose"]: 2.0},
        {columns["input dose"]: 3.0},
    ]
    with pytest.raises(ValueError, match="unique"):
        datasets.resolve_variables(
            version["dataset_version_id"],
            {"predictors": [columns["input dose"], columns["input dose"]]},
        )


def test_import_rejects_traversal_and_oversized_payload(tmp_path: Path) -> None:
    _, datasets, _ = services(tmp_path)

    with pytest.raises(ValueError, match="filename"):
        datasets.import_bytes(
            workspace_id="ws_default",
            name="bad",
            filename="../data.csv",
            payload=b"x\n1\n",
        )
    datasets.settings = Settings.from_root(
        tmp_path / "state", backup_root=tmp_path / "backup", max_upload_bytes=4
    )
    with pytest.raises(ValueError, match="upload"):
        datasets.import_bytes(
            workspace_id="ws_default",
            name="bad",
            filename="data.csv",
            payload=b"x\n123\n",
        )


def test_import_failure_after_analytics_preserves_source_and_truthful_saga(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, datasets, artifacts = services(tmp_path)
    payload = b"group,value\nA,1\nB,2\n"

    def fail_registration(**_: object) -> str:
        operations = datasets.metadata.list_import_operations(workspace_id="ws_default")
        assert operations[0]["status"] == "materializing"
        source = datasets.metadata.get_source(operations[0]["source_id"])
        assert source is not None
        assert source["import_status"] == "materializing"
        receipt = datasets.metadata.get_artifact(source["artifact_id"])
        assert receipt is not None
        assert artifacts.read_verified(receipt) == payload
        raise RuntimeError("injected DuckDB boundary failure")

    monkeypatch.setattr(datasets.analytics, "register_dataset", fail_registration)

    with pytest.raises(RuntimeError, match="injected DuckDB"):
        datasets.import_bytes(
            workspace_id="ws_default",
            name="Measurements",
            filename="measurements.csv",
            payload=payload,
        )

    operation = datasets.metadata.list_import_operations(workspace_id="ws_default")[0]
    assert operation["status"] == "failed"
    assert operation["error_code"] == "dataset_publication_failed"
    source = datasets.metadata.get_source(operation["source_id"])
    assert source is not None
    assert source["import_status"] == "failed"
    assert datasets.metadata.list_dataset_versions(workspace_id="ws_default") == []
    staged = datasets.metadata.list_import_artifacts(operation["import_operation_id"])
    assert {item["stage"] for item in staged} >= {
        "source",
        "source_manifest",
        "normalized",
        "schema",
    }
    assert all(
        item["availability_state"]
        == (
            "present"
            if item["stage"] in {"source", "source_manifest"}
            else "quarantined"
        )
        for item in staged
    )


def test_successful_import_persists_verified_source_dataset_and_workspace_manifests(
    tmp_path: Path,
) -> None:
    _, datasets, artifacts = services(tmp_path)

    manifest = datasets.import_bytes(
        workspace_id="ws_default",
        name="Measurements",
        filename="misleading.bin",
        payload=b"group,value\nA,1\nB,2\n",
    )

    operation = datasets.metadata.list_import_operations(workspace_id="ws_default")[0]
    assert operation["status"] == "completed"
    source = datasets.metadata.get_source(operation["source_id"])
    version = datasets.metadata.get_dataset_version(manifest["dataset_version_id"])
    workspace = datasets.metadata.get_workspace("ws_default")
    assert source is not None and source["manifest_artifact_id"]
    assert version is not None and version["manifest_artifact_id"]
    assert workspace is not None and workspace["manifest_artifact_id"]
    for artifact_id, expected_type in (
        (source["manifest_artifact_id"], "source"),
        (version["manifest_artifact_id"], "dataset_version"),
        (workspace["manifest_artifact_id"], "workspace"),
    ):
        receipt = datasets.metadata.get_artifact(artifact_id)
        assert receipt is not None
        persisted = json.loads(artifacts.read_verified(receipt))
        assert persisted["manifest_type"] == expected_type
        assert persisted["workspace_id"] == "ws_default"
    assert source["detected_format"] == "csv"
    assert manifest["source"]["kind"] == "csv"


def test_dataset_current_publication_requires_expected_revision_cas(
    tmp_path: Path,
) -> None:
    _, datasets, _ = services(tmp_path)
    parent = datasets.import_inline(
        workspace_id="ws_default", name="CAS", records=[{"value": 1}, {"value": 2}]
    )
    dataset = datasets.metadata.get_dataset(parent["dataset_id"])
    assert dataset is not None

    with pytest.raises(ValueError, match="revision conflict"):
        datasets.metadata.publish_dataset_version(
            dataset={
                "dataset_id": parent["dataset_id"],
                "workspace_id": "ws_default",
                "name": "CAS",
            },
            version={"dataset_version_id": "dsv_loser"},
            columns=[],
            column_lineage=[],
            row_lineage=[],
            artifacts=[],
            import_operation_id="imp_loser",
            expected_dataset_revision=int(dataset["revision"]) - 1,
            expected_workspace_revision=datasets.metadata.get_workspace("ws_default")[
                "revision"
            ],
        )
    assert (
        datasets.metadata.get_dataset(parent["dataset_id"])["current_version_id"]
        == parent["dataset_version_id"]
    )
    assert datasets.metadata.get_dataset_version("dsv_loser") is None


@pytest.mark.parametrize(
    ("settings_overrides", "filename", "payload", "message"),
    [
        (
            {"max_import_rows": 1},
            "rows.csv",
            b"a,b\n1,2\n3,4\n",
            "row limit",
        ),
        (
            {"max_import_columns": 1},
            "columns.csv",
            b"a,b\n1,2\n",
            "column",
        ),
        (
            {"max_cell_characters": 3},
            "cell.csv",
            b"a\nlong\n",
            "cell",
        ),
        (
            {"max_json_nesting": 2},
            "nested.jsonl",
            b'{"a":{"b":{"c":1}}}\n',
            "nesting",
        ),
    ],
)
def test_streaming_text_imports_enforce_limits_before_dataframe_allocation(
    tmp_path: Path,
    settings_overrides: dict[str, int],
    filename: str,
    payload: bytes,
    message: str,
) -> None:
    _, datasets, _ = services(tmp_path, **settings_overrides)

    with pytest.raises(ValueError, match=message):
        datasets.import_bytes(
            workspace_id="ws_default",
            name="bounded",
            filename=filename,
            payload=payload,
        )


def test_xlsx_zip_metadata_is_bounded_and_formulas_are_rejected(tmp_path: Path) -> None:
    _, bounded, _ = services(tmp_path / "bounded", max_decompressed_bytes=200)
    with pytest.raises(ValueError, match="decompressed"):
        bounded.import_bytes(
            workspace_id="ws_default",
            name="zip-bomb-guard",
            filename="renamed.data",
            payload=xlsx_bytes(),
        )

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["value"])
    sheet.append(["=1+1"])
    stream = BytesIO()
    workbook.save(stream)
    _, datasets, _ = services(tmp_path / "formula")
    with pytest.raises(ValueError, match="formula"):
        datasets.import_bytes(
            workspace_id="ws_default",
            name="formula",
            filename="formula.xlsx",
            payload=stream.getvalue(),
        )


def test_parquet_metadata_limits_are_checked_before_table_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, datasets, _ = services(tmp_path, max_import_rows=1)

    def forbidden_read(*_: object, **__: object) -> None:
        raise AssertionError("table payload was loaded before metadata rejection")

    monkeypatch.setattr(pq, "read_table", forbidden_read)
    with pytest.raises(ValueError, match="row limit"):
        datasets.import_bytes(
            workspace_id="ws_default",
            name="bounded parquet",
            filename="actually.csv",
            payload=parquet_bytes(),
        )


def test_transform_preserves_stable_column_and_row_identity_and_replays_deterministically(
    tmp_path: Path,
) -> None:
    _, datasets, _ = services(tmp_path)
    parent = datasets.import_inline(
        workspace_id="ws_default",
        name="lineage",
        records=[
            {"group": "a", "value": 1, "other": 10},
            {"group": "b", "value": 2, "other": 20},
        ],
    )
    parent_columns = {
        item["source_name"]: item["column_id"] for item in parent["columns"]
    }
    parent_rows = datasets.preview(parent["dataset_version_id"])["rows"]

    renamed = datasets.transform(
        parent["dataset_version_id"],
        {
            "type": "rename",
            "mapping": {parent_columns["value"]: "measurement"},
        },
    )
    renamed_columns = {
        item["source_name"]: item["column_id"] for item in renamed["columns"]
    }
    assert renamed_columns["measurement"] == parent_columns["value"]
    assert [
        row["row_locator"]
        for row in datasets.preview(renamed["dataset_version_id"])["rows"]
    ] == [row["row_locator"] for row in parent_rows]
    edges = datasets.metadata.get_column_lineage(renamed["dataset_version_id"])
    assert any(
        edge["child_column_id"] == parent_columns["value"]
        and edge["parent_column_id"] == parent_columns["value"]
        and edge["edge_type"] == "preserved"
        for edge in edges
    )

    derive_operation = {
        "type": "derive",
        "left_column_id": parent_columns["value"],
        "right_column_id": parent_columns["other"],
        "operator": "add",
        "name": "score",
    }
    first = datasets.transform(parent["dataset_version_id"], derive_operation)
    second = datasets.transform(parent["dataset_version_id"], derive_operation)
    first_columns = {
        item["source_name"]: item["column_id"] for item in first["columns"]
    }
    second_columns = {
        item["source_name"]: item["column_id"] for item in second["columns"]
    }
    assert first_columns["score"] == second_columns["score"]
    assert first_columns["value"] == parent_columns["value"]
    assert [
        row["row_locator"]
        for row in datasets.preview(first["dataset_version_id"])["rows"]
    ] == [
        row["row_locator"]
        for row in datasets.preview(second["dataset_version_id"])["rows"]
    ]
    assert datasets.preview(parent["dataset_version_id"])["rows"] == parent_rows


def test_all_approved_bounded_transforms_and_cardinality_lineage(
    tmp_path: Path,
) -> None:
    _, datasets, _ = services(tmp_path)
    parent = datasets.import_inline(
        workspace_id="ws_default",
        name="transforms",
        records=[
            {"group": "a", "value": 1, "other": 10, "category": "x"},
            {"group": "a", "value": None, "other": 20, "category": "y"},
            {"group": "b", "value": 3, "other": 30, "category": "x"},
        ],
    )
    columns = {item["source_name"]: item["column_id"] for item in parent["columns"]}
    operations = [
        {
            "type": "filter",
            "column_id": columns["category"],
            "operator": "in",
            "value": ["x"],
        },
        {"type": "select", "column_ids": [columns["group"], columns["value"]]},
        {"type": "rename", "mapping": {columns["value"]: "renamed"}},
        {
            "type": "derive",
            "left_column_id": columns["other"],
            "value": 2,
            "operator": "multiply",
            "name": "twice",
        },
        {"type": "sort", "column_ids": [columns["other"]], "descending": True},
        {"type": "cast", "column_id": columns["other"], "target_type": "float"},
        {"type": "impute", "column_id": columns["value"], "method": "mean"},
        {
            "type": "aggregate",
            "group_by": [columns["group"]],
            "metrics": [
                {"name": "total", "column_id": columns["other"], "function": "sum"}
            ],
        },
        {
            "type": "melt",
            "id_vars": [columns["group"]],
            "value_vars": [columns["value"], columns["other"]],
        },
        {
            "type": "pivot",
            "index": [columns["group"]],
            "columns": columns["category"],
            "values": columns["other"],
            "function": "sum",
        },
    ]
    results = [
        datasets.transform(parent["dataset_version_id"], operation)
        for operation in operations
    ]
    assert all(
        result["shape"]["rows"] <= datasets.settings.max_import_rows
        for result in results
    )
    for result in results:
        assert datasets.metadata.get_row_lineage(result["dataset_version_id"])

    right = datasets.import_inline(
        workspace_id="ws_default",
        name="right",
        records=[{"group": "a", "label": "A"}, {"group": "b", "label": "B"}],
    )
    right_columns = {
        item["source_name"]: item["column_id"] for item in right["columns"]
    }
    joined = datasets.transform(
        parent["dataset_version_id"],
        {
            "type": "join",
            "right_version_id": right["dataset_version_id"],
            "left_on": [columns["group"]],
            "right_on": [right_columns["group"]],
            "how": "left",
        },
    )
    appended = datasets.transform(
        parent["dataset_version_id"],
        {"type": "append", "right_version_id": parent["dataset_version_id"]},
    )
    assert joined["shape"]["rows"] == 3
    assert appended["shape"]["rows"] == 6
    assert datasets.metadata.get_row_lineage(joined["dataset_version_id"])
    assert datasets.metadata.get_row_lineage(appended["dataset_version_id"])


def test_transform_contract_rejects_unsupported_alias_before_loading_dataset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, datasets, _ = services(tmp_path)

    def unexpected_load(*_: object, **__: object) -> None:
        raise AssertionError("contract validation must precede dataset loading")

    monkeypatch.setattr(datasets, "_frame", unexpected_load)
    with pytest.raises(ValueError, match="allowed shape"):
        datasets.transform(
            "dsv_missing",
            {
                "type": "impute",
                "column_id": "col_a",
                "method": "constant",
                "value": 0,
            },
        )


def test_profile_is_duckdb_native_and_returns_only_bounded_aggregates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, datasets, _ = services(tmp_path, max_response_surface_rows=3)
    version = datasets.import_inline(
        workspace_id="ws_default",
        name="large profile",
        records=[
            {"group name": f"g-{index % 7}", "value": index} for index in range(2_000)
        ],
    )

    def forbid_whole_relation_fetch(*_: object, **__: object) -> None:
        raise AssertionError("profile must not fetch or convert the whole relation")

    monkeypatch.setattr(datasets, "_frame", forbid_whole_relation_fetch)
    monkeypatch.setattr(
        datasets.analytics, "export_relation_parquet", forbid_whole_relation_fetch
    )
    profile = datasets.profile(version["dataset_version_id"])

    assert profile["row_count"] == 2_000
    assert len(profile["columns"]) <= datasets.settings.max_import_columns
    categorical = next(
        item for item in profile["columns"] if item["name"] == "group name"
    )
    assert len(categorical["top_values"]) == 3
    assert all(set(item) == {"value", "count"} for item in categorical["top_values"])


@pytest.mark.parametrize(
    "boundary",
    ["source_receipt", "normalized_receipt", "duckdb_post", "sqlite_publish"],
)
def test_import_compensates_every_cross_store_publication_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    _, datasets, _ = services(tmp_path / boundary)
    original_register_artifact = datasets.metadata.register_import_artifact
    original_register_dataset = datasets.analytics.register_dataset

    if boundary in {"source_receipt", "normalized_receipt"}:
        target_stage = "source" if boundary == "source_receipt" else "normalized"

        def fail_after_receipt(
            operation_id: str, artifact: object, *, stage: str
        ) -> dict[str, object]:
            result = original_register_artifact(operation_id, artifact, stage=stage)
            if stage == target_stage:
                raise RuntimeError(f"injected {boundary} failure")
            return result

        monkeypatch.setattr(
            datasets.metadata, "register_import_artifact", fail_after_receipt
        )
    elif boundary == "duckdb_post":

        def fail_after_duckdb(**kwargs: object) -> str:
            original_register_dataset(**kwargs)
            raise RuntimeError("injected duckdb_post failure")

        monkeypatch.setattr(datasets.analytics, "register_dataset", fail_after_duckdb)
    else:

        def fail_sqlite_publish(**_: object) -> dict[str, object]:
            raise RuntimeError("injected sqlite_publish failure")

        monkeypatch.setattr(
            datasets.metadata, "publish_dataset_version", fail_sqlite_publish
        )

    with pytest.raises(RuntimeError, match=f"injected {boundary}"):
        datasets.import_bytes(
            workspace_id="ws_default",
            name="boundary",
            filename="boundary.csv",
            payload=b"group,value\nA,1\nB,2\n",
        )

    operation = datasets.metadata.list_import_operations(workspace_id="ws_default")[0]
    assert operation["status"] == "failed"
    assert datasets.metadata.list_dataset_versions(workspace_id="ws_default") == []
    assert datasets.analytics.registry_status()["datasets"] == 0
    receipts = datasets.metadata.list_import_artifacts(operation["import_operation_id"])
    if receipts:
        assert all(
            receipt["availability_state"]
            == (
                "present"
                if receipt["stage"] in {"source", "source_manifest"}
                else "quarantined"
            )
            for receipt in receipts
        )

    monkeypatch.undo()
    retry = datasets.import_bytes(
        workspace_id="ws_default",
        name="boundary retry",
        filename="boundary.csv",
        payload=b"group,value\nA,1\nB,2\n",
    )
    assert datasets.analytics.registry_status()["datasets"] == 1
    assert (
        datasets.metadata.get_dataset(retry["dataset_id"])["current_version_id"]
        == retry["dataset_version_id"]
    )


def test_failed_duckdb_compensation_is_catalogued_for_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, datasets, _ = services(tmp_path)

    def fail_publish(**_: object) -> dict[str, object]:
        raise RuntimeError("injected SQLite failure")

    def fail_cleanup(*_: object, **__: object) -> bool:
        raise RuntimeError("injected cleanup failure")

    monkeypatch.setattr(datasets.metadata, "publish_dataset_version", fail_publish)
    monkeypatch.setattr(datasets.analytics, "quarantine_dataset", fail_cleanup)
    with pytest.raises(RuntimeError, match="injected SQLite"):
        datasets.import_inline(
            workspace_id="ws_default", name="recovery", records=[{"value": 1}]
        )

    operation = datasets.metadata.list_import_operations(workspace_id="ws_default")[0]
    assert operation["status"] == "recovery_required"
    assert operation["error_code"] == "dataset_publication_recovery_required"
    error = json.loads(operation["error_json"])
    assert error["dataset_version_id"].startswith("dsv_")
    assert error["duckdb_relation_key"].startswith("ds_")
    assert datasets.metadata.list_dataset_versions(workspace_id="ws_default") == []
    assert datasets.analytics.registry_status()["datasets"] == 1


def test_two_independent_publishers_have_one_cas_winner_and_quarantine_loser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, first, _ = services(tmp_path)
    parent = first.import_inline(
        workspace_id="ws_default", name="race", records=[{"value": 1}, {"value": 2}]
    )
    _, second, _ = services(tmp_path)
    value_id = next(
        item["column_id"]
        for item in parent["columns"]
        if item["source_name"] == "value"
    )
    barrier = threading.Barrier(2)
    original = first.analytics.__class__.register_dataset

    def synchronize_after_registration(self: object, **kwargs: object) -> str:
        relation = original(self, **kwargs)
        barrier.wait(timeout=10)
        return relation

    monkeypatch.setattr(
        first.analytics.__class__, "register_dataset", synchronize_after_registration
    )
    operation = {
        "type": "derive",
        "left_column_id": value_id,
        "value": 1,
        "operator": "add",
        "name": "derived",
    }
    results: list[dict[str, object]] = []
    failures: list[BaseException] = []

    def publish(service: object) -> None:
        try:
            results.append(service.transform(parent["dataset_version_id"], operation))
        except (
            BaseException
        ) as exc:  # captured for deterministic cross-thread assertion
            failures.append(exc)

    threads = [
        threading.Thread(target=publish, args=(service,)) for service in (first, second)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert all(not thread.is_alive() for thread in threads)
    assert len(results) == 1
    assert len(failures) == 1
    assert "revision conflict" in str(failures[0])
    dataset = first.metadata.get_dataset(parent["dataset_id"])
    assert dataset is not None
    assert dataset["current_version_id"] == results[0]["dataset_version_id"]
    operations = [
        item
        for item in first.metadata.list_import_operations(workspace_id="ws_default")
        if item["operation_type"] == "transform"
    ]
    assert sorted(item["status"] for item in operations) == ["completed", "failed"]
    assert first.analytics.registry_status()["datasets"] == 2  # parent plus winner


def test_metadata_rejects_receipts_and_parents_owned_by_other_operations(
    tmp_path: Path,
) -> None:
    _, datasets, artifacts = services(tmp_path)
    operation = datasets.metadata.create_import_operation(
        workspace_id="ws_default",
        operation_type="import",
        dataset_id="ds_hostile",
        expected_dataset_revision=1,
    )
    unclaimed = artifacts.put_bytes(b"x\n1\n", kind="source", media_type="text/csv")
    with pytest.raises(ValueError, match="source artifact.*import operation"):
        datasets.metadata.register_source(
            {
                "workspace_id": "ws_default",
                "kind": "csv",
                "original_filename": "x.csv",
                "media_type": "text/csv",
                "detected_format": "csv",
                "size_bytes": unclaimed.byte_size,
                "sha256": unclaimed.sha256,
                "artifact_id": unclaimed.artifact_id,
                "import_operation_id": operation["import_operation_id"],
            }
        )

    first = datasets.import_inline(
        workspace_id="ws_default", name="first", records=[{"value": 1}]
    )
    second = datasets.import_inline(
        workspace_id="ws_default", name="second", records=[{"value": 2}]
    )
    first_source = datasets.metadata.get_source(
        next(
            item["source_id"]
            for item in datasets.metadata.list_import_operations(
                workspace_id="ws_default"
            )
            if item["dataset_id"] == first["dataset_id"]
        )
    )
    second_source = datasets.metadata.get_source(
        next(
            item["source_id"]
            for item in datasets.metadata.list_import_operations(
                workspace_id="ws_default"
            )
            if item["dataset_id"] == second["dataset_id"]
        )
    )
    assert first_source is not None and second_source is not None
    with pytest.raises(ValueError, match="source manifest.*import operation"):
        datasets.metadata.set_source_manifest(
            first_source["source_id"], second_source["manifest_artifact_id"]
        )

    _, hostile_frame = datasets._frame(second["dataset_version_id"])
    with pytest.raises(ValueError, match="parent dataset version ownership"):
        datasets._import_frame(
            workspace_id="ws_default",
            name="hostile child",
            filename="derived.parquet",
            kind="parquet",
            media_type="application/vnd.apache.parquet",
            source_bytes=None,
            frame=hostile_frame,
            parent_version_id=second["dataset_version_id"],
            operation={"type": "derive", "parameters": {}},
            dataset_id=first["dataset_id"],
            allow_internal_row_locator=True,
        )
    assert (
        datasets.metadata.get_dataset(first["dataset_id"])["current_version_id"]
        == first["dataset_version_id"]
    )


def test_cross_workspace_join_requires_same_workspace_contract(tmp_path: Path) -> None:
    workspaces, datasets, _ = services(tmp_path)
    other_workspace = workspaces.create("other")
    left = datasets.import_inline(
        workspace_id="ws_default", name="left", records=[{"key": 1}]
    )
    right = datasets.import_inline(
        workspace_id=other_workspace["workspace_id"], name="right", records=[{"key": 1}]
    )
    left_key = next(
        item["column_id"] for item in left["columns"] if item["source_name"] == "key"
    )
    right_key = next(
        item["column_id"] for item in right["columns"] if item["source_name"] == "key"
    )
    with pytest.raises(ValueError, match="cross-workspace"):
        datasets.transform(
            left["dataset_version_id"],
            {
                "type": "join",
                "right_version_id": right["dataset_version_id"],
                "left_on": [left_key],
                "right_on": [right_key],
            },
        )


def test_transform_cardinality_width_type_and_value_adversaries(tmp_path: Path) -> None:
    _, datasets, _ = services(tmp_path)
    left = datasets.import_inline(
        workspace_id="ws_default",
        name="bounded transforms",
        records=[
            {
                "key": "same",
                "group": f"g{index}",
                "category": f"c{index}",
                "value": index,
            }
            for index in range(4)
        ],
    )
    right = datasets.import_inline(
        workspace_id="ws_default",
        name="right",
        records=[
            {"key": "same", "group": "x", "category": "x", "value": index}
            for index in range(4)
        ],
    )
    columns = {item["source_name"]: item["column_id"] for item in left["columns"]}
    right_columns = {
        item["source_name"]: item["column_id"] for item in right["columns"]
    }
    original_settings = datasets.settings

    datasets.settings = Settings.from_root(
        original_settings.state_root,
        backup_root=original_settings.backup_root,
        max_import_rows=8,
        max_import_columns=4,
        max_import_cells=32,
    )
    with pytest.raises(ValueError, match="join result exceeds row limit"):
        datasets.transform(
            left["dataset_version_id"],
            {
                "type": "join",
                "right_version_id": right["dataset_version_id"],
                "left_on": [columns["key"]],
                "right_on": [right_columns["key"]],
            },
        )
    with pytest.raises(ValueError, match="pivot result exceeds column limit"):
        datasets.transform(
            left["dataset_version_id"],
            {
                "type": "pivot",
                "index": [columns["group"]],
                "columns": columns["category"],
                "values": columns["value"],
                "function": "sum",
            },
        )

    datasets.settings = Settings.from_root(
        original_settings.state_root,
        backup_root=original_settings.backup_root,
        max_import_rows=3,
        max_import_columns=10,
        max_import_cells=30,
    )
    with pytest.raises(ValueError, match="aggregate result exceeds row limit"):
        datasets.transform(
            left["dataset_version_id"],
            {
                "type": "aggregate",
                "group_by": [columns["group"]],
                "metrics": [
                    {"name": "total", "column_id": columns["value"], "function": "sum"}
                ],
            },
        )
    with pytest.raises(ValueError, match="melt result exceeds row limit"):
        datasets.transform(
            left["dataset_version_id"],
            {
                "type": "melt",
                "id_vars": [columns["group"]],
                "value_vars": [columns["category"], columns["value"]],
            },
        )

    datasets.settings = original_settings
    string_right = datasets.import_inline(
        workspace_id="ws_default",
        name="string right",
        records=[{"key": "x", "group": "x", "category": "x", "value": "not-an-int"}],
    )
    with pytest.raises(ValueError, match="identical physical types"):
        datasets.transform(
            left["dataset_version_id"],
            {"type": "append", "right_version_id": string_right["dataset_version_id"]},
        )
    for operation, message in (
        (
            {
                "type": "derive",
                "left_column_id": columns["key"],
                "value": 1,
                "operator": "add",
                "name": "bad",
            },
            "derive operands",
        ),
        (
            {"type": "cast", "column_id": columns["key"], "target_type": "integer"},
            "cast values",
        ),
        (
            {
                "type": "filter",
                "column_id": columns["key"],
                "operator": "gt",
                "value": 1,
            },
            "filter value",
        ),
    ):
        with pytest.raises(ValueError, match=message):
            datasets.transform(left["dataset_version_id"], operation)
    assert datasets.preview(left["dataset_version_id"], limit=10)["total"] == 4


def _xlsx_with_extra_member(payload: bytes, name: str, content: bytes) -> bytes:
    result = BytesIO()
    with (
        zipfile.ZipFile(BytesIO(payload)) as source,
        zipfile.ZipFile(result, "w", compression=zipfile.ZIP_DEFLATED) as target,
    ):
        for member in source.infolist():
            target.writestr(member.filename, source.read(member.filename))
        target.writestr(name, content)
    return result.getvalue()


@pytest.mark.parametrize(
    ("member", "content", "message", "overrides"),
    [
        ("../escape.xml", b"x", "unsafe path", {}),
        ("xl/externalLinks/link1.xml", b"<externalLink/>", "external links", {}),
        ("xl/vbaProject.bin", b"macro", "macros", {}),
        (
            "xl/worksheets/compressed.xml",
            b"x" * 20_000,
            "compression ratio",
            {"max_archive_compression_ratio": 2},
        ),
    ],
)
def test_xlsx_archive_adversaries_are_rejected_before_workbook_load(
    tmp_path: Path,
    member: str,
    content: bytes,
    message: str,
    overrides: dict[str, int],
) -> None:
    _, datasets, _ = services(tmp_path / member.replace("/", "_"), **overrides)
    with pytest.raises(ValueError, match=message):
        datasets.import_bytes(
            workspace_id="ws_default",
            name="hostile xlsx",
            filename="misleading.bin",
            payload=_xlsx_with_extra_member(xlsx_bytes(), member, content),
        )
