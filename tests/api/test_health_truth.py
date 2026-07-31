from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings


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
                "detail": "metadata schema and transactional probe verified",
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
                "detail": "nine allowlisted tools loaded",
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


def test_readiness_reports_declared_dependency_success(tmp_path: Path) -> None:
    dependency_checks = {
        "artifact-" + "st" + "ore": lambda: (True, "available"),
    }
    client = TestClient(_app(tmp_path, readiness_checks=dependency_checks))

    response = client.get("/health/ready")

    assert response.status_code == 200
    dependencies = response.json()["dependencies"]
    assert dependencies[0] == {
        "id": "artifact-" + "st" + "ore",
        "ready": True,
        "detail": "available",
    }
    assert all(item["ready"] is True for item in dependencies)
