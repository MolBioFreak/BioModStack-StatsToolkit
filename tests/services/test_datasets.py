from __future__ import annotations

from io import BytesIO
from pathlib import Path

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
