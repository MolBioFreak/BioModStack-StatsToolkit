"""Fail-closed sealed snapshots taken before durable-store upgrades."""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
from typing import Any
import uuid

import duckdb

from bms_stats_toolkit.config import Settings, reject_symlink_components
from bms_stats_toolkit.persistence.analytics import (
    REQUIRED_REGISTRY_RECEIPTS,
    SCHEMA_VERSION as ANALYTICS_SCHEMA_VERSION,
)
from bms_stats_toolkit.persistence.metadata import (
    SCHEMA_VERSION as METADATA_SCHEMA_VERSION,
)
from bms_stats_toolkit.services.recovery import RecoveryService


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _metadata_source(settings: Settings) -> sqlite3.Connection:
    reject_symlink_components(settings.sqlite_path, label="SQLite path")
    return sqlite3.connect(f"file:{settings.sqlite_path}?mode=ro", uri=True)


def _analytics_source(settings: Settings) -> duckdb.DuckDBPyConnection:
    reject_symlink_components(settings.duckdb_path, label="DuckDB path")
    # Match the application's connection mode so an already-open current store
    # can be inspected without DuckDB rejecting mixed connection configs. This
    # path issues only bounded schema reads and returns before snapshot work when
    # no upgrade is required.
    connection = duckdb.connect(str(settings.duckdb_path))
    connection.sql("SET autoinstall_known_extensions=false")
    connection.sql("SET autoload_known_extensions=false")
    connection.sql("SET enable_external_access=false")
    return connection


def _metadata_version(connection: sqlite3.Connection) -> int:
    version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if version <= 0 or version > METADATA_SCHEMA_VERSION:
        raise RuntimeError(f"unsupported existing metadata schema version {version}")
    return version


def _verify_metadata_integrity(connection: sqlite3.Connection) -> None:
    result = connection.execute("PRAGMA integrity_check").fetchone()
    if result is None or result[0] != "ok":
        raise RuntimeError("existing metadata store failed pre-migration integrity")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise RuntimeError("existing metadata store failed pre-migration foreign keys")


def _analytics_version(connection: duckdb.DuckDBPyConnection) -> tuple[int, list[str]]:
    row = connection.execute("SELECT max(version) FROM bms_schema_version").fetchone()
    if row is None or row[0] is None:
        raise RuntimeError("existing analytical store has no schema authority")
    version = int(row[0])
    if version <= 0 or version > ANALYTICS_SCHEMA_VERSION:
        raise RuntimeError(f"unsupported existing analytical schema version {version}")
    missing: list[str] = []
    for table, column in REQUIRED_REGISTRY_RECEIPTS:
        present = connection.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema='main' AND table_name=? AND column_name=?",
            [table, column],
        ).fetchone()
        if present is None:
            missing.append(f"{table}.{column}")
    return version, missing


def _file_record(path: Path, relative: str) -> dict[str, Any]:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise RuntimeError("pre-migration backup contains an unsafe file")
        digest = hashlib.sha256()
        size = 0
        while chunk := os.read(descriptor, 1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
        return {
            "path": relative,
            "sha256": digest.hexdigest(),
            "size": size,
            "mode": stat.S_IMODE(metadata.st_mode),
        }
    finally:
        os.close(descriptor)


def _copy_regular_file(source: Path, destination: Path) -> None:
    reject_symlink_components(source, label="pre-migration source")
    source_fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        source_metadata = os.fstat(source_fd)
        if not stat.S_ISREG(source_metadata.st_mode):
            raise RuntimeError("pre-migration source must be a regular file")
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination_fd = os.open(
            destination,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        try:
            while chunk := os.read(source_fd, 1024 * 1024):
                view = memoryview(chunk)
                while view:
                    view = view[os.write(destination_fd, view) :]
            os.fchmod(destination_fd, 0o600)
            os.fsync(destination_fd)
        finally:
            os.close(destination_fd)
    finally:
        os.close(source_fd)


def _artifact_receipts(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    receipts: list[dict[str, Any]] = []
    rows = connection.execute(
        "SELECT artifact_id,relative_path,sha256,size_bytes,availability_state,immutable "
        "FROM artifacts ORDER BY relative_path,artifact_id"
    ).fetchall()
    for row in rows:
        relative, digest, size, availability, immutable = (
            RecoveryService._validate_retained_artifact_receipt_types(
                relative=row[1],
                digest=row[2],
                size=row[3],
                availability=row[4],
                immutable=row[5],
            )
        )
        receipts.append(
            {
                "artifact_id": str(row[0]),
                "relative_path": relative,
                "sha256": digest,
                "size": size,
                "availability_state": availability,
                "immutable": immutable,
            }
        )
    return receipts


def _sqlite_table_counts(connection: sqlite3.Connection) -> dict[str, int]:
    names = [
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    return {
        name: int(
            connection.execute(
                f'SELECT count(*) FROM "{name.replace(chr(34), chr(34) * 2)}"'
            ).fetchone()[0]
        )
        for name in names
    }


def _analytics_table_counts(
    connection: duckdb.DuckDBPyConnection,
) -> dict[str, int]:
    names = [
        str(row[0])
        for row in connection.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema='main' AND table_type='BASE TABLE' ORDER BY table_name"
        ).fetchall()
    ]
    return {
        name: int(
            connection.execute(
                f'SELECT count(*) FROM "{name.replace(chr(34), chr(34) * 2)}"'
            ).fetchone()[0]
        )
        for name in names
    }


def _analytics_registry_rows(
    connection: duckdb.DuckDBPyConnection,
) -> dict[str, list[tuple[Any, ...]]]:
    rows: dict[str, list[tuple[Any, ...]]] = {}
    for name in (
        "bms_schema_version",
        "bms_dataset_registry",
        "bms_run_input_registry",
        "bms_run_output_registry",
    ):
        present = connection.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema='main' AND table_name=? AND table_type='BASE TABLE'",
            [name],
        ).fetchone()
        if present is not None:
            rows[name] = connection.execute(
                f'SELECT * FROM "{name}" ORDER BY ALL'
            ).fetchall()
    return rows


def _unique_artifact_receipts(
    receipts: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    by_path: dict[str, dict[str, Any]] = {}
    by_digest: dict[str, tuple[str, int]] = {}
    for receipt in receipts:
        relative, digest, size, _, _ = (
            RecoveryService._validate_retained_artifact_receipt_types(
                relative=receipt["relative_path"],
                digest=receipt["sha256"],
                size=receipt["size"],
                availability=receipt["availability_state"],
                immutable=receipt["immutable"],
            )
        )
        prior_digest = by_digest.get(digest)
        prior_path = by_path.get(relative)
        if prior_path is not None and (
            prior_path["sha256"] != digest or prior_path["size"] != size
        ):
            raise RuntimeError("pre-migration contradictory artifact receipts")
        identity = (relative, size)
        if prior_digest is not None and prior_digest != identity:
            raise RuntimeError("pre-migration contradictory artifact receipts")
        by_digest[digest] = identity
        by_path.setdefault(relative, receipt)
    for receipt in receipts:
        RecoveryService._validate_retained_artifact_receipt(
            relative=receipt["relative_path"],
            digest=receipt["sha256"],
            size=receipt["size"],
            availability=receipt["availability_state"],
            immutable=receipt["immutable"],
        )
    return by_path


def _copy_artifacts(
    settings: Settings,
    staging_path: Path,
    receipts: list[dict[str, Any]],
) -> list[str]:
    copied: list[str] = []
    for relative, receipt in sorted(_unique_artifact_receipts(receipts).items()):
        parts = RecoveryService._parts(relative)
        source = settings.artifact_root.joinpath(*parts)
        destination_relative = f"artifacts/{relative}"
        destination = staging_path.joinpath("artifacts", *parts)
        try:
            _copy_regular_file(source, destination)
            record = _file_record(destination, destination_relative)
        except OSError as exc:
            raise RuntimeError(
                "pre-migration retained artifact verification failed"
            ) from exc
        if record["sha256"] != receipt["sha256"] or record["size"] != receipt["size"]:
            raise RuntimeError("pre-migration retained artifact verification failed")
        copied.append(destination_relative)
    return copied


def _seal_package(
    *,
    root_fd: int,
    staging_fd: int,
    staging_path: Path,
    backup_id: str,
    metadata_version: int,
    analytics_version: int,
    analytics_changes: list[str],
    artifact_paths: list[str],
    artifact_receipts: int,
    artifact_availability_states: dict[str, int],
    sqlite_table_counts: dict[str, int],
    analytics_table_counts: dict[str, int],
    settings: Settings,
) -> dict[str, Any]:
    relative_paths = [
        "stats-metadata.sqlite3",
        "stats-analytics.duckdb",
        *artifact_paths,
    ]
    files = [
        _file_record(staging_path / relative, relative) for relative in relative_paths
    ]
    manifest = {
        "format": "bms-stats-pre-migration-backup",
        "format_version": 1,
        "backup_id": backup_id,
        "created_at": _utc_now(),
        "application_version": settings.version,
        "source_revision": settings.source_revision,
        "image_digest": settings.image_digest,
        "source_schemas": {
            "sqlite": metadata_version,
            "duckdb": analytics_version,
        },
        "upgrade_targets": {
            "sqlite": METADATA_SCHEMA_VERSION,
            "duckdb": ANALYTICS_SCHEMA_VERSION,
        },
        "analytical_changes": analytics_changes,
        "sqlite_table_counts": sqlite_table_counts,
        "analytical_table_counts": analytics_table_counts,
        "artifact_closure": {
            "receipts": artifact_receipts,
            "objects": len(artifact_paths),
            "availability_states": artifact_availability_states,
        },
        "files": files,
    }
    manifest_bytes = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    RecoveryService._write_bytes(staging_fd, "manifest.json", manifest_bytes)
    RecoveryService._write_bytes(
        staging_fd,
        "manifest.sha256",
        (hashlib.sha256(manifest_bytes).hexdigest() + "\n").encode(),
    )
    os.fsync(staging_fd)

    sidecar, _ = RecoveryService._read_bytes(staging_fd, "manifest.sha256")
    if sidecar.decode().strip() != hashlib.sha256(manifest_bytes).hexdigest():
        raise RuntimeError("pre-migration backup seal verification failed")
    expected = {*relative_paths, "manifest.json", "manifest.sha256"}
    actual, _ = RecoveryService._inventory(staging_fd)
    if actual != expected:
        raise RuntimeError("pre-migration backup closure verification failed")
    for record in files:
        payload, mode = RecoveryService._read_bytes(staging_fd, str(record["path"]))
        if (
            len(payload) != record["size"]
            or hashlib.sha256(payload).hexdigest() != record["sha256"]
            or mode != 0o600
        ):
            raise RuntimeError("pre-migration backup file verification failed")
    os.fsync(root_fd)
    return manifest


def create_pre_migration_backup(settings: Settings) -> dict[str, Any] | None:
    """Seal existing old stores before either mutable store constructor runs."""
    sqlite_exists = os.path.lexists(settings.sqlite_path)
    duckdb_exists = os.path.lexists(settings.duckdb_path)
    if not sqlite_exists and not duckdb_exists:
        return None
    if sqlite_exists != duckdb_exists:
        raise RuntimeError("existing durable state is incomplete; migration refused")

    metadata_source = _metadata_source(settings)
    try:
        metadata_version = _metadata_version(metadata_source)
        analytics_source = _analytics_source(settings)
        try:
            analytics_version, analytics_changes = _analytics_version(analytics_source)
            if (
                metadata_version == METADATA_SCHEMA_VERSION
                and analytics_version == ANALYTICS_SCHEMA_VERSION
                and not analytics_changes
            ):
                return None

            _verify_metadata_integrity(metadata_source)
            sqlite_table_counts = _sqlite_table_counts(metadata_source)
            analytics_table_counts = _analytics_table_counts(analytics_source)
            analytics_registry_rows = _analytics_registry_rows(analytics_source)
            receipts = _artifact_receipts(metadata_source)
            _unique_artifact_receipts(receipts)

            root = reject_symlink_components(settings.backup_root, label="backup root")
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            reject_symlink_components(root, label="backup root")
            os.chmod(root, 0o700, follow_symlinks=False)
            root_fd = os.open(
                root,
                os.O_RDONLY
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0),
            )
            backup_id = f"upgrade_{uuid.uuid4().hex}"
            staging_name = f".staging-{backup_id}"
            try:
                os.mkdir(staging_name, 0o700, dir_fd=root_fd)
                staging_fd = os.open(
                    staging_name,
                    os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=root_fd,
                )
                staging_path = root / staging_name
                try:
                    sqlite_target = staging_path / "stats-metadata.sqlite3"
                    target = sqlite3.connect(sqlite_target)
                    try:
                        metadata_source.backup(target)
                        target.execute("PRAGMA journal_mode=DELETE")
                        target.execute("PRAGMA synchronous=FULL")
                        target.commit()
                    finally:
                        target.close()
                    os.chmod(sqlite_target, 0o600, follow_symlinks=False)
                    # DuckDB recovered any crash-left WAL when this exclusive startup
                    # connection opened. CHECKPOINT is the supported boundary that
                    # folds all committed WAL state into the main file before copying.
                    analytics_source.execute("CHECKPOINT")
                    if (
                        _analytics_table_counts(analytics_source)
                        != analytics_table_counts
                        or _analytics_registry_rows(analytics_source)
                        != analytics_registry_rows
                    ):
                        raise RuntimeError(
                            "pre-migration DuckDB state changed during checkpoint"
                        )
                    _copy_regular_file(
                        settings.duckdb_path,
                        staging_path / "stats-analytics.duckdb",
                    )
                    artifact_paths = _copy_artifacts(settings, staging_path, receipts)

                    snapshot = sqlite3.connect(
                        f"file:{sqlite_target}?mode=ro&immutable=1", uri=True
                    )
                    try:
                        if (
                            snapshot.execute("PRAGMA integrity_check").fetchone()[0]
                            != "ok"
                        ):
                            raise RuntimeError(
                                "pre-migration SQLite snapshot is invalid"
                            )
                        if (
                            int(snapshot.execute("PRAGMA user_version").fetchone()[0])
                            != metadata_version
                        ):
                            raise RuntimeError(
                                "pre-migration SQLite snapshot version changed"
                            )
                        if _sqlite_table_counts(snapshot) != sqlite_table_counts:
                            raise RuntimeError(
                                "pre-migration SQLite snapshot contents changed"
                            )
                        if _artifact_receipts(snapshot) != receipts:
                            raise RuntimeError(
                                "pre-migration SQLite artifact receipts changed"
                            )
                    finally:
                        snapshot.close()
                    snapshot_analytics = duckdb.connect(
                        str(staging_path / "stats-analytics.duckdb"), read_only=True
                    )
                    try:
                        snapshot_version, snapshot_changes = _analytics_version(
                            snapshot_analytics
                        )
                        snapshot_table_counts = _analytics_table_counts(
                            snapshot_analytics
                        )
                        snapshot_registry_rows = _analytics_registry_rows(
                            snapshot_analytics
                        )
                    finally:
                        snapshot_analytics.close()
                    if (
                        snapshot_version != analytics_version
                        or snapshot_changes != analytics_changes
                        or snapshot_table_counts != analytics_table_counts
                        or snapshot_registry_rows != analytics_registry_rows
                    ):
                        raise RuntimeError("pre-migration DuckDB snapshot changed")

                    manifest = _seal_package(
                        root_fd=root_fd,
                        staging_fd=staging_fd,
                        staging_path=staging_path,
                        backup_id=backup_id,
                        metadata_version=metadata_version,
                        analytics_version=analytics_version,
                        analytics_changes=analytics_changes,
                        artifact_paths=artifact_paths,
                        artifact_receipts=len(receipts),
                        artifact_availability_states={
                            state: sum(
                                receipt["availability_state"] == state
                                for receipt in receipts
                            )
                            for state in sorted(
                                {
                                    str(receipt["availability_state"])
                                    for receipt in receipts
                                }
                            )
                        },
                        sqlite_table_counts=sqlite_table_counts,
                        analytics_table_counts=analytics_table_counts,
                        settings=settings,
                    )
                    os.rename(
                        staging_name,
                        backup_id,
                        src_dir_fd=root_fd,
                        dst_dir_fd=root_fd,
                    )
                    os.fsync(root_fd)
                except Exception:
                    RecoveryService._remove_tree_at(root_fd, staging_name)
                    raise
                finally:
                    os.close(staging_fd)
            finally:
                os.close(root_fd)
        finally:
            analytics_source.close()
    finally:
        metadata_source.close()
    return {
        "backup_id": backup_id,
        "status": "verified",
        "source_schemas": manifest["source_schemas"],
        "upgrade_targets": manifest["upgrade_targets"],
    }
