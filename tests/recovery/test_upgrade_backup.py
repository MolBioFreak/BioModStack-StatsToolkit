from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3

import duckdb
import pytest

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.services import container as container_module
from bms_stats_toolkit.services.container import ServiceContainer


SOURCE_REVISION = "0123456789abcdef0123456789abcdef01234567"
IMAGE_DIGEST = "sha256:" + "89abcdef" * 8


def _settings(tmp_path: Path) -> Settings:
    return Settings.from_root(
        tmp_path / "state",
        backup_root=tmp_path / "backups",
        source_revision=SOURCE_REVISION,
        image_digest=IMAGE_DIGEST,
    )


def _prepare_schema_three_state(
    settings: Settings,
    *,
    duplicate_artifact_payload: bytes | None = None,
    quarantine_result: bool = False,
) -> str:
    services = ServiceContainer.build(settings)
    try:
        completed = services.runs.execute(
            {
                "workspace_id": "ws_default",
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [9, 10, 11], "population_mean": 10},
            }
        )
        run_id = str(completed["run_id"])
        if quarantine_result:
            result = next(
                receipt
                for receipt in services.metadata.list_artifacts_for_run(run_id)
                if receipt["kind"] == "result"
            )
            services.metadata.set_artifact_availability(
                str(result["artifact_id"]), "quarantined"
            )
        if duplicate_artifact_payload is not None:
            for _ in range(2):
                receipt = services.artifacts.put_bytes(
                    duplicate_artifact_payload,
                    kind="pre-migration-cas-probe",
                    media_type="application/octet-stream",
                )
                services.metadata.register_artifact(receipt.as_record())
    finally:
        services.close()

    with sqlite3.connect(settings.sqlite_path) as connection:
        connection.executescript(
            """
            ALTER TABLE runs DROP COLUMN figure_settings_json;
            ALTER TABLE runs DROP COLUMN notes;
            ALTER TABLE runs DROP COLUMN title;
            DELETE FROM schema_migrations WHERE version=5;
            DROP TABLE portable_id_mappings;
            DROP TABLE portable_imports;
            DROP TABLE workspace_exports;
            DELETE FROM schema_migrations WHERE version=4;
            PRAGMA user_version=3;
            """
        )
    analytical = duckdb.connect(str(settings.duckdb_path))
    try:
        analytical.sql(
            "ALTER TABLE bms_run_output_registry DROP COLUMN content_fingerprint"
        )
        analytical.sql("CHECKPOINT")
    finally:
        analytical.close()
    return run_id


def _upgrade_packages(settings: Settings) -> list[Path]:
    if not settings.backup_root.exists():
        return []
    return sorted(
        path
        for path in settings.backup_root.iterdir()
        if path.name.startswith("upgrade_")
    )


def test_upgrade_is_preceded_by_sealed_coherent_pre_migration_backup(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    run_id = _prepare_schema_three_state(settings)

    upgraded = ServiceContainer.build(settings)
    try:
        assert upgraded.metadata.schema_version == 5
        assert upgraded.analytics.integrity_status()["ok"] is True
        assert upgraded.pre_migration_backup is not None
        package = settings.backup_root / str(upgraded.pre_migration_backup["backup_id"])
    finally:
        upgraded.close()

    assert _upgrade_packages(settings) == [package]
    manifest_bytes = (package / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    assert manifest["format"] == "bms-stats-pre-migration-backup"
    assert manifest["source_schemas"] == {"sqlite": 3, "duckdb": 1}
    assert manifest["upgrade_targets"] == {"sqlite": 5, "duckdb": 1}
    assert (
        hashlib.sha256(manifest_bytes).hexdigest()
        == (package / "manifest.sha256").read_text(encoding="utf-8").strip()
    )
    assert {item["path"] for item in manifest["files"]} >= {
        "stats-metadata.sqlite3",
        "stats-analytics.duckdb",
    }
    assert any(
        item["path"].startswith("artifacts/sha256/") for item in manifest["files"]
    )

    with sqlite3.connect(
        f"file:{package / 'stats-metadata.sqlite3'}?mode=ro&immutable=1", uri=True
    ) as snapshot:
        assert snapshot.execute("PRAGMA user_version").fetchone()[0] == 3
        assert snapshot.execute(
            "SELECT status FROM runs WHERE run_id=?", (run_id,)
        ).fetchone() == ("completed",)
        assert (
            snapshot.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_exports'"
            ).fetchone()
            is None
        )
    analytical = duckdb.connect(str(package / "stats-analytics.duckdb"), read_only=True)
    try:
        assert (
            analytical.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name='bms_run_output_registry' "
                "AND column_name='content_fingerprint'"
            ).fetchone()
            is None
        )
    finally:
        analytical.close()


def test_fresh_and_already_current_state_do_not_create_upgrade_backup(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)

    fresh = ServiceContainer.build(settings)
    assert fresh.pre_migration_backup is None
    fresh.close()
    assert _upgrade_packages(settings) == []

    reopened = ServiceContainer.build(settings)
    assert reopened.pre_migration_backup is None
    reopened.close()
    assert _upgrade_packages(settings) == []


def test_pre_migration_backup_failure_halts_before_either_store_is_upgraded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _prepare_schema_three_state(settings)
    called = False

    def fail_before_upgrade(candidate: Settings) -> dict[str, object]:
        nonlocal called
        called = True
        assert candidate is settings
        with sqlite3.connect(
            f"file:{settings.sqlite_path}?mode=ro", uri=True
        ) as connection:
            assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        analytical = duckdb.connect(str(settings.duckdb_path), read_only=True)
        try:
            assert (
                analytical.execute(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_name='bms_run_output_registry' "
                    "AND column_name='content_fingerprint'"
                ).fetchone()
                is None
            )
        finally:
            analytical.close()
        raise RuntimeError("injected pre-migration backup failure")

    monkeypatch.setattr(
        container_module,
        "create_pre_migration_backup",
        fail_before_upgrade,
        raising=False,
    )

    with pytest.raises(RuntimeError, match="pre-migration backup failure"):
        ServiceContainer.build(settings)

    assert called is True
    with sqlite3.connect(
        f"file:{settings.sqlite_path}?mode=ro", uri=True
    ) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
    analytical = duckdb.connect(str(settings.duckdb_path), read_only=True)
    try:
        assert (
            analytical.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name='bms_run_output_registry' "
                "AND column_name='content_fingerprint'"
            ).fetchone()
            is None
        )
    finally:
        analytical.close()
