from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings


def app_client(tmp_path: Path) -> TestClient:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    return TestClient(create_app(settings=settings))


def test_workspace_crud_list_is_paginated_and_has_visible_default(
    tmp_path: Path,
) -> None:
    with app_client(tmp_path) as client:
        initial = client.get("/api/v1/workspaces")
        assert initial.status_code == 200
        assert [item["workspace_id"] for item in initial.json()["workspaces"]] == [
            "ws_default"
        ]

        created = client.post(
            "/api/v1/workspaces",
            json={"name": "Process development", "description": "DOE history"},
        )
        assert created.status_code == 201, created.text
        workspace = created.json()
        assert workspace["workspace_id"].startswith("ws_")
        assert workspace["revision"] == 1

        updated = client.patch(
            f"/api/v1/workspaces/{workspace['workspace_id']}",
            json={
                "name": "Process development archive",
                "status": "archived",
                "expected_revision": 1,
            },
        )
        assert updated.status_code == 200
        assert updated.json()["status"] == "archived"
        assert updated.json()["revision"] == 2
        assert (
            client.get(f"/api/v1/workspaces/{workspace['workspace_id']}").json()
            == updated.json()
        )
        assert client.get("/api/v1/workspaces?offset=1&limit=1").json()[
            "workspaces"
        ] == [updated.json()]
        assert client.get("/api/v1/workspaces?limit=501").status_code == 422


def test_dataset_rest_inline_and_file_import_inspection_and_transform(
    tmp_path: Path,
) -> None:
    with app_client(tmp_path) as client:
        imported = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "Inline measurements",
                "records": [
                    {"group": "A", "x": 1.0, "y": 3.0},
                    {"group": "B", "x": 2.0, "y": 5.0},
                    {"group": "A", "x": 3.0, "y": 7.2},
                ],
            },
        )
        assert imported.status_code == 201, imported.text
        dataset = imported.json()
        version_id = dataset["dataset_version_id"]
        assert dataset["source"]["kind"] == "inline"

        file_import = client.post(
            "/api/v1/datasets/import",
            data={"workspace_id": "ws_default", "name": "CSV measurements"},
            files={
                "file": ("measurements.csv", b"group,value\nA,1\nB,2\n", "text/csv")
            },
        )
        assert file_import.status_code == 201, file_import.text
        assert file_import.json()["source"]["sha256"]

        listing = client.get("/api/v1/datasets?workspace_id=ws_default&limit=10")
        assert listing.status_code == 200
        assert len(listing.json()["datasets"]) == 2
        assert (
            client.get(f"/api/v1/datasets/{version_id}").json()["dataset_version_id"]
            == version_id
        )

        schema = client.get(f"/api/v1/datasets/{version_id}/schema")
        assert schema.status_code == 200
        x_column = next(
            item for item in schema.json()["columns"] if item["display_name"] == "x"
        )
        preview = client.get(f"/api/v1/datasets/{version_id}/preview?limit=2")
        assert preview.status_code == 200
        assert preview.json()["total"] == 3
        assert len(preview.json()["rows"]) == 2
        profile = client.get(f"/api/v1/datasets/{version_id}/profile")
        assert profile.status_code == 200
        assert profile.json()["row_count"] == 3

        transformed = client.post(
            f"/api/v1/datasets/{version_id}/transform",
            json={
                "type": "filter",
                "column_id": x_column["column_id"],
                "operator": "gte",
                "value": 2,
            },
        )
        assert transformed.status_code == 201, transformed.text
        assert transformed.json()["parent_version_id"] == version_id
        assert transformed.json()["shape"]["rows"] == 2
        assert (
            client.get(f"/api/v1/datasets/{version_id}/preview?limit=10").json()[
                "total"
            ]
            == 3
        )


def test_canonical_dataset_bound_run_resolves_stable_column_ids(tmp_path: Path) -> None:
    with app_client(tmp_path) as client:
        dataset = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "Regression",
                "records": [
                    {"x": 1.0, "y": 3.0},
                    {"x": 2.0, "y": 5.0},
                    {"x": 3.0, "y": 7.1},
                    {"x": 4.0, "y": 9.0},
                ],
            },
        ).json()
        columns = {
            item["display_name"]: item["column_id"] for item in dataset["columns"]
        }
        run = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "dataset_version_id": dataset["dataset_version_id"],
                "tool_id": "models.simple_ols",
                "variables": {
                    "x_values": [columns["x"]],
                    "y_values": [columns["y"]],
                },
                "parameters": {"missing_policy": "error"},
            },
        )
        assert run.status_code == 200, run.text
        payload = run.json()
        assert payload["dataset"]["dataset_version_id"] == dataset["dataset_version_id"]
        assert payload["result"]["method"] == "statsmodels_ols"
        assert payload["parameters"]["x_values"]["source"] == "dataset_bound"
        selected = client.get(
            f"/api/v1/runs/{payload['run_id']}/inputs/x_values?limit=10"
        ).json()["rows"]
        assert [row["value"] for row in selected] == [1.0, 2.0, 3.0, 4.0]
