from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.services.container import ServiceContainer


SOURCE_REVISION = "0123456789abcdef0123456789abcdef01234567"
IMAGE_DIGEST = "sha256:" + "89abcdef" * 8


def settings_for(tmp_path: Path, **overrides: object) -> Settings:
    return Settings.from_root(
        tmp_path / "state",
        backup_root=tmp_path / "backups",
        recovery_grace_seconds=1,
        write_barrier_timeout_seconds=1,
        **overrides,
    )


def backdate_run(settings: Settings, run_id: str) -> None:
    with sqlite3.connect(settings.sqlite_path) as connection:
        connection.execute(
            "UPDATE runs SET created_at='2000-01-01T00:00:00.000000Z' WHERE run_id=?",
            (run_id,),
        )


def completed_run(client: TestClient) -> dict[str, object]:
    response = client.post(
        "/api/v1/runs",
        json={
            "workspace_id": "ws_default",
            "tool_id": "inference.one_sample_t",
            "inputs": {"values": [9, 10, 11, 12], "population_mean": 10},
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_startup_reconciliation_finalizes_only_complete_evidence_and_is_idempotent(
    tmp_path: Path,
) -> None:
    settings = settings_for(tmp_path)
    with TestClient(create_app(settings=settings)) as client:
        complete = completed_run(client)
        services = client.app.state.services
        incomplete = services.metadata.create_run(
            workspace_id="ws_default",
            tool_id="inference.one_sample_t",
            tool_version="1.0.0",
            request_hash="a" * 64,
            actor="test",
        )
    with sqlite3.connect(settings.sqlite_path) as connection:
        connection.execute(
            "UPDATE runs SET status='materializing',completed_at=NULL WHERE run_id=?",
            (complete["run_id"],),
        )
        connection.execute(
            "DELETE FROM run_events WHERE run_id=? AND new_status='completed'",
            (complete["run_id"],),
        )
    backdate_run(settings, str(complete["run_id"]))
    backdate_run(settings, str(incomplete["run_id"]))

    with TestClient(create_app(settings=settings)) as reopened:
        assert reopened.get("/health/ready").status_code == 200
        assert (
            reopened.get(f"/api/v1/runs/{complete['run_id']}").json()["status"]
            == "completed"
        )
        failed = reopened.get(f"/api/v1/runs/{incomplete['run_id']}").json()
        assert failed["status"] == "recovery_required"
        before = reopened.get(f"/api/v1/runs/{incomplete['run_id']}/events").json()
        report = reopened.post("/api/v1/admin/reconcile", json={})
        assert report.status_code == 200, report.text
        assert report.json()["examined"] == 0
        after = reopened.get(f"/api/v1/runs/{incomplete['run_id']}/events").json()
        assert after == before
        serialized = json.dumps(report.json())
        assert str(settings.state_root) not in serialized
        assert str(settings.artifact_root) not in serialized


def test_reconciliation_marks_corrupt_recorded_evidence_recovery_required(
    tmp_path: Path,
) -> None:
    settings = settings_for(tmp_path)
    with TestClient(create_app(settings=settings)) as client:
        created = completed_run(client)
        services = client.app.state.services
        artifact = next(
            item
            for item in services.metadata.list_artifacts_for_run(str(created["run_id"]))
            if item["kind"] == "result"
        )
        path = settings.artifact_root / artifact["relative_path"]
    path.write_bytes(b"tampered")
    with sqlite3.connect(settings.sqlite_path) as connection:
        connection.execute(
            "UPDATE runs SET status='materializing',completed_at=NULL WHERE run_id=?",
            (created["run_id"],),
        )
    backdate_run(settings, str(created["run_id"]))

    with TestClient(create_app(settings=settings)) as reopened:
        detail = reopened.get(f"/api/v1/runs/{created['run_id']}").json()
        assert detail["status"] == "recovery_required"
        assert detail["deployment"] == {
            "source_revision": SOURCE_REVISION,
            "image_digest": IMAGE_DIGEST,
        }
        assert detail["recovery"] == {
            "summary": "Recorded execution evidence requires operator recovery.",
            "explanation": "A persisted result artifact failed integrity verification.",
        }
        event = reopened.get(f"/api/v1/runs/{created['run_id']}/events").json()[
            "events"
        ][-1]
        assert event["event_code"] == "run.recovery_required"
        assert str(settings.state_root) not in event["detail_json"]


def test_backup_preserves_committed_wal_relations_and_artifacts_and_verifies_on_read(
    tmp_path: Path,
) -> None:
    settings = settings_for(tmp_path)
    with TestClient(create_app(settings=settings)) as client:
        created = completed_run(client)
        with sqlite3.connect(settings.sqlite_path) as connection:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            connection.execute(
                "INSERT INTO health_probe VALUES ('wal-only-row','2000-01-01T00:00:00Z')"
            )
        assert (
            settings.sqlite_path.with_name(settings.sqlite_path.name + "-wal")
            .stat()
            .st_size
            > 0
        )

        response = client.post("/api/v1/admin/backups", json={})
        assert response.status_code == 201, response.text
        body = response.json()
        assert set(body) == {"backup_id", "status", "summary"}
        backup_id = body["backup_id"]
        verified = client.get(f"/api/v1/admin/backups/{backup_id}")
        assert verified.status_code == 200, verified.text
        assert verified.json()["status"] == "verified"
        assert verified.json()["summary"]["artifact_count"] > 0
        assert verified.json()["summary"]["relations"]["run_inputs"] > 0

    package = settings.backup_root / backup_id
    manifest_bytes = (package / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    assert (
        hashlib.sha256(manifest_bytes).hexdigest()
        == (package / "manifest.sha256").read_text().strip()
    )
    relative_paths = {item["path"] for item in manifest["files"]}
    assert "stats-metadata.sqlite3" in relative_paths
    assert "stats-analytics.duckdb" in relative_paths
    assert any(path.startswith("artifacts/sha256/") for path in relative_paths)
    with sqlite3.connect(
        f"file:{package / 'stats-metadata.sqlite3'}?mode=ro", uri=True
    ) as connection:
        assert connection.execute(
            "SELECT 1 FROM health_probe WHERE probe_id='wal-only-row'"
        ).fetchone() == (1,)
        assert connection.execute(
            "SELECT status FROM runs WHERE run_id=?", (created["run_id"],)
        ).fetchone() == ("completed",)


def test_interrupted_unsealed_backup_is_not_accepted_and_retry_never_overwrites(
    tmp_path: Path,
) -> None:
    settings = settings_for(tmp_path)
    services = ServiceContainer.build(settings)
    try:
        abandoned = settings.backup_root / ".staging-abandoned"
        abandoned.mkdir(parents=True)
        (abandoned / "manifest.json").write_text("{}")
        first = services.recovery.create_backup()
        second = services.recovery.create_backup()
        assert first["backup_id"] != second["backup_id"]
        assert abandoned.exists()
        assert (
            services.recovery.verify_backup(first["backup_id"])["status"] == "verified"
        )
        assert (
            services.recovery.verify_backup(second["backup_id"])["status"] == "verified"
        )
    finally:
        services.close()


@pytest.mark.parametrize("member", ["artifact", "manifest", "sidecar"])
def test_tampered_backup_is_rejected_before_restore_target_creation(
    tmp_path: Path, member: str
) -> None:
    settings = settings_for(tmp_path)
    services = ServiceContainer.build(settings)
    try:
        services.runs.execute(
            {
                "workspace_id": "ws_default",
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [1, 2, 3], "population_mean": 2},
            }
        )
        backup = services.recovery.create_backup()
        package = settings.backup_root / backup["backup_id"]
        manifest = json.loads((package / "manifest.json").read_bytes())
        if member == "artifact":
            artifact_path = next(
                item["path"]
                for item in manifest["files"]
                if item["path"].startswith("artifacts/")
            )
            (package / artifact_path).write_bytes(b"tampered")
        elif member == "manifest":
            (package / "manifest.json").write_bytes(b"{}")
        else:
            (package / "manifest.sha256").write_text("0" * 64 + "\n")
        target = tmp_path / f"restore-{member}"
        with pytest.raises(RuntimeError, match="backup"):
            services.recovery.restore_backup(backup["backup_id"], target)
        assert not target.exists()
    finally:
        services.close()


def test_restore_materializes_new_isolated_state_and_runs_read_only_acceptance(
    tmp_path: Path,
) -> None:
    settings = settings_for(tmp_path)
    services = ServiceContainer.build(settings)
    try:
        created = services.runs.execute(
            {
                "workspace_id": "ws_default",
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [2, 3, 4], "population_mean": 3},
            }
        )
        backup = services.recovery.create_backup()
        target = tmp_path / "isolated-restore"
        receipt = services.recovery.restore_backup(backup["backup_id"], target)
        assert receipt["status"] == "verified"
        assert receipt["run_acceptance_id"] == created["run_id"]
        assert (target / "stats-metadata.sqlite3").is_file()
        assert (target / "stats-analytics.duckdb").is_file()
        assert (target / "artifacts").is_dir()
        with sqlite3.connect(target / "stats-metadata.sqlite3") as connection:
            restored_run = connection.execute(
                "SELECT source_revision,image_digest,result_artifact_id "
                "FROM runs WHERE run_id=?",
                (created["run_id"],),
            ).fetchone()
            assert restored_run is not None
            assert restored_run[:2] == (SOURCE_REVISION, IMAGE_DIGEST)
            artifact = connection.execute(
                "SELECT relative_path FROM artifacts WHERE artifact_id=?",
                (restored_run[2],),
            ).fetchone()
        assert artifact is not None
        restored_envelope = json.loads(
            (target / "artifacts" / artifact[0]).read_bytes()
        )
        assert (
            restored_envelope["provenance"]["runtime"]["source_revision"]
            == SOURCE_REVISION
        )
        assert (
            restored_envelope["provenance"]["runtime"]["image_digest"] == IMAGE_DIGEST
        )
        with pytest.raises(FileExistsError):
            services.recovery.restore_backup(backup["backup_id"], target)
    finally:
        services.close()


def test_admin_routes_are_private_bounded_and_accept_no_paths_sql_or_query(
    tmp_path: Path,
) -> None:
    settings = settings_for(tmp_path)
    with TestClient(create_app(settings=settings)) as client:
        for route in ("/api/v1/admin/backups", "/api/v1/admin/reconcile"):
            assert client.post(route, json={"path": "/tmp/x"}).status_code == 422
            assert client.post(route, json={"sql": "select 1"}).status_code == 422
            assert client.post(route + "?path=/tmp/x", json={}).status_code == 422
            assert client.post(route, content=b"{" + b"x" * 70_000).status_code == 413
        assert client.get("/api/v1/admin/backups/../state").status_code in {404, 422}

        backup = client.post("/api/v1/admin/backups", json={}).json()
        assert (
            client.get(
                f"/api/v1/admin/backups/{backup['backup_id']}?path=/tmp/x"
            ).status_code
            == 422
        )
        assert os.path.isabs(json.dumps(backup)) is False
