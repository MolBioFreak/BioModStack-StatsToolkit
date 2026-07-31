from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings


SOURCE_REVISION = "0123456789abcdef0123456789abcdef01234567"
IMAGE_DIGEST = "sha256:" + "89abcdef" * 8


def client_for(tmp_path: Path) -> TestClient:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    return TestClient(create_app(settings=settings))


def test_legacy_execution_is_durable_attributed_queryable_and_reloadable(
    tmp_path: Path,
) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    with TestClient(create_app(settings=settings)) as first:
        response = first.post(
            "/api/v1/tools/models.simple_ols/execute",
            json={"x_values": [1, 2, 3, 4], "y_values": [3, 5, 7, 9.2]},
        )
        assert response.status_code == 200, response.text
        created = response.json()
        assert created["api_version"] == "v1"
        assert created["tool_id"] == "models.simple_ols"
        assert created["result"]["method"] == "statsmodels_ols"
        assert created["run_id"].startswith("run_")
        assert created["workspace_id"] == "ws_default"
        assert created["status"] == "completed"
        assert created["provenance"]["kernel"]["module"].endswith("tools.models.linear")
        assert created["provenance"]["engine"]["package"] == "statsmodels"
        assert created["provenance"]["runtime"]["source_revision"] == SOURCE_REVISION
        assert created["provenance"]["runtime"]["image_digest"] == IMAGE_DIGEST
        assert created["parameters"]["intercept"]["source"] == "method_fixed"
        assert created["parameters"]["missing_policy"]["value"] == "error"
        assert created["storage_receipt"]["artifact_id"].startswith("art_")

        inputs = first.get(f"/api/v1/runs/{created['run_id']}/inputs/x_values?limit=10")
        assert inputs.status_code == 200
        assert [row["value"] for row in inputs.json()["rows"]] == [1, 2, 3, 4]
        fitted = first.get(f"/api/v1/runs/{created['run_id']}/outputs/fitted?limit=10")
        assert fitted.status_code == 200
        assert len(fitted.json()["rows"]) == 4

        canonical = first.get(
            f"/api/v1/artifacts/{created['storage_receipt']['artifact_id']}"
        )
        assert canonical.status_code == 200
        assert "storage_receipt" not in json.loads(canonical.content)

    with TestClient(create_app(settings=settings)) as reopened:
        detail = reopened.get(f"/api/v1/runs/{created['run_id']}")
        assert detail.status_code == 200, detail.text
        persisted = detail.json()
        for key in (
            "run_id",
            "workspace_id",
            "status",
            "result",
            "parameters",
            "provenance",
            "storage_receipt",
        ):
            assert persisted[key] == created[key]
        assert persisted["provenance"]["runtime"]["source_revision"] == SOURCE_REVISION
        assert persisted["provenance"]["runtime"]["image_digest"] == IMAGE_DIGEST
        events = reopened.get(f"/api/v1/runs/{created['run_id']}/events").json()
        assert [event["new_status"] for event in events["events"]] == [
            "accepted",
            "validating",
            "prepared",
            "running",
            "materializing",
            "completed",
        ]


def test_run_provenance_is_bound_to_validated_startup_settings(
    tmp_path: Path, monkeypatch
) -> None:
    settings = Settings.from_root(
        tmp_path / "state",
        backup_root=tmp_path / "backups",
        source_revision=SOURCE_REVISION,
        image_digest=IMAGE_DIGEST,
    )
    application = create_app(settings=settings)
    monkeypatch.setenv("BMS_STATS_SOURCE_REVISION", "f" * 40)
    monkeypatch.setenv("BMS_STATS_IMAGE_DIGEST", "sha256:" + "e" * 64)

    with TestClient(application) as client:
        created = client.post(
            "/api/v1/tools/inference.one_sample_t/execute",
            json={"values": [9, 10, 11, 12], "population_mean": 10},
        ).json()

    assert created["provenance"]["runtime"]["source_revision"] == SOURCE_REVISION
    assert created["provenance"]["runtime"]["image_digest"] == IMAGE_DIGEST


def test_all_nine_allowlisted_examples_persist_without_changing_kernel_results(
    tmp_path: Path,
) -> None:
    with client_for(tmp_path) as client:
        tools = client.get("/api/v1/tools").json()["tools"]
        assert len(tools) == 9
        run_ids: set[str] = set()
        for tool in tools:
            detail = client.get(tool["contract_url"]).json()
            executed = client.post(tool["execute_url"], json=detail["example_request"])
            assert executed.status_code == 200, (tool["id"], executed.text)
            payload = executed.json()
            assert payload["result"]["method_version"] == "1.0.0"
            assert payload["status"] == "completed"
            assert payload["run_id"] not in run_ids
            run_ids.add(payload["run_id"])
        history = client.get("/api/v1/runs?limit=20")
        assert history.status_code == 200
        assert {item["run_id"] for item in history.json()["runs"]} == run_ids


def test_rest_run_history_forwards_inclusive_utc_bounds_and_rejects_invalid_ranges(
    tmp_path: Path,
) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    application = create_app(settings=settings)
    metadata = application.state.services.metadata
    runs = [
        metadata.create_run(
            workspace_id="ws_default",
            tool_id="models.simple_ols",
            tool_version="1.0.0",
            request_hash=str(index) * 64,
            actor="rest",
        )
        for index in range(1, 4)
    ]
    timestamps = (
        "2026-07-31T10:00:00.000000Z",
        "2026-07-31T11:00:00.000000Z",
        "2026-07-31T12:00:00.000000Z",
    )
    with sqlite3.connect(metadata.path) as connection:
        connection.executemany(
            "UPDATE runs SET created_at=? WHERE run_id=?",
            zip(timestamps, (run["run_id"] for run in runs), strict=True),
        )

    with TestClient(application) as client:
        response = client.get(
            "/api/v1/runs",
            params={
                "created_from": "2026-07-31T10:00:00Z",
                "created_to": "2026-07-31T11:00:00Z",
                "offset": 1,
                "limit": 1,
            },
        )
        assert response.status_code == 200, response.text
        assert [item["run_id"] for item in response.json()["runs"]] == [
            runs[0]["run_id"]
        ]

        for params in (
            {"created_from": "2026-07-31T10:00:00+00:00"},
            {
                "created_from": "2026-07-31T12:00:00Z",
                "created_to": "2026-07-31T11:00:00Z",
            },
        ):
            rejected = client.get("/api/v1/runs", params=params)
            assert rejected.status_code == 422


def test_validation_failure_is_a_durable_rejected_run(tmp_path: Path) -> None:
    with client_for(tmp_path) as client:
        response = client.post(
            "/api/v1/tools/inference.one_sample_t/execute",
            json={"values": [10, 10], "population_mean": 10},
        )
        assert response.status_code == 422
        error = response.json()
        assert error["run_id"].startswith("run_")
        assert error["status"] == "rejected"
        detail = client.get(f"/api/v1/runs/{error['run_id']}")
        assert detail.status_code == 200
        assert detail.json()["status"] == "rejected"
        assert detail.json()["error"]["code"] == "validation_error"


def test_completed_runtime_and_admission_rejections_expose_stored_deployment_identity(
    tmp_path: Path, monkeypatch
) -> None:
    settings = Settings.from_root(
        tmp_path / "state",
        backup_root=tmp_path / "backups",
        source_revision=SOURCE_REVISION,
        image_digest=IMAGE_DIGEST,
    )
    with TestClient(create_app(settings=settings)) as first:
        completed = first.post(
            "/api/v1/runs",
            json={
                "workspace_id": "ws_default",
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [9, 10, 11], "population_mean": 10},
            },
        ).json()
        runtime_rejected = first.post(
            "/api/v1/runs",
            json={
                "workspace_id": "ws_default",
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [10, 10], "population_mean": 10},
            },
        ).json()
        admission_rejected = first.post(
            "/api/v1/runs",
            json={
                "workspace_id": "ws_default",
                "tool_id": "unknown.tool",
                "inputs": {},
            },
        ).json()
        assert runtime_rejected["status"] == "rejected"
        assert admission_rejected["status"] == "rejected"

    monkeypatch.setenv("BMS_STATS_SOURCE_REVISION", "f" * 40)
    monkeypatch.setenv("BMS_STATS_IMAGE_DIGEST", "sha256:" + "e" * 64)
    expected = {
        "source_revision": SOURCE_REVISION,
        "image_digest": IMAGE_DIGEST,
    }
    with TestClient(create_app(settings=settings)) as reopened:
        listed = {
            item["run_id"]: item
            for item in reopened.get("/api/v1/runs?limit=10").json()["runs"]
        }
        for created in (completed, runtime_rejected, admission_rejected):
            detail = reopened.get(f"/api/v1/runs/{created['run_id']}").json()
            assert detail["deployment"] == expected
            assert listed[created["run_id"]]["deployment"] == expected
            if detail["status"] == "rejected":
                assert detail["provenance"]["runtime"] == expected


def test_accepted_and_early_recovery_envelopes_do_not_invent_deployment(
    tmp_path: Path,
) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    application = create_app(settings=settings)
    metadata = application.state.services.metadata
    accepted = metadata.create_run(
        workspace_id="ws_default",
        tool_id="inference.one_sample_t",
        tool_version="1.0.0",
        request_hash="a" * 64,
        actor="test",
    )

    with TestClient(application) as client:
        response = client.get(f"/api/v1/runs/{accepted['run_id']}")
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "accepted"
        assert response.json()["deployment"] is None

        with sqlite3.connect(metadata.path) as connection:
            connection.execute(
                "UPDATE runs SET created_at=? WHERE run_id=?",
                ("2000-01-01T00:00:00.000000Z", accepted["run_id"]),
            )
        reconciliation = application.state.services.reconciler.reconcile()
        assert reconciliation["recovery_required_ids"] == [accepted["run_id"]]

        recovery = client.get(f"/api/v1/runs/{accepted['run_id']}")
        assert recovery.status_code == 200, recovery.text
        payload = recovery.json()
        assert payload["status"] == "recovery_required"
        assert payload["deployment"] is None
        assert payload["recovery"] == {
            "summary": "Recorded execution evidence requires operator recovery.",
            "explanation": "Execution stopped before result materialization began.",
        }


def test_idempotency_replays_across_independent_app_instances_and_conflicts(
    tmp_path: Path,
) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    body = {
        "workspace_id": "ws_default",
        "tool_id": "inference.one_sample_t",
        "inputs": {"values": [9, 10, 11, 12], "population_mean": 10},
    }
    with TestClient(create_app(settings=settings)) as first:
        created = first.post(
            "/api/v1/runs", json=body, headers={"Idempotency-Key": "same-key"}
        )
        assert created.status_code == 200, created.text
        run_id = created.json()["run_id"]

    with TestClient(create_app(settings=settings)) as second:
        replay = second.post(
            "/api/v1/runs", json=body, headers={"Idempotency-Key": "same-key"}
        )
        assert replay.status_code == 200
        assert replay.json()["run_id"] == run_id
        conflict_body = {
            **body,
            "inputs": {"values": [8, 9, 12], "population_mean": 10},
        }
        conflict = second.post(
            "/api/v1/runs",
            json=conflict_body,
            headers={"Idempotency-Key": "same-key"},
        )
        assert conflict.status_code == 409
        assert (
            conflict.json()["detail"] == "idempotency key reused with different request"
        )
        assert len(second.get("/api/v1/runs").json()["runs"]) == 1


def test_mixed_inline_and_dataset_authority_is_rejected_before_admission(
    tmp_path: Path,
) -> None:
    mixed = {
        "workspace_id": "ws_default",
        "dataset_version_id": "dsv_conflicting_authority",
        "tool_id": "inference.one_sample_t",
        "inputs": {"values": [9, 10, 11], "population_mean": 10},
        "variables": {"values": ["col_values"]},
    }
    valid_inline = {
        "workspace_id": "ws_default",
        "tool_id": "inference.one_sample_t",
        "inputs": {"values": [9, 10, 11], "population_mean": 10},
    }

    with client_for(tmp_path) as client:
        validation = client.post("/api/v1/runs/validate", json=mixed)
        assert validation.status_code == 422
        assert validation.json() == {
            "detail": "inputs and dataset_version_id are mutually exclusive"
        }

        rejected = client.post(
            "/api/v1/runs",
            json=mixed,
            headers={"Idempotency-Key": "authority-key"},
        )
        assert rejected.status_code == 422
        assert rejected.json() == {
            "detail": "inputs and dataset_version_id are mutually exclusive"
        }
        assert client.get("/api/v1/runs").json()["runs"] == []

        admitted = client.post(
            "/api/v1/runs",
            json=valid_inline,
            headers={"Idempotency-Key": "authority-key"},
        )
        assert admitted.status_code == 200, admitted.text

        repeated_mixed = client.post(
            "/api/v1/runs",
            json=mixed,
            headers={"Idempotency-Key": "authority-key"},
        )
        assert repeated_mixed.status_code == 422
        assert repeated_mixed.json() == rejected.json()
        assert [
            item["run_id"] for item in client.get("/api/v1/runs").json()["runs"]
        ] == [admitted.json()["run_id"]]


def test_validate_only_does_not_create_a_run_and_rerun_creates_lineage(
    tmp_path: Path,
) -> None:
    body = {
        "workspace_id": "ws_default",
        "tool_id": "inference.welch_t",
        "inputs": {"group1": [1, 2, 3], "group2": [4, 5, 7]},
    }
    with client_for(tmp_path) as client:
        validation = client.post("/api/v1/runs/validate", json=body)
        assert validation.status_code == 200
        assert validation.json()["valid"] is True
        assert validation.json()["parameters"]["alpha"]["source"] == "defaulted"
        assert client.get("/api/v1/runs").json()["runs"] == []

        original = client.post("/api/v1/runs", json=body).json()
        rerun = client.post(f"/api/v1/runs/{original['run_id']}/rerun")
        assert rerun.status_code == 200
        assert rerun.json()["run_id"] != original["run_id"]
        lineage = client.get(f"/api/v1/runs/{rerun.json()['run_id']}/lineage")
        assert lineage.status_code == 200
        assert lineage.json()["rerun_of_run_id"] == original["run_id"]


def test_get_endpoints_are_observational(tmp_path: Path) -> None:
    with client_for(tmp_path) as client:
        created = client.post(
            "/api/v1/tools/inference.one_sample_t/execute",
            json={"values": [9, 10, 11, 12], "population_mean": 10},
        ).json()
        before = client.get(f"/api/v1/runs/{created['run_id']}/events").json()
        for _ in range(3):
            assert client.get(f"/api/v1/runs/{created['run_id']}").status_code == 200
            assert client.get("/api/v1/runs").status_code == 200
            assert (
                client.get(f"/api/v1/runs/{created['run_id']}/artifacts").status_code
                == 200
            )
        after = client.get(f"/api/v1/runs/{created['run_id']}/events").json()
        assert after == before
