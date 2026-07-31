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


def services(tmp_path: Path):
    from bms_stats_toolkit.services.datasets import DatasetService
    from bms_stats_toolkit.services.workspaces import WorkspaceService

    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backup")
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
