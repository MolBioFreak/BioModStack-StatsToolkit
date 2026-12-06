from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import inspect
import sqlite3
from pathlib import Path
import threading
import time
from typing import Callable

from fastapi.testclient import TestClient
import pytest

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.persistence.metadata import SCHEMA_VERSION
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
        readiness_calls = {"sqlite": 0, "duckdb": 0, "artifacts": 0}
        integrity_calls = {"sqlite": 0, "duckdb": 0, "artifacts": 0}

        def counted(
            target: dict[str, int], name: str, probe: Callable[[], dict[str, object]]
        ) -> Callable[[], dict[str, object]]:
            def wrapper() -> dict[str, object]:
                target[name] += 1
                return probe()

            return wrapper

        monkeypatch.setattr(
            services.metadata,
            "readiness_status",
            counted(readiness_calls, "sqlite", services.metadata.readiness_status),
        )
        monkeypatch.setattr(
            services.analytics,
            "readiness_status",
            counted(readiness_calls, "duckdb", services.analytics.readiness_status),
        )
        monkeypatch.setattr(
            services.artifacts,
            "readiness_status",
            counted(readiness_calls, "artifacts", services.artifacts.readiness_status),
        )
        monkeypatch.setattr(
            services.metadata,
            "integrity_status",
            counted(integrity_calls, "sqlite", services.metadata.integrity_status),
        )
        monkeypatch.setattr(
            services.analytics,
            "integrity_status",
            counted(integrity_calls, "duckdb", services.analytics.integrity_status),
        )
        monkeypatch.setattr(
            services.artifacts,
            "integrity_status",
            counted(integrity_calls, "artifacts", services.artifacts.integrity_status),
        )
        with sqlite3.connect(settings.sqlite_path) as connection:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        wal_path = Path(str(settings.sqlite_path) + "-wal")
        wal_size_before = wal_path.stat().st_size if wal_path.exists() else 0

        client = TestClient(create_app(services=services))
        response = client.get("/api/v1/capabilities")

        assert response.status_code == 200
        assert readiness_calls == {"sqlite": 0, "duckdb": 0, "artifacts": 0}
        assert integrity_calls == {"sqlite": 0, "duckdb": 0, "artifacts": 0}
        wal_size_after = wal_path.stat().st_size if wal_path.exists() else 0
        assert wal_size_after == wal_size_before

        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert readiness_calls == {"sqlite": 1, "duckdb": 1, "artifacts": 1}
        assert integrity_calls == {"sqlite": 0, "duckdb": 0, "artifacts": 0}
    finally:
        services.close()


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


def test_readiness_is_metadata_read_only_while_snapshot_blocks_application_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings.from_root(
        tmp_path / "state",
        backup_root=tmp_path / "backups",
        write_barrier_timeout_seconds=3,
    )
    services = ServiceContainer.build(settings)
    client = TestClient(create_app(settings=settings, services=services))
    started = threading.Event()

    def reject_readiness_write() -> None:
        raise AssertionError("readiness must not enter the metadata write path")

    def create_workspace() -> dict[str, object]:
        started.set()
        return services.workspaces.create("blocked during snapshot")

    try:
        with sqlite3.connect(settings.sqlite_path) as connection:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            before_probe_rows = connection.execute(
                "SELECT count(*) FROM health_probe"
            ).fetchone()[0]
            before_total_rows = connection.execute(
                "SELECT sum(rows) FROM ("
                "SELECT count(*) AS rows FROM workspaces UNION ALL "
                "SELECT count(*) FROM runs UNION ALL "
                "SELECT count(*) FROM audit_records)"
            ).fetchone()[0]
        before_database = hashlib.sha256(settings.sqlite_path.read_bytes()).hexdigest()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with services.coordination.snapshot():
                writer = pool.submit(create_workspace)
                assert started.wait(timeout=1)
                time.sleep(0.1)
                assert writer.done() is False
                with monkeypatch.context() as readiness_patch:
                    readiness_patch.setattr(
                        services.metadata, "_write", reject_readiness_write
                    )
                    ready = client.get("/health/ready")
                assert ready.status_code == 200
                assert writer.done() is False
                assert (
                    hashlib.sha256(settings.sqlite_path.read_bytes()).hexdigest()
                    == before_database
                )
            created = writer.result(timeout=2)

        assert created["name"] == "blocked during snapshot"
        with sqlite3.connect(settings.sqlite_path) as connection:
            assert (
                connection.execute("SELECT count(*) FROM health_probe").fetchone()[0]
                == before_probe_rows
            )
            after_total_rows = connection.execute(
                "SELECT sum(rows) FROM ("
                "SELECT count(*) AS rows FROM workspaces UNION ALL "
                "SELECT count(*) FROM runs UNION ALL "
                "SELECT count(*) FROM audit_records)"
            ).fetchone()[0]
        assert after_total_rows == before_total_rows + 2
    finally:
        services.close()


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


def test_liveness_is_async_and_blocking_async_routes_run_off_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    services = ServiceContainer.build(settings)
    try:
        application = create_app(settings=settings, services=services)

        def iter_routes(routes: object) -> list[object]:
            collected: list[object] = []
            for route in routes:  # type: ignore[union-attr]
                nested = getattr(route, "routes", None)
                if nested is None:
                    original_router = getattr(route, "original_router", None)
                    nested = getattr(original_router, "routes", None)
                if nested is not None:
                    collected.extend(iter_routes(nested))
                else:
                    collected.append(route)
            return collected

        live_routes = [
            route
            for route in iter_routes(application.routes)
            if getattr(route, "path", None) == "/health/live"
        ]
        assert len(live_routes) == 1
        assert inspect.iscoroutinefunction(live_routes[0].endpoint)

        observed_running_loop: list[bool] = []
        original_create = services.workspaces.create

        def traced_create(name: str, description: str = "") -> dict[str, object]:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                observed_running_loop.append(False)
            else:
                observed_running_loop.append(True)
            return original_create(name, description)

        monkeypatch.setattr(services.workspaces, "create", traced_create)
        with TestClient(application) as client:
            live_resp = client.get("/health/live")
            assert live_resp.status_code == 200
            assert live_resp.json()["status"] == "alive"
            ws_resp = client.post(
                "/api/v1/workspaces", json={"name": "Threadpool check"}
            )
            assert ws_resp.status_code == 201
        assert observed_running_loop == [False]
    finally:
        services.close()
