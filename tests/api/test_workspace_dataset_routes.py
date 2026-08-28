from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi.testclient import TestClient
from starlette.types import Message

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


def test_multipart_limit_precedes_form_parsing_for_declared_and_chunked_bodies(
    tmp_path: Path,
) -> None:
    maximum = 256
    application = create_app(
        settings=Settings.from_root(
            tmp_path / "state",
            backup_root=tmp_path / "backups",
            max_upload_bytes=maximum,
        )
    )
    boundary = "bms-boundary"
    payload = (
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="workspace_id"\r\n\r\n'
            "ws_default\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="large.csv"\r\n'
            "Content-Type: text/csv\r\n\r\n"
        ).encode()
        + (b"1,2\n" * 1024)
        + f"\r\n--{boundary}--\r\n".encode()
    )

    async def invoke(*, declared_length: bool) -> tuple[int, int, bytes]:
        chunks = [payload[index : index + 64] for index in range(0, len(payload), 64)]
        reads = 0
        consumed = 0
        messages: list[Message] = []

        async def receive() -> Message:
            nonlocal reads, consumed
            reads += 1
            chunk = chunks.pop(0) if chunks else b""
            consumed += len(chunk)
            return {
                "type": "http.request",
                "body": chunk,
                "more_body": bool(chunks),
            }

        async def send(message: Message) -> None:
            messages.append(message)

        headers = [
            (b"content-type", f"multipart/form-data; boundary={boundary}".encode()),
        ]
        if declared_length:
            headers.append((b"content-length", str(len(payload)).encode()))
        await application(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": "/api/v1/datasets/import",
                "raw_path": b"/api/v1/datasets/import",
                "query_string": b"",
                "headers": headers,
                "client": ("127.0.0.1", 12345),
                "server": ("127.0.0.1", 18181),
            },
            receive,
            send,
        )
        status = next(
            message["status"]
            for message in messages
            if message["type"] == "http.response.start"
        )
        response = b"".join(
            bytes(message.get("body", b""))
            for message in messages
            if message["type"] == "http.response.body"
        )
        assert reads == 0 if declared_length else reads > 0
        return status, consumed, response

    declared_status, declared_consumed, declared_response = asyncio.run(
        invoke(declared_length=True)
    )
    assert declared_status == 413
    assert declared_consumed == 0
    assert (
        json.loads(declared_response)["detail"]
        == "request body exceeds configured maximum"
    )

    chunked_status, chunked_consumed, chunked_response = asyncio.run(
        invoke(declared_length=False)
    )
    assert chunked_status == 413
    assert maximum < chunked_consumed <= maximum + 64
    assert chunked_consumed < len(payload)
    assert (
        json.loads(chunked_response)["detail"]
        == "request body exceeds configured maximum"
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
        request = {
            "schema_version": "1.0",
            "workspace_id": "ws_default",
            "dataset_version_id": dataset["dataset_version_id"],
            "tool_id": "models.simple_ols",
            "variables": {
                "x_values": [columns["x"]],
                "y_values": [columns["y"]],
            },
            "parameters": {"missing_policy": "error"},
        }
        run = client.post(
            "/api/v1/runs",
            json=request,
            headers={"Idempotency-Key": "dataset-original"},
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

        assert payload["dataset_version_id"] == dataset["dataset_version_id"]
        assert payload["request"] == {
            **request,
            "tool_version": "1.0.0",
        }
        assert "inputs" not in payload["request"]

        replay = client.post(
            "/api/v1/runs",
            json=request,
            headers={"Idempotency-Key": "dataset-original"},
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["run_id"] == payload["run_id"]

        request_with_different_provenance = {
            **request,
            "parameters": {},
        }
        conflict = client.post(
            "/api/v1/runs",
            json=request_with_different_provenance,
            headers={"Idempotency-Key": "dataset-original"},
        )
        assert conflict.status_code == 409, conflict.text

        rerun = client.post(
            f"/api/v1/runs/{payload['run_id']}/rerun",
            headers={"Idempotency-Key": "dataset-rerun"},
        )
        assert rerun.status_code == 200, rerun.text
        repeated_rerun = client.post(
            f"/api/v1/runs/{payload['run_id']}/rerun",
            headers={"Idempotency-Key": "dataset-rerun"},
        )
        assert repeated_rerun.status_code == 200, repeated_rerun.text
        assert repeated_rerun.json()["run_id"] == rerun.json()["run_id"]

        rerun_payload = rerun.json()
        assert rerun_payload["rerun_of_run_id"] == payload["run_id"]
        assert rerun_payload["dataset_version_id"] == dataset["dataset_version_id"]
        assert rerun_payload["dataset"] == {
            "dataset_version_id": dataset["dataset_version_id"]
        }
        assert rerun_payload["request"] == payload["request"]
        assert "inputs" not in rerun_payload["request"]
        assert rerun_payload["provenance"] == payload["provenance"]
        assert client.get(f"/api/v1/runs/{rerun_payload['run_id']}/lineage").json() == {
            "run_id": rerun_payload["run_id"],
            "rerun_of_run_id": payload["run_id"],
            "rerun_run_ids": [],
            "dataset_version_id": dataset["dataset_version_id"],
        }

        request_artifact = next(
            item
            for item in client.get(
                f"/api/v1/runs/{rerun_payload['run_id']}/artifacts"
            ).json()["artifacts"]
            if item["kind"] == "request_original"
        )
        persisted_request = client.get(
            f"/api/v1/artifacts/{request_artifact['artifact_id']}"
        ).json()
        assert persisted_request == request
        assert "inputs" not in persisted_request

        second_original = client.post(
            "/api/v1/runs",
            json=request,
            headers={"Idempotency-Key": "dataset-original-second"},
        )
        assert second_original.status_code == 200, second_original.text
        assert second_original.json()["run_id"] != payload["run_id"]
        lineage_conflict = client.post(
            f"/api/v1/runs/{second_original.json()['run_id']}/rerun",
            headers={"Idempotency-Key": "dataset-rerun"},
        )
        assert lineage_conflict.status_code == 409, lineage_conflict.text


def test_inline_rerun_retains_inline_inputs_without_dataset_authority(
    tmp_path: Path,
) -> None:
    with app_client(tmp_path) as client:
        original = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [9, 10, 11], "population_mean": 10},
            },
        )
        assert original.status_code == 200, original.text
        rerun = client.post(f"/api/v1/runs/{original.json()['run_id']}/rerun")
        assert rerun.status_code == 200, rerun.text
        request = rerun.json()["request"]
        assert request["dataset_version_id"] is None
        assert request["inputs"]["values"] == [9, 10, 11]
        assert "variables" not in request
