from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
import time

from fastapi.testclient import TestClient

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.persistence.metadata import SCHEMA_VERSION


def _app(tmp_path: Path, *, readiness_checks=None):
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    return create_app(settings=settings, readiness_checks=readiness_checks)


def test_liveness_reports_process_truth_without_dependency_claims(
    tmp_path: Path,
) -> None:
    response = TestClient(_app(tmp_path)).get("/health/live")

    assert response.status_code == 200
    assert response.json() == {
        "status": "alive",
        "service": "BioModStack Stats Toolkit",
        "version": "1.0.0",
    }


def test_default_readiness_truthfully_reports_required_durable_stores(
    tmp_path: Path,
) -> None:
    response = TestClient(_app(tmp_path)).get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "service": "BioModStack Stats Toolkit",
        "version": "1.0.0",
        "dependencies": [
            {
                "id": "sqlite",
                "ready": True,
                "detail": "metadata schema and read-only integrity verified",
            },
            {
                "id": "duckdb",
                "ready": True,
                "detail": "analytical schema and query verified",
            },
            {
                "id": "artifacts",
                "ready": True,
                "detail": "immutable artifact write/read/remove probe verified",
            },
            {
                "id": "reconciliation",
                "ready": True,
                "detail": "startup reconciliation complete",
            },
            {
                "id": "registry",
                "ready": True,
                "detail": "34 allowlisted tools loaded",
            },
        ],
    }


def test_readiness_fails_when_a_declared_dependency_is_not_ready(
    tmp_path: Path,
) -> None:
    dependency_checks = {
        "artifact-" + "st" + "ore": lambda: (False, "not configured"),
    }
    client = TestClient(_app(tmp_path, readiness_checks=dependency_checks))

    response = client.get("/health/ready")

    assert response.status_code == 503
    dependencies = response.json()["dependencies"]
    assert dependencies[0] == {
        "id": "artifact-" + "st" + "ore",
        "ready": False,
        "detail": "not configured",
    }
    assert all(item["ready"] is True for item in dependencies[1:])


def test_capabilities_reports_the_authoritative_metadata_schema_version(
    tmp_path: Path,
) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    with TestClient(create_app(settings=settings)) as client:
        response = client.get("/api/v1/capabilities")

    assert response.status_code == 200
    assert response.json()["persistence"]["sqlite"]["schema_version"] == SCHEMA_VERSION
    assert response.json()["deployment"] == {
        "source_revision": settings.source_revision,
        "image_digest": settings.image_digest,
    }


def test_readiness_coalesces_concurrent_inflight_probes_without_stale_caching(
    tmp_path: Path,
) -> None:
    entered = threading.Event()
    release = threading.Event()
    lock = threading.Lock()
    state: dict[str, object] = {"ok": True, "detail": "available", "calls": 0}

    def slow_probe() -> tuple[bool, str]:
        with lock:
            call_number = int(state["calls"]) + 1
            state["calls"] = call_number
            ok = bool(state["ok"])
            detail = str(state["detail"])
        if call_number == 1:
            entered.set()
            assert release.wait(timeout=5)
        return ok, detail

    application = _app(tmp_path, readiness_checks={"slow-probe": slow_probe})
    client = TestClient(application)

    with ThreadPoolExecutor(max_workers=4) as pool:
        leader = pool.submit(client.get, "/health/ready")
        assert entered.wait(timeout=2)
        joiners = [pool.submit(client.get, "/health/ready") for _ in range(3)]
        time.sleep(0.1)
        with lock:
            assert state["calls"] == 1
        release.set()
        responses = [
            leader.result(timeout=5),
            *(job.result(timeout=5) for job in joiners),
        ]

    assert all(resp.status_code == 200 for resp in responses)
    bodies = [resp.json() for resp in responses]
    assert all(body == bodies[0] for body in bodies)
    assert state["calls"] == 1

    # No stale caching after completion: immediate failure transition must be observed.
    with lock:
        state["ok"] = False
        state["detail"] = "store closed"
    after = client.get("/health/ready")
    assert after.status_code == 503
    assert after.json()["status"] == "not_ready"
    assert after.json()["dependencies"][0] == {
        "id": "slow-probe",
        "ready": False,
        "detail": "store closed",
    }
    assert state["calls"] == 2
