from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import duckdb
import pytest

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.services import container as container_module
from bms_stats_toolkit.services import upgrade_backup as upgrade_backup_module
from bms_stats_toolkit.services.container import ServiceContainer
from bms_stats_toolkit.services.recovery import RecoveryService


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


def _mutate_receipt(
    database: Path,
    *,
    availability: str,
    field: str,
    value: object,
) -> None:
    assert field in {"size_bytes", "immutable"}
    with sqlite3.connect(database) as connection:
        receipt = connection.execute(
            "SELECT artifact_id FROM artifacts WHERE availability_state=? "
            "ORDER BY artifact_id LIMIT 1",
            (availability,),
        ).fetchone()
        assert receipt is not None
        connection.execute(
            f"UPDATE artifacts SET {field}=? WHERE artifact_id=?",
            (value, receipt[0]),
        )
        if type(value) is float:
            stored = connection.execute(
                f"SELECT typeof({field}),{field} FROM artifacts WHERE artifact_id=?",
                (receipt[0],),
            ).fetchone()
            assert stored == ("real", value)


def _reseal_metadata_file(package: Path) -> None:
    metadata_path = package / "stats-metadata.sqlite3"
    metadata_payload = metadata_path.read_bytes()
    manifest_path = package / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    record = next(
        item for item in manifest["files"] if item["path"] == "stats-metadata.sqlite3"
    )
    record["size"] = len(metadata_payload)
    record["sha256"] = hashlib.sha256(metadata_payload).hexdigest()
    manifest_bytes = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    manifest_path.write_bytes(manifest_bytes)
    (package / "manifest.sha256").write_text(
        hashlib.sha256(manifest_bytes).hexdigest() + "\n", encoding="utf-8"
    )


@pytest.mark.parametrize("availability", ("present", "quarantined"))
@pytest.mark.parametrize(
    ("field", "value"),
    (
        pytest.param("size", 0.5, id="size-float"),
        pytest.param("size", "1", id="size-numeric-string"),
        pytest.param("size", True, id="size-bool"),
        pytest.param("size", None, id="size-null"),
        pytest.param("size", -1, id="size-negative"),
        pytest.param("size", 2**63, id="size-oversized"),
        pytest.param("immutable", 1.5, id="immutable-float"),
        pytest.param("immutable", "1", id="immutable-string"),
        pytest.param("immutable", True, id="immutable-bool"),
        pytest.param("immutable", None, id="immutable-null"),
        pytest.param("immutable", -1, id="immutable-negative"),
        pytest.param("immutable", 2**63, id="immutable-oversized"),
    ),
)
def test_retained_receipt_validator_rejects_noncanonical_raw_scalars(
    availability: str, field: str, value: object
) -> None:
    digest = hashlib.sha256(b"").hexdigest()
    receipt: dict[str, object] = {
        "relative": f"sha256/{digest[:2]}/{digest}",
        "digest": digest,
        "size": 0,
        "availability": availability,
        "immutable": 1,
    }
    receipt[field] = value

    with pytest.raises(RuntimeError, match="retained artifact receipt is invalid"):
        RecoveryService._validate_retained_artifact_receipt(**receipt)


@pytest.mark.parametrize(
    ("field", "value"),
    (
        pytest.param("relative", b"sha256/00/bad", id="path-bytes"),
        pytest.param("relative", None, id="path-null"),
        pytest.param("digest", b"0" * 64, id="digest-bytes"),
        pytest.param("digest", None, id="digest-null"),
        pytest.param("availability", b"present", id="availability-bytes"),
        pytest.param("availability", None, id="availability-null"),
        pytest.param("availability", "missing", id="availability-unsupported"),
    ),
)
def test_retained_receipt_validator_requires_exact_supported_strings(
    field: str, value: object
) -> None:
    digest = hashlib.sha256(b"").hexdigest()
    receipt: dict[str, object] = {
        "relative": f"sha256/{digest[:2]}/{digest}",
        "digest": digest,
        "size": 0,
        "availability": "present",
        "immutable": 1,
    }
    receipt[field] = value

    with pytest.raises(RuntimeError, match="retained artifact receipt is invalid"):
        RecoveryService._validate_retained_artifact_receipt(**receipt)


@pytest.mark.parametrize("availability", ("present", "quarantined"))
@pytest.mark.parametrize(
    ("field", "value"),
    (
        pytest.param("size_bytes", 0.5, id="real-size"),
        pytest.param("immutable", 1.5, id="real-immutable"),
    ),
)
def test_real_receipt_scalars_halt_before_migration_and_package_publication(
    tmp_path: Path, availability: str, field: str, value: float
) -> None:
    settings = _settings(tmp_path)
    _prepare_schema_three_state(
        settings, quarantine_result=availability == "quarantined"
    )
    _mutate_receipt(
        settings.sqlite_path,
        availability=availability,
        field=field,
        value=value,
    )

    with pytest.raises(RuntimeError, match="retained artifact receipt is invalid"):
        ServiceContainer.build(settings)

    assert _upgrade_packages(settings) == []
    with sqlite3.connect(f"file:{settings.sqlite_path}?mode=ro", uri=True) as metadata:
        assert metadata.execute("PRAGMA user_version").fetchone() == (3,)


@pytest.mark.parametrize("availability", ("present", "quarantined"))
@pytest.mark.parametrize(
    ("field", "value"),
    (
        pytest.param("size_bytes", 0.5, id="real-size"),
        pytest.param("immutable", 1.5, id="real-immutable"),
    ),
)
def test_tampered_real_receipt_scalars_leave_no_partial_restore_target(
    tmp_path: Path, availability: str, field: str, value: float
) -> None:
    settings = _settings(tmp_path)
    _prepare_schema_three_state(
        settings, quarantine_result=availability == "quarantined"
    )
    upgraded = ServiceContainer.build(settings)
    try:
        assert upgraded.pre_migration_backup is not None
        backup_id = str(upgraded.pre_migration_backup["backup_id"])
        package = settings.backup_root / backup_id
        _mutate_receipt(
            package / "stats-metadata.sqlite3",
            availability=availability,
            field=field,
            value=value,
        )
        _reseal_metadata_file(package)
        target = tmp_path / "restore-volume" / "must-not-exist"
        target.parent.mkdir()

        with pytest.raises(RuntimeError, match="retained artifact receipt is invalid"):
            upgraded.recovery.restore_backup(backup_id, target, pre_migration=True)

        assert not target.exists()
        assert not any(target.parent.glob(".restore-*"))
    finally:
        upgraded.close()


def test_upgrade_is_preceded_by_sealed_coherent_pre_migration_backup(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    run_id = _prepare_schema_three_state(settings)

    upgraded = ServiceContainer.build(settings)
    try:
        assert upgraded.metadata.schema_version == 4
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
    assert manifest["upgrade_targets"] == {"sqlite": 4, "duckdb": 1}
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


def test_pre_migration_duckdb_snapshot_includes_crash_committed_wal_rows(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    _prepare_schema_three_state(settings)
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import duckdb
import os
import sys

connection = duckdb.connect(sys.argv[1])
connection.execute("CREATE TABLE pre_migration_wal_probe(value VARCHAR)")
connection.execute("CHECKPOINT")
connection.execute("INSERT INTO pre_migration_wal_probe VALUES ('committed-before-crash')")
os._exit(0)
""",
            str(settings.duckdb_path),
        ],
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    assert child.returncode == 0, child.stdout
    assert Path(f"{settings.duckdb_path}.wal").is_file()

    upgraded = ServiceContainer.build(settings)
    try:
        assert upgraded.pre_migration_backup is not None
        package = settings.backup_root / str(upgraded.pre_migration_backup["backup_id"])
        active_rows = upgraded.analytics._connection.execute(
            "SELECT value FROM pre_migration_wal_probe ORDER BY value"
        ).fetchall()
    finally:
        upgraded.close()
    snapshot = duckdb.connect(str(package / "stats-analytics.duckdb"), read_only=True)
    try:
        backup_rows = snapshot.execute(
            "SELECT value FROM pre_migration_wal_probe ORDER BY value"
        ).fetchall()
    finally:
        snapshot.close()

    assert active_rows == backup_rows == [("committed-before-crash",)]


def test_pre_migration_backup_deduplicates_valid_shared_cas_objects(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    payload = b"one immutable object with two logical receipts\n"
    _prepare_schema_three_state(settings, duplicate_artifact_payload=payload)
    digest = hashlib.sha256(payload).hexdigest()
    relative = f"sha256/{digest[:2]}/{digest}"

    upgraded = ServiceContainer.build(settings)
    try:
        assert upgraded.pre_migration_backup is not None
        package = settings.backup_root / str(upgraded.pre_migration_backup["backup_id"])
    finally:
        upgraded.close()

    manifest = json.loads((package / "manifest.json").read_bytes())
    artifact_file = f"artifacts/{relative}"
    assert [item["path"] for item in manifest["files"]].count(artifact_file) == 1
    assert (package / artifact_file).read_bytes() == payload
    assert (
        manifest["artifact_closure"]["receipts"]
        > manifest["artifact_closure"]["objects"]
    )


def test_pre_migration_backup_rejects_contradictory_shared_cas_receipts_before_upgrade(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    payload = b"authoritative CAS bytes\n"
    _prepare_schema_three_state(settings, duplicate_artifact_payload=payload)
    digest = hashlib.sha256(payload).hexdigest()
    relative = f"sha256/{digest[:2]}/{digest}"
    with sqlite3.connect(settings.sqlite_path) as connection:
        connection.execute(
            """INSERT INTO artifacts
               (artifact_id,workspace_id,run_id,dataset_version_id,kind,media_type,
                relative_path,sha256,size_bytes,created_at,availability_state,immutable)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "art_contradictory_receipt",
                None,
                None,
                None,
                "contradiction",
                "application/octet-stream",
                relative,
                "0" * 64,
                len(payload),
                "2026-07-31T00:00:00Z",
                "quarantined",
                1,
            ),
        )

    with pytest.raises(RuntimeError, match="contradictory artifact receipts"):
        ServiceContainer.build(settings)

    with sqlite3.connect(f"file:{settings.sqlite_path}?mode=ro", uri=True) as metadata:
        assert metadata.execute("PRAGMA user_version").fetchone()[0] == 3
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


def test_generated_pre_migration_package_restores_only_in_explicit_mode(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    payload = b"restored pre-migration artifact\n"
    _prepare_schema_three_state(settings, duplicate_artifact_payload=payload)
    upgraded = ServiceContainer.build(settings)
    try:
        assert upgraded.pre_migration_backup is not None
        backup_id = str(upgraded.pre_migration_backup["backup_id"])
        package = settings.backup_root / backup_id
    finally:
        upgraded.close()

    environment = {
        **os.environ,
        "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
        "BMS_STATS_SOURCE_REVISION": SOURCE_REVISION,
        "BMS_STATS_IMAGE_DIGEST": IMAGE_DIGEST,
    }
    rejected_target = tmp_path / "restore-volume" / "rejected"
    rejected_target.parent.mkdir()
    rejected = subprocess.run(
        [
            sys.executable,
            "-m",
            "bms_stats_toolkit.restore_cli",
            "--backup-root",
            str(settings.backup_root),
            "--backup-id",
            backup_id,
            "--target-root",
            str(rejected_target),
            "--scratch-root",
            str(tmp_path / "scratch-rejected"),
        ],
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    assert rejected.returncode != 0
    assert not rejected_target.exists()

    target = tmp_path / "restore-volume" / "accepted"
    restored = subprocess.run(
        [
            sys.executable,
            "-m",
            "bms_stats_toolkit.restore_cli",
            "--pre-migration",
            "--backup-root",
            str(settings.backup_root),
            "--backup-id",
            backup_id,
            "--target-root",
            str(target),
            "--scratch-root",
            str(tmp_path / "scratch-accepted"),
        ],
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    assert restored.returncode == 0, restored.stdout
    assert json.loads(restored.stdout)["backup_format"] == "pre-migration"
    with sqlite3.connect(
        f"file:{target / 'stats-metadata.sqlite3'}?mode=ro&immutable=1", uri=True
    ) as metadata:
        assert metadata.execute("PRAGMA user_version").fetchone()[0] == 3
        artifact_rows = metadata.execute(
            "SELECT DISTINCT relative_path FROM artifacts ORDER BY relative_path"
        ).fetchall()
    for (relative_path,) in artifact_rows:
        assert (target / "artifacts" / relative_path).is_file()
    analytical = duckdb.connect(str(target / "stats-analytics.duckdb"), read_only=True)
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
    assert (package / "manifest.json").is_file()


def test_schema_three_upgrade_package_restores_valid_quarantined_artifact_exactly(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    run_id = _prepare_schema_three_state(settings, quarantine_result=True)
    with sqlite3.connect(settings.sqlite_path) as source:
        expected = source.execute(
            "SELECT artifact_id,relative_path,sha256,size_bytes,availability_state,immutable "
            "FROM artifacts WHERE run_id=? AND kind='result'",
            (run_id,),
        ).fetchone()
    assert expected is not None
    assert expected[4:] == ("quarantined", 1)

    upgraded = ServiceContainer.build(settings)
    try:
        assert upgraded.pre_migration_backup is not None
        backup_id = str(upgraded.pre_migration_backup["backup_id"])
        target = tmp_path / "restore-volume" / "quarantined"
        target.parent.mkdir()
        restored = upgraded.recovery.restore_backup(
            backup_id, target, pre_migration=True
        )
    finally:
        upgraded.close()

    assert restored["status"] == "verified"
    with sqlite3.connect(
        f"file:{target / 'stats-metadata.sqlite3'}?mode=ro&immutable=1", uri=True
    ) as metadata:
        actual = metadata.execute(
            "SELECT artifact_id,relative_path,sha256,size_bytes,availability_state,immutable "
            "FROM artifacts WHERE artifact_id=?",
            (expected[0],),
        ).fetchone()
    assert actual == expected
    payload = (target / "artifacts" / str(expected[1])).read_bytes()
    assert len(payload) == expected[3]
    assert hashlib.sha256(payload).hexdigest() == expected[2]


def test_legacy_schema_three_package_restores_valid_quarantined_artifact(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    _prepare_schema_three_state(settings, quarantine_result=True)
    upgraded = ServiceContainer.build(settings)
    try:
        assert upgraded.pre_migration_backup is not None
        backup_id = str(upgraded.pre_migration_backup["backup_id"])
        package = settings.backup_root / backup_id
        manifest_path = package / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        assert (
            manifest["artifact_closure"].pop("availability_states")["quarantined"] == 1
        )
        manifest_bytes = json.dumps(
            manifest, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
        manifest_path.write_bytes(manifest_bytes)
        (package / "manifest.sha256").write_text(
            hashlib.sha256(manifest_bytes).hexdigest() + "\n", encoding="utf-8"
        )
        target = tmp_path / "restore-volume" / "legacy-quarantined"
        target.parent.mkdir()

        restored = upgraded.recovery.restore_backup(
            backup_id, target, pre_migration=True
        )
    finally:
        upgraded.close()

    assert restored["status"] == "verified"
    with sqlite3.connect(target / "stats-metadata.sqlite3") as metadata:
        assert metadata.execute(
            "SELECT count(*) FROM artifacts WHERE availability_state='quarantined'"
        ).fetchone() == (1,)


@pytest.mark.parametrize("damage", ["missing", "tampered"])
def test_quarantined_artifact_damage_halts_before_upgrade_and_package_publication(
    tmp_path: Path, damage: str
) -> None:
    settings = _settings(tmp_path)
    run_id = _prepare_schema_three_state(settings, quarantine_result=True)
    with sqlite3.connect(settings.sqlite_path) as source:
        relative = str(
            source.execute(
                "SELECT relative_path FROM artifacts "
                "WHERE run_id=? AND kind='result' AND availability_state='quarantined'",
                (run_id,),
            ).fetchone()[0]
        )
    artifact = settings.artifact_root / relative
    if damage == "missing":
        artifact.unlink()
    else:
        artifact.write_bytes(b"tampered quarantined bytes")

    with pytest.raises(RuntimeError, match="retained artifact verification"):
        ServiceContainer.build(settings)

    assert _upgrade_packages(settings) == []
    with sqlite3.connect(f"file:{settings.sqlite_path}?mode=ro", uri=True) as metadata:
        assert metadata.execute("PRAGMA user_version").fetchone()[0] == 3
        assert metadata.execute(
            "SELECT availability_state FROM artifacts WHERE run_id=? AND kind='result'",
            (run_id,),
        ).fetchone() == ("quarantined",)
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


def test_tampered_quarantined_upgrade_package_leaves_no_partial_restore_target(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    run_id = _prepare_schema_three_state(settings, quarantine_result=True)
    upgraded = ServiceContainer.build(settings)
    try:
        assert upgraded.pre_migration_backup is not None
        backup_id = str(upgraded.pre_migration_backup["backup_id"])
        package = settings.backup_root / backup_id
        with sqlite3.connect(package / "stats-metadata.sqlite3") as snapshot:
            relative = str(
                snapshot.execute(
                    "SELECT relative_path FROM artifacts "
                    "WHERE run_id=? AND kind='result' AND availability_state='quarantined'",
                    (run_id,),
                ).fetchone()[0]
            )
        (package / "artifacts" / relative).write_bytes(b"tampered package bytes")
        target = tmp_path / "restore-volume" / "must-not-exist"
        target.parent.mkdir()

        with pytest.raises(RuntimeError, match="backup file verification"):
            upgraded.recovery.restore_backup(backup_id, target, pre_migration=True)

        assert not target.exists()
        assert not any(target.parent.glob(".restore-*"))
    finally:
        upgraded.close()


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


def test_already_current_store_skips_integrity_check_and_closes_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    services = ServiceContainer.build(settings)
    services.close()

    executed_sql: list[str] = []
    opened_connections: list[sqlite3.Connection] = []
    original_source = upgrade_backup_module._metadata_source

    def traced_source(candidate: Settings) -> sqlite3.Connection:
        connection = original_source(candidate)
        connection.set_trace_callback(executed_sql.append)
        opened_connections.append(connection)
        return connection

    monkeypatch.setattr(upgrade_backup_module, "_metadata_source", traced_source)

    assert upgrade_backup_module.create_pre_migration_backup(settings) is None
    assert len(opened_connections) == 1
    assert any("user_version" in sql.lower() for sql in executed_sql)
    assert not any("integrity_check" in sql.lower() for sql in executed_sql)
    assert not any("foreign_key_check" in sql.lower() for sql in executed_sql)
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        opened_connections[0].execute("SELECT 1")
