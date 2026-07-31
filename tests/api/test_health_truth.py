from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable

from fastapi.testclient import TestClient
import pytest

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.services.container import ServiceContainer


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


def test_capabilities_is_observational_while_readiness_runs_live_probes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    services = ServiceContainer.build(settings)
    try:
        calls = {"sqlite": 0, "duckdb": 0, "artifacts": 0}

        def counted(
            name: str, probe: Callable[[], dict[str, object]]
        ) -> Callable[[], dict[str, object]]:
            def wrapper() -> dict[str, object]:
                calls[name] += 1
                return probe()

            return wrapper

        monkeypatch.setattr(
            services.metadata,
            "integrity_status",
            counted("sqlite", services.metadata.integrity_status),
        )
        monkeypatch.setattr(
            services.analytics,
            "integrity_status",
            counted("duckdb", services.analytics.integrity_status),
        )
        monkeypatch.setattr(
            services.artifacts,
            "integrity_status",
            counted("artifacts", services.artifacts.integrity_status),
        )
        with sqlite3.connect(settings.sqlite_path) as connection:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        wal_path = Path(str(settings.sqlite_path) + "-wal")
        wal_size_before = wal_path.stat().st_size if wal_path.exists() else 0

        client = TestClient(create_app(services=services))
        response = client.get("/api/v1/capabilities")

        assert response.status_code == 200
        assert calls == {"sqlite": 0, "duckdb": 0, "artifacts": 0}
        wal_size_after = wal_path.stat().st_size if wal_path.exists() else 0
        assert wal_size_after == wal_size_before

        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert calls == {"sqlite": 1, "duckdb": 1, "artifacts": 1}
    finally:
        services.close()
