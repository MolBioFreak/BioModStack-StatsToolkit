"""Sealed coherent backup creation, verification, and isolated restore drills."""

from __future__ import annotations

import ctypes
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
from typing import Any, Mapping
import uuid

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

import duckdb

from bms_stats_toolkit.config import Settings, reject_symlink_components
from bms_stats_toolkit.persistence.analytics import (
    SCHEMA_VERSION as ANALYTICS_SCHEMA_VERSION,
    AnalyticsStore,
)
from bms_stats_toolkit.persistence.artifacts import ArtifactStore
from bms_stats_toolkit.persistence.metadata import (
    SCHEMA_VERSION as METADATA_SCHEMA_VERSION,
    MetadataStore,
)
from bms_stats_toolkit.services.coordination import MutationGate

_BACKUP_ID = re.compile(r"^bkp_[0-9a-f]{32}$")
_UPGRADE_BACKUP_ID = re.compile(r"^upgrade_[0-9a-f]{32}$")
_SAFE_PART = re.compile(r"^[A-Za-z0-9._-]+$")
_RETAINED_ARTIFACT_STATES = frozenset({"present", "quarantined"})
_SQLITE_INTEGER_MAX = (1 << 63) - 1
_STREAM_CHUNK_BYTES = 64 * 1024
_LIBC_SYNCFS = None
_LIBC_SYNCFS_LOADED = False


def _sync_filesystem(fd: int) -> bool:
    """Flush all dirty data and metadata on the filesystem containing fd."""
    global _LIBC_SYNCFS, _LIBC_SYNCFS_LOADED
    if not sys.platform.startswith("linux"):
        return False
    if not _LIBC_SYNCFS_LOADED:
        _LIBC_SYNCFS_LOADED = True
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            fn = getattr(libc, "syncfs", None)
            if fn is not None:
                fn.argtypes = [ctypes.c_int]
                fn.restype = ctypes.c_int
                _LIBC_SYNCFS = fn
        except OSError:
            _LIBC_SYNCFS = None
    if _LIBC_SYNCFS is None:
        return False
    return int(_LIBC_SYNCFS(int(fd))) == 0


_FICLONE = 0x40049409


class RecoveryService:
    """Own full-state packages; callers supply identities, never filesystem paths."""

    def __init__(
        self,
        settings: Settings,
        metadata: MetadataStore,
        artifacts: ArtifactStore,
        analytics: AnalyticsStore,
        coordination: MutationGate,
    ) -> None:
        self.settings = settings
        self.metadata = metadata
        self.artifacts = artifacts
        self.analytics = analytics
        self.coordination = coordination
        root = reject_symlink_components(settings.backup_root, label="backup root")
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        reject_symlink_components(root, label="backup root")
        root_metadata = os.stat(root, follow_symlinks=False)
        if not stat.S_ISDIR(root_metadata.st_mode):
            raise RuntimeError("backup root must be a directory")
        if stat.S_IMODE(root_metadata.st_mode) != 0o700:
            os.chmod(root, 0o700, follow_symlinks=False)
        if self._overlaps(root, settings.state_root):
            raise ValueError("backup root must be separate from active state root")
        self.root = root
        self._root_fd = os.open(
            root,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        self._root_identity = self._identity(os.fstat(self._root_fd))

    def close(self) -> None:
        descriptor = getattr(self, "_root_fd", -1)
        if descriptor >= 0:
            os.close(descriptor)
            self._root_fd = -1

    @staticmethod
    def _identity(metadata: os.stat_result) -> tuple[int, int]:
        return metadata.st_dev, metadata.st_ino

    @staticmethod
    def _overlaps(left: Path, right: Path) -> bool:
        left_resolved = left.resolve(strict=False)
        right_resolved = right.resolve(strict=False)
        return (
            left_resolved == right_resolved
            or left_resolved in right_resolved.parents
            or right_resolved in left_resolved.parents
        )

    def _verify_backup_root(self) -> None:
        reject_symlink_components(self.root, label="backup root")
        if (
            self._identity(os.stat(self.root, follow_symlinks=False))
            != self._root_identity
        ):
            raise RuntimeError("backup root identity changed")

    @staticmethod
    def _parts(relative: str) -> tuple[str, ...]:
        path = Path(relative)
        if (
            path.is_absolute()
            or not path.parts
            or any(
                part in {"", ".", ".."} or not _SAFE_PART.fullmatch(part)
                for part in path.parts
            )
        ):
            raise RuntimeError("backup manifest contains an unsafe path")
        return tuple(path.parts)

    @staticmethod
    def _open_dir_chain(
        root_fd: int, parts: tuple[str, ...], *, create: bool, sync: bool = True
    ) -> int:
        current = os.dup(root_fd)
        try:
            for part in parts:
                if create:
                    try:
                        os.mkdir(part, 0o700, dir_fd=current)
                        if sync:
                            os.fsync(current)
                    except FileExistsError:
                        pass
                child = os.open(
                    part,
                    os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=current,
                )
                os.close(current)
                current = child
            return current
        except Exception:
            os.close(current)
            raise

    @classmethod
    def _write_bytes(
        cls, root_fd: int, relative: str, payload: bytes, *, mode: int = 0o600
    ) -> None:
        parts = cls._parts(relative)
        parent_fd = cls._open_dir_chain(root_fd, parts[:-1], create=True)
        try:
            descriptor = os.open(
                parts[-1],
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                mode,
                dir_fd=parent_fd,
            )
            try:
                view = memoryview(payload)
                while view:
                    view = view[os.write(descriptor, view) :]
                os.fchmod(descriptor, mode)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)

    @classmethod
    def _read_bytes(cls, root_fd: int, relative: str) -> tuple[bytes, int]:
        parts = cls._parts(relative)
        parent_fd = cls._open_dir_chain(root_fd, parts[:-1], create=False)
        try:
            descriptor = os.open(
                parts[-1],
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent_fd,
            )
            try:
                metadata = os.fstat(descriptor)
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                    raise RuntimeError("backup contains an unsafe file")
                chunks: list[bytes] = []
                while chunk := os.read(descriptor, 1024 * 1024):
                    chunks.append(chunk)
                return b"".join(chunks), stat.S_IMODE(metadata.st_mode)
            finally:
                os.close(descriptor)
        finally:
            os.close(parent_fd)

    @classmethod
    def _inventory(cls, root_fd: int) -> tuple[set[str], set[str]]:
        files: set[str] = set()
        directories: set[str] = set()

        def walk(directory_fd: int, parts: tuple[str, ...]) -> None:
            for name in sorted(os.listdir(directory_fd)):
                metadata = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                current = (*parts, name)
                relative = "/".join(current)
                if stat.S_ISLNK(metadata.st_mode):
                    raise RuntimeError("backup contains a symlink")
                if stat.S_ISDIR(metadata.st_mode):
                    directories.add(relative)
                    child = os.open(
                        name,
                        os.O_RDONLY
                        | getattr(os, "O_DIRECTORY", 0)
                        | getattr(os, "O_NOFOLLOW", 0),
                        dir_fd=directory_fd,
                    )
                    try:
                        walk(child, current)
                    finally:
                        os.close(child)
                elif stat.S_ISREG(metadata.st_mode) and metadata.st_nlink == 1:
                    files.add(relative)
                else:
                    raise RuntimeError("backup contains an unsafe object")

        # Open a new directory stream on the pinned inode, not a dup of the
        # staging handle. Btrfs may retain the listing from before population.
        scan_fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY, dir_fd=root_fd)
        try:
            walk(scan_fd, ())
        finally:
            os.close(scan_fd)
        return files, directories

    @classmethod
    def _stream_hash_file(cls, root_fd: int, relative: str) -> tuple[str, int, int]:
        parts = cls._parts(relative)
        parent_fd = cls._open_dir_chain(root_fd, parts[:-1], create=False)
        try:
            descriptor = os.open(
                parts[-1],
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent_fd,
            )
            try:
                metadata = os.fstat(descriptor)
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                    raise RuntimeError("backup contains an unsafe file")
                digest = hashlib.sha256()
                size = 0
                while chunk := os.read(descriptor, _STREAM_CHUNK_BYTES):
                    digest.update(chunk)
                    size += len(chunk)
                return digest.hexdigest(), size, stat.S_IMODE(metadata.st_mode)
            finally:
                os.close(descriptor)
        finally:
            os.close(parent_fd)

    @classmethod
    def _stream_file_record(cls, root_fd: int, relative: str) -> dict[str, Any]:
        digest, size, mode = cls._stream_hash_file(root_fd, relative)
        return {
            "path": relative,
            "sha256": digest,
            "size": size,
            "mode": mode,
        }

    @staticmethod
    def _try_reflink(src_fd: int, dst_fd: int) -> bool:
        if fcntl is None or sys.platform != "linux":
            return False
        try:
            fcntl.ioctl(dst_fd, _FICLONE, src_fd)
        except OSError:
            return False
        return True

    @classmethod
    def _copy_verified_member(
        cls,
        src_root_fd: int,
        dst_root_fd: int,
        relative: str,
        *,
        expected_sha256: str,
        expected_size: int,
        expected_mode: int,
        sync: bool = True,
    ) -> None:
        parts = cls._parts(relative)
        src_parent_fd = cls._open_dir_chain(src_root_fd, parts[:-1], create=False)
        try:
            src_fd = os.open(
                parts[-1],
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=src_parent_fd,
            )
            try:
                src_meta = os.fstat(src_fd)
                if (
                    not stat.S_ISREG(src_meta.st_mode)
                    or src_meta.st_nlink != 1
                    or stat.S_IMODE(src_meta.st_mode) != expected_mode
                    or expected_mode & 0o077
                ):
                    raise RuntimeError("backup file verification failed")
                dst_parent_fd = cls._open_dir_chain(
                    dst_root_fd, parts[:-1], create=True, sync=sync
                )
                try:
                    dst_fd = os.open(
                        parts[-1],
                        os.O_WRONLY
                        | os.O_CREAT
                        | os.O_EXCL
                        | getattr(os, "O_NOFOLLOW", 0),
                        expected_mode,
                        dir_fd=dst_parent_fd,
                    )
                    try:
                        digest = hashlib.sha256()
                        size = 0
                        while chunk := os.read(src_fd, _STREAM_CHUNK_BYTES):
                            digest.update(chunk)
                            size += len(chunk)
                            view = memoryview(chunk)
                            while view:
                                view = view[os.write(dst_fd, view) :]
                        if (
                            size != expected_size
                            or digest.hexdigest() != expected_sha256
                        ):
                            raise RuntimeError("backup file verification failed")
                        os.fchmod(dst_fd, expected_mode)
                        if sync:
                            os.fsync(dst_fd)
                    finally:
                        os.close(dst_fd)
                    if sync:
                        os.fsync(dst_parent_fd)
                finally:
                    os.close(dst_parent_fd)
            finally:
                os.close(src_fd)
        finally:
            os.close(src_parent_fd)

    def _copy_artifact_to_staging(
        self,
        *,
        relative: str,
        expected_sha256: str,
        expected_size: int,
        staging_fd: int,
        sync: bool = True,
    ) -> dict[str, Any]:
        parts = self._parts(relative)
        dst_relative = f"artifacts/{relative}"
        dst_parts = self._parts(dst_relative)
        src_parent_fd = self._open_dir_chain(
            self.artifacts._root_fd, parts[:-1], create=False
        )
        try:
            src_fd = os.open(
                parts[-1],
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=src_parent_fd,
            )
            try:
                src_meta = os.fstat(src_fd)
                if not stat.S_ISREG(src_meta.st_mode) or src_meta.st_nlink != 1:
                    raise RuntimeError("artifact object is unsafe")
                if src_meta.st_size != expected_size:
                    raise RuntimeError("artifact size verification failed")
                dst_parent_fd = self._open_dir_chain(
                    staging_fd, dst_parts[:-1], create=True, sync=sync
                )
                try:
                    dst_fd = os.open(
                        dst_parts[-1],
                        os.O_WRONLY
                        | os.O_CREAT
                        | os.O_EXCL
                        | getattr(os, "O_NOFOLLOW", 0),
                        0o600,
                        dir_fd=dst_parent_fd,
                    )
                    try:
                        if self._try_reflink(src_fd, dst_fd):
                            os.fchmod(dst_fd, 0o600)
                            if sync:
                                os.fsync(dst_fd)
                            dst_meta = os.fstat(dst_fd)
                            if (
                                not stat.S_ISREG(dst_meta.st_mode)
                                or dst_meta.st_nlink != 1
                                or dst_meta.st_size != expected_size
                            ):
                                raise RuntimeError(
                                    "backup artifact reflink verification failed"
                                )
                        else:
                            os.ftruncate(dst_fd, 0)
                            os.lseek(dst_fd, 0, os.SEEK_SET)
                            os.lseek(src_fd, 0, os.SEEK_SET)
                            digest = hashlib.sha256()
                            size = 0
                            while chunk := os.read(src_fd, _STREAM_CHUNK_BYTES):
                                digest.update(chunk)
                                size += len(chunk)
                                view = memoryview(chunk)
                                while view:
                                    view = view[os.write(dst_fd, view) :]
                            if size != expected_size:
                                raise RuntimeError("artifact size verification failed")
                            if digest.hexdigest() != expected_sha256:
                                raise RuntimeError(
                                    "artifact integrity verification failed"
                                )
                            os.fchmod(dst_fd, 0o600)
                            if sync:
                                os.fsync(dst_fd)
                    finally:
                        os.close(dst_fd)
                    if sync:
                        os.fsync(dst_parent_fd)
                finally:
                    os.close(dst_parent_fd)
            finally:
                os.close(src_fd)
        finally:
            os.close(src_parent_fd)
        return {
            "path": dst_relative,
            "sha256": expected_sha256,
            "size": expected_size,
            "mode": 0o600,
        }

    @classmethod
    def _validate_retained_artifact_receipt_types(
        cls,
        *,
        relative: object,
        digest: object,
        size: object,
        availability: object,
        immutable: object,
    ) -> tuple[str, str, int, str, int]:
        if (
            type(relative) is not str
            or type(digest) is not str
            or type(size) is not int
            or type(availability) is not str
            or type(immutable) is not int
        ):
            raise RuntimeError("pre-migration retained artifact receipt is invalid")
        return relative, digest, size, availability, immutable

    @classmethod
    def _validate_retained_artifact_receipt(
        cls,
        *,
        relative: object,
        digest: object,
        size: object,
        availability: object,
        immutable: object,
    ) -> tuple[str, str, int, str, int]:
        relative, digest, size, availability, immutable = (
            cls._validate_retained_artifact_receipt_types(
                relative=relative,
                digest=digest,
                size=size,
                availability=availability,
                immutable=immutable,
            )
        )
        if (
            availability not in _RETAINED_ARTIFACT_STATES
            or immutable != 1
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
            or size < 0
            or size > _SQLITE_INTEGER_MAX
            or relative != f"sha256/{digest[:2]}/{digest}"
        ):
            raise RuntimeError("pre-migration retained artifact receipt is invalid")
        cls._parts(relative)
        return relative, digest, size, availability, immutable

    def _verify_sealed_backup_stores(
        self, backup_id: str, manifest: Mapping[str, Any]
    ) -> None:
        package_fd = self._open_package(backup_id)
        try:
            root = f"/proc/self/fd/{package_fd}"
            sqlite_path = f"{root}/stats-metadata.sqlite3"
            connection = sqlite3.connect(
                f"file:{sqlite_path}?mode=ro&immutable=1", uri=True
            )
            try:
                integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
                foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
                schema = int(connection.execute("PRAGMA user_version").fetchone()[0])
                counts = {
                    key: int(
                        connection.execute(
                            f'SELECT count(*) FROM "{key.replace(chr(34), chr(34) * 2)}"'
                        ).fetchone()[0]
                    )
                    for key in manifest["table_counts"]
                }
            finally:
                connection.close()
            if (
                integrity != "ok"
                or foreign_keys
                or schema != manifest["schemas"]["sqlite"]
                or counts != manifest["table_counts"]
            ):
                raise RuntimeError("backup SQLite integrity verification failed")

            manifest_paths = {str(item["path"]) for item in manifest["files"]}
            analytical = duckdb.connect(
                f"{root}/stats-analytics.duckdb",
                read_only=True,
                config={"enable_external_access": "false"},
            )
            try:
                probe = int(analytical.sql("SELECT 1").fetchone()[0])
                version_rows = analytical.sql(
                    "SELECT version FROM bms_schema_version ORDER BY version"
                ).fetchall()
                required_tables = {
                    "bms_dataset_registry",
                    "bms_run_input_registry",
                    "bms_run_output_registry",
                    "bms_schema_version",
                }
                tables = {
                    str(row[0])
                    for row in analytical.execute(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema='main'"
                    ).fetchall()
                }
                if (
                    probe != 1
                    or version_rows != [(manifest["schemas"]["duckdb"],)]
                    or not (required_tables <= tables)
                ):
                    raise RuntimeError("backup DuckDB integrity verification failed")

                dataset_rows = analytical.sql(
                    "SELECT dataset_version_id,relation_name,row_count,parquet_sha256 "
                    "FROM bms_dataset_registry"
                ).fetchall()
                ri_cols = {
                    str(col_row[0])
                    for col_row in analytical.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema='main' AND table_name='bms_run_input_registry'"
                    ).fetchall()
                }
                if {"storage_mode", "parquet_sha256"} <= ri_cols:
                    input_rows = analytical.sql(
                        "SELECT relation_name,item_count,source_dataset_version_id,"
                        "parquet_sha256,storage_mode FROM bms_run_input_registry"
                    ).fetchall()
                else:
                    input_rows = [
                        (r[0], r[1], r[2], None, "table")
                        for r in analytical.sql(
                            "SELECT relation_name,item_count,source_dataset_version_id "
                            "FROM bms_run_input_registry"
                        ).fetchall()
                    ]
                ro_cols = {
                    str(col_row[0])
                    for col_row in analytical.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema='main' AND table_name='bms_run_output_registry'"
                    ).fetchall()
                }
                if "storage_mode" in ro_cols:
                    output_rows = analytical.sql(
                        "SELECT relation_name,item_count,parquet_sha256,storage_mode "
                        "FROM bms_run_output_registry"
                    ).fetchall()
                else:
                    output_rows = [
                        (r[0], r[1], r[2], "table")
                        for r in analytical.sql(
                            "SELECT relation_name,item_count,parquet_sha256 "
                            "FROM bms_run_output_registry"
                        ).fetchall()
                    ]
                relations = {
                    "datasets": len(dataset_rows),
                    "run_inputs": len(input_rows),
                    "run_outputs": len(output_rows),
                    "schema_version": ANALYTICS_SCHEMA_VERSION,
                }
                if relations != manifest["relations"]:
                    raise RuntimeError("backup DuckDB relation counts differ")

                dataset_ids = {str(row[0]) for row in dataset_rows}
                for _, relation_name, row_count, parquet_sha256 in dataset_rows:
                    name = str(relation_name)
                    if name in tables:
                        quoted = name.replace(chr(34), chr(34) * 2)
                        actual = int(
                            analytical.execute(
                                f'SELECT count(*) FROM "{quoted}"'
                            ).fetchone()[0]
                        )
                        if actual != int(row_count):
                            raise RuntimeError(
                                "backup DuckDB dataset relation verification failed"
                            )
                    else:
                        digest = str(parquet_sha256 or "")
                        if (
                            len(digest) != 64
                            or f"artifacts/sha256/{digest[:2]}/{digest}"
                            not in manifest_paths
                        ):
                            raise RuntimeError(
                                "backup DuckDB dataset artifact verification failed"
                            )
                for (
                    relation_name,
                    item_count,
                    source_dataset_id,
                    parquet_sha256,
                    storage_mode,
                ) in input_rows:
                    name = str(relation_name)
                    mode = str(storage_mode or "table")
                    if mode == "parquet_artifact":
                        digest = str(parquet_sha256 or "")
                        if (
                            len(digest) != 64
                            or f"artifacts/sha256/{digest[:2]}/{digest}"
                            not in manifest_paths
                        ):
                            raise RuntimeError(
                                "backup DuckDB run input artifact verification failed"
                            )
                    elif name in tables:
                        quoted = name.replace(chr(34), chr(34) * 2)
                        actual = int(
                            analytical.execute(
                                f'SELECT count(*) FROM "{quoted}"'
                            ).fetchone()[0]
                        )
                        if actual != int(item_count):
                            raise RuntimeError(
                                "backup DuckDB run input relation verification failed"
                            )
                    elif str(source_dataset_id or "") not in dataset_ids:
                        raise RuntimeError(
                            "backup DuckDB run input source verification failed"
                        )
                for (
                    relation_name,
                    item_count,
                    parquet_sha256,
                    storage_mode,
                ) in output_rows:
                    name = str(relation_name)
                    mode = str(storage_mode or "table")
                    if mode == "parquet_artifact":
                        digest = str(parquet_sha256 or "")
                        if (
                            len(digest) != 64
                            or f"artifacts/sha256/{digest[:2]}/{digest}"
                            not in manifest_paths
                        ):
                            raise RuntimeError(
                                "backup DuckDB run output artifact verification failed"
                            )
                    elif name in tables:
                        quoted = name.replace(chr(34), chr(34) * 2)
                        actual = int(
                            analytical.execute(
                                f'SELECT count(*) FROM "{quoted}"'
                            ).fetchone()[0]
                        )
                        if actual != int(item_count):
                            raise RuntimeError(
                                "backup DuckDB run output relation verification failed"
                            )
                    else:
                        raise RuntimeError(
                            "backup DuckDB run output relation verification failed"
                        )
            finally:
                analytical.close()
        finally:
            os.close(package_fd)

    def create_backup(self) -> dict[str, Any]:
        backup_id = f"bkp_{uuid.uuid4().hex}"
        staging_name = f".staging-{backup_id}"
        with self.coordination.snapshot():
            self._verify_backup_root()
            os.mkdir(staging_name, 0o700, dir_fd=self._root_fd)
            staging_fd = os.open(
                staging_name,
                os.O_RDONLY
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=self._root_fd,
            )
            try:
                stage_path = self.root / staging_name
                self.metadata.backup_to(stage_path / "stats-metadata.sqlite3")
                os.chmod(stage_path / "stats-metadata.sqlite3", 0o600)
                table_counts = self.metadata.table_counts()
                receipts = self.metadata.list_all_artifacts()
                sqlite_schema_version = self.metadata.schema_version
                sqlite_readiness = self.metadata.readiness_status()

                receipts_by_path: dict[str, dict[str, Any]] = {}
                for receipt in receipts:
                    relative = str(receipt["relative_path"])
                    digest = str(receipt["sha256"])
                    size = int(receipt.get("byte_size", receipt["size_bytes"]))
                    immutable = bool(receipt.get("immutable", True))
                    if not immutable:
                        raise RuntimeError("artifact receipt must be immutable")
                    prior = receipts_by_path.get(relative)
                    if prior is not None:
                        prior_size = int(prior.get("byte_size", prior["size_bytes"]))
                        if str(prior["sha256"]) != digest or prior_size != size:
                            raise RuntimeError("backup artifact receipts contradict")
                    else:
                        receipts_by_path[relative] = receipt

                catalogued = set(receipts_by_path)
                artifact_files: list[dict[str, Any]] = []
                batch_sync = _sync_filesystem(staging_fd)
                with self.artifacts.completion_guard():
                    physical_paths = self.artifacts.list_relative_paths()
                    missing = catalogued - physical_paths
                    if missing:
                        raise RuntimeError("backup artifact closure is incomplete")
                    for relative in sorted(catalogued):
                        receipt = receipts_by_path[relative]
                        artifact_files.append(
                            self._copy_artifact_to_staging(
                                relative=relative,
                                expected_sha256=str(receipt["sha256"]),
                                expected_size=int(
                                    receipt.get("byte_size", receipt["size_bytes"])
                                ),
                                staging_fd=staging_fd,
                                sync=not batch_sync,
                            )
                        )

                self.analytics.checkpoint_copy(stage_path / "stats-analytics.duckdb")
                os.chmod(stage_path / "stats-analytics.duckdb", 0o600)
                relations = self.analytics.registry_status()
                duckdb_readiness = self.analytics.readiness_status()

                files = [
                    self._stream_file_record(staging_fd, "stats-metadata.sqlite3"),
                    self._stream_file_record(staging_fd, "stats-analytics.duckdb"),
                    *artifact_files,
                ]
                manifest = {
                    "format": "bms-stats-full-backup",
                    "format_version": 1,
                    "backup_id": backup_id,
                    "created_at": datetime.now(UTC)
                    .isoformat(timespec="microseconds")
                    .replace("+00:00", "Z"),
                    "application_version": self.settings.version,
                    "schemas": {
                        "sqlite": sqlite_schema_version,
                        "duckdb": ANALYTICS_SCHEMA_VERSION,
                    },
                    "store_integrity": {
                        "sqlite": sqlite_readiness,
                        "duckdb": duckdb_readiness,
                    },
                    "table_counts": table_counts,
                    "relations": relations,
                    "artifact_closure": {
                        "receipts": len(receipts),
                        "objects": len(catalogued),
                        "orphan_objects": len(physical_paths - catalogued),
                    },
                    "files": files,
                }
                manifest_bytes = json.dumps(
                    manifest, sort_keys=True, separators=(",", ":"), allow_nan=False
                ).encode()
                self._write_bytes(staging_fd, "manifest.json", manifest_bytes)
                self._write_bytes(
                    staging_fd,
                    "manifest.sha256",
                    (hashlib.sha256(manifest_bytes).hexdigest() + "\n").encode(),
                )
                if batch_sync and not _sync_filesystem(staging_fd):
                    raise RuntimeError("backup filesystem sync failed")
                os.fsync(staging_fd)
                self._verify_backup_root()
                os.rename(
                    staging_name,
                    backup_id,
                    src_dir_fd=self._root_fd,
                    dst_dir_fd=self._root_fd,
                )
                os.fsync(self._root_fd)
            except Exception:
                self._remove_tree_at(self._root_fd, staging_name)
                raise
            finally:
                os.close(staging_fd)

        try:
            verified = self.verify_backup(backup_id)
            self._verify_sealed_backup_stores(backup_id, manifest)
        except Exception:
            self._remove_tree_at(self._root_fd, backup_id)
            os.fsync(self._root_fd)
            raise
        return verified

    def _open_package(self, backup_id: str, *, pre_migration: bool = False) -> int:
        pattern = _UPGRADE_BACKUP_ID if pre_migration else _BACKUP_ID
        if not pattern.fullmatch(backup_id):
            raise ValueError("invalid backup ID")
        self._verify_backup_root()
        try:
            return os.open(
                backup_id,
                os.O_RDONLY
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=self._root_fd,
            )
        except OSError as exc:
            raise KeyError("backup does not exist") from exc

    def _verify_package_fd(
        self,
        package_fd: int,
        *,
        expected_id: str,
        pre_migration: bool = False,
    ) -> dict[str, Any]:
        try:
            manifest_bytes, manifest_mode = self._read_bytes(
                package_fd, "manifest.json"
            )
            sidecar, sidecar_mode = self._read_bytes(package_fd, "manifest.sha256")
        except Exception as exc:
            raise RuntimeError("backup seal verification failed") from exc
        expected_sidecar = hashlib.sha256(manifest_bytes).hexdigest()
        if sidecar.decode(errors="replace").strip() != expected_sidecar:
            raise RuntimeError("backup sidecar verification failed")
        if manifest_mode & 0o077 or sidecar_mode & 0o077:
            raise RuntimeError("backup file modes are not restrictive")
        try:
            manifest = json.loads(manifest_bytes)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("backup manifest verification failed") from exc
        expected_format = (
            "bms-stats-pre-migration-backup"
            if pre_migration
            else "bms-stats-full-backup"
        )
        if (
            not isinstance(manifest, dict)
            or manifest.get("format") != expected_format
            or manifest.get("format_version") != 1
            or manifest.get("backup_id") != expected_id
            or not isinstance(manifest.get("files"), list)
        ):
            raise RuntimeError("backup manifest verification failed")
        expected_files = {"manifest.json", "manifest.sha256"}
        seen: set[str] = set()
        for raw in manifest["files"]:
            if not isinstance(raw, dict):
                raise RuntimeError("backup manifest file record is invalid")
            relative = str(raw.get("path", ""))
            self._parts(relative)
            if relative in seen:
                raise RuntimeError("backup manifest contains duplicate files")
            seen.add(relative)
            try:
                digest, size, mode = self._stream_hash_file(package_fd, relative)
            except Exception as exc:
                raise RuntimeError("backup file verification failed") from exc
            if (
                size != raw.get("size")
                or digest != raw.get("sha256")
                or mode != raw.get("mode")
                or mode & 0o077
            ):
                raise RuntimeError("backup file verification failed")
            expected_files.add(relative)
        actual_files, _ = self._inventory(package_fd)
        if actual_files != expected_files:
            raise RuntimeError("backup contains missing or extra files")
        if not {"stats-metadata.sqlite3", "stats-analytics.duckdb"} <= seen:
            raise RuntimeError("backup store closure is incomplete")
        artifact_files = {item for item in seen if item.startswith("artifacts/")}
        closure = manifest.get("artifact_closure", {})
        if not isinstance(closure, dict) or len(artifact_files) != closure.get(
            "objects"
        ):
            raise RuntimeError("backup artifact closure verification failed")
        if pre_migration:
            source_schemas = manifest.get("source_schemas")
            upgrade_targets = manifest.get("upgrade_targets")
            sqlite_counts = manifest.get("sqlite_table_counts")
            analytical_counts = manifest.get("analytical_table_counts")
            availability_counts = closure.get("availability_states")
            if (
                not isinstance(source_schemas, dict)
                or set(source_schemas) != {"sqlite", "duckdb"}
                or not all(
                    type(value) is int and value > 0
                    for value in source_schemas.values()
                )
                or not isinstance(upgrade_targets, dict)
                or not all(type(value) is int for value in upgrade_targets.values())
                or upgrade_targets
                != {
                    "sqlite": METADATA_SCHEMA_VERSION,
                    "duckdb": ANALYTICS_SCHEMA_VERSION,
                }
                or any(
                    source_schemas[key] > upgrade_targets[key]
                    for key in ("sqlite", "duckdb")
                )
                or source_schemas == upgrade_targets
                or not self._valid_count_map(sqlite_counts)
                or not self._valid_count_map(analytical_counts)
                or type(closure.get("receipts")) is not int
                or closure["receipts"] < closure["objects"]
                or (
                    availability_counts is not None
                    and (
                        not self._valid_count_map(availability_counts)
                        or set(availability_counts) - _RETAINED_ARTIFACT_STATES
                        or sum(availability_counts.values()) != closure["receipts"]
                    )
                )
            ):
                raise RuntimeError("pre-migration backup manifest verification failed")
        return manifest

    @staticmethod
    def _valid_count_map(value: object) -> bool:
        return isinstance(value, dict) and all(
            isinstance(key, str) and bool(key) and type(count) is int and count >= 0
            for key, count in value.items()
        )

    def verify_backup(self, backup_id: str) -> dict[str, Any]:
        package_fd = self._open_package(backup_id)
        try:
            manifest = self._verify_package_fd(package_fd, expected_id=backup_id)
        finally:
            os.close(package_fd)
        return {
            "backup_id": backup_id,
            "status": "verified",
            "summary": {
                "application_version": manifest["application_version"],
                "schemas": manifest["schemas"],
                "artifact_count": manifest["artifact_closure"]["objects"],
                "relations": manifest["relations"],
                "table_counts": manifest["table_counts"],
            },
        }

    def restore_backup(
        self,
        backup_id: str,
        target_root: str | Path,
        *,
        pre_migration: bool = False,
    ) -> dict[str, Any]:
        target = reject_symlink_components(target_root, label="restore target")
        if target.exists() or os.path.lexists(target):
            raise FileExistsError(target)
        if self._overlaps(target, self.settings.state_root) or self._overlaps(
            target, self.settings.backup_root
        ):
            raise ValueError(
                "restore target must be isolated from active and backup roots"
            )
        parent = reject_symlink_components(target.parent, label="restore parent")
        if not parent.is_dir():
            raise ValueError("restore parent must be an existing directory")
        parent_fd = os.open(
            parent,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        self._verify_parent_identity(parent, parent_fd)
        package_fd = self._open_package(backup_id, pre_migration=pre_migration)
        try:
            manifest = self._verify_package_fd(
                package_fd,
                expected_id=backup_id,
                pre_migration=pre_migration,
            )
            staging_name = f".restore-{uuid.uuid4().hex}"
            os.mkdir(staging_name, 0o700, dir_fd=parent_fd)
            staging_fd = os.open(
                staging_name,
                os.O_RDONLY
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent_fd,
            )
            try:
                batch_sync = _sync_filesystem(staging_fd)
                for record in manifest["files"]:
                    relative = str(record["path"])
                    self._copy_verified_member(
                        package_fd,
                        staging_fd,
                        relative,
                        expected_sha256=str(record["sha256"]),
                        expected_size=int(record["size"]),
                        expected_mode=int(record["mode"]),
                        sync=not batch_sync,
                    )
                if batch_sync and not _sync_filesystem(staging_fd):
                    raise RuntimeError("restore filesystem sync failed")
                os.fsync(staging_fd)
                acceptance = (
                    self._accept_pre_migration_isolated(staging_fd, manifest)
                    if pre_migration
                    else self._accept_isolated(staging_fd, manifest)
                )
                self._verify_parent_identity(parent, parent_fd)
                if os.path.lexists(target):
                    raise RuntimeError("restore target appeared during validation")
                os.rename(
                    staging_name,
                    target.name,
                    src_dir_fd=parent_fd,
                    dst_dir_fd=parent_fd,
                )
                os.fsync(parent_fd)
            except Exception:
                self._remove_tree_at(parent_fd, staging_name)
                raise
            finally:
                os.close(staging_fd)
        finally:
            os.close(package_fd)
            os.close(parent_fd)
        return {
            "backup_id": backup_id,
            "backup_format": "pre-migration" if pre_migration else "full",
            "status": "verified",
            **acceptance,
        }

    @classmethod
    def _remove_tree_at(cls, parent_fd: int, name: str) -> None:
        try:
            child_fd = os.open(
                name,
                os.O_RDONLY
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent_fd,
            )
        except FileNotFoundError:
            return
        try:
            for entry in os.listdir(child_fd):
                metadata = os.stat(entry, dir_fd=child_fd, follow_symlinks=False)
                if stat.S_ISDIR(metadata.st_mode) and not stat.S_ISLNK(
                    metadata.st_mode
                ):
                    cls._remove_tree_at(child_fd, entry)
                else:
                    os.unlink(entry, dir_fd=child_fd)
        finally:
            os.close(child_fd)
        os.rmdir(name, dir_fd=parent_fd)

    def _verify_parent_identity(self, path: Path, descriptor: int) -> None:
        try:
            current = os.stat(path, follow_symlinks=False)
        except OSError as exc:
            raise RuntimeError("restore parent changed during validation") from exc
        if stat.S_ISLNK(current.st_mode) or self._identity(current) != self._identity(
            os.fstat(descriptor)
        ):
            raise RuntimeError("restore parent changed during validation")

    @staticmethod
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

    @staticmethod
    def _analytical_table_counts(
        connection: duckdb.DuckDBPyConnection,
    ) -> dict[str, int]:
        names = [
            str(row[0])
            for row in connection.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='main' AND table_type='BASE TABLE' "
                "ORDER BY table_name"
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

    def _accept_pre_migration_isolated(
        self, staging_fd: int, manifest: Mapping[str, Any]
    ) -> dict[str, Any]:
        root = f"/proc/self/fd/{staging_fd}"
        sqlite_path = f"{root}/stats-metadata.sqlite3"
        with sqlite3.connect(
            f"file:{sqlite_path}?mode=ro&immutable=1", uri=True
        ) as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
            schema = int(connection.execute("PRAGMA user_version").fetchone()[0])
            sqlite_counts = self._sqlite_table_counts(connection)
            receipts = connection.execute(
                "SELECT relative_path,sha256,size_bytes,availability_state,immutable "
                "FROM artifacts ORDER BY relative_path,artifact_id"
            ).fetchall()
        if (
            integrity != "ok"
            or foreign_keys
            or schema != manifest["source_schemas"]["sqlite"]
            or sqlite_counts != manifest["sqlite_table_counts"]
        ):
            raise RuntimeError("pre-migration SQLite acceptance failed")

        unique: dict[str, tuple[str, int]] = {}
        availability_states: dict[str, int] = {}
        for (
            raw_relative,
            raw_digest,
            raw_size,
            raw_availability,
            raw_immutable,
        ) in receipts:
            relative, digest, size, availability, _ = (
                self._validate_retained_artifact_receipt(
                    relative=raw_relative,
                    digest=raw_digest,
                    size=raw_size,
                    availability=raw_availability,
                    immutable=raw_immutable,
                )
            )
            prior = unique.get(relative)
            if prior is not None and prior != (digest, size):
                raise RuntimeError(
                    "pre-migration restored artifact receipts contradict"
                )
            unique[relative] = (digest, size)
            availability_states[availability] = (
                availability_states.get(availability, 0) + 1
            )
        closure = manifest["artifact_closure"]
        if (
            len(receipts) != closure["receipts"]
            or len(unique) != closure["objects"]
            or (
                closure.get("availability_states") is not None
                and availability_states != closure["availability_states"]
            )
        ):
            raise RuntimeError("pre-migration restored artifact closure differs")
        for relative, (digest, size) in unique.items():
            actual_digest, actual_size, _ = self._stream_hash_file(
                staging_fd, f"artifacts/{relative}"
            )
            if actual_size != size or actual_digest != digest:
                raise RuntimeError(
                    "pre-migration restored artifact verification failed"
                )

        analytical = duckdb.connect(
            f"{root}/stats-analytics.duckdb",
            read_only=True,
            config={"enable_external_access": "false"},
        )
        try:
            version = analytical.execute(
                "SELECT max(version) FROM bms_schema_version"
            ).fetchone()[0]
            analytical_counts = self._analytical_table_counts(analytical)
        finally:
            analytical.close()
        if (
            int(version) != manifest["source_schemas"]["duckdb"]
            or analytical_counts != manifest["analytical_table_counts"]
        ):
            raise RuntimeError("pre-migration DuckDB acceptance failed")
        return {
            "artifact_count": len(unique),
            "source_schemas": manifest["source_schemas"],
            "sqlite_table_counts": sqlite_counts,
            "analytical_table_counts": analytical_counts,
        }

    def _accept_isolated(
        self, staging_fd: int, manifest: Mapping[str, Any]
    ) -> dict[str, Any]:
        root = f"/proc/self/fd/{staging_fd}"
        sqlite_path = f"{root}/stats-metadata.sqlite3"
        with sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True) as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
            schema = int(connection.execute("PRAGMA user_version").fetchone()[0])
            run = connection.execute(
                "SELECT run_id,result_artifact_id FROM runs "
                "WHERE status='completed' ORDER BY created_at LIMIT 1"
            ).fetchone()
            counts = {
                key: int(
                    connection.execute(f"SELECT count(*) FROM {key}").fetchone()[0]
                )
                for key in manifest["table_counts"]
            }
        if integrity != "ok" or foreign_keys or schema != manifest["schemas"]["sqlite"]:
            raise RuntimeError("backup restored SQLite acceptance failed")
        if counts != manifest["table_counts"]:
            raise RuntimeError("backup restored table counts differ")
        analytical = duckdb.connect(
            f"{root}/stats-analytics.duckdb",
            read_only=True,
            config={"enable_external_access": "false"},
        )
        try:
            analytical.sql("SELECT version FROM bms_schema_version").fetchall()
            relations = {
                "datasets": int(
                    analytical.sql(
                        "SELECT count(*) FROM bms_dataset_registry"
                    ).fetchone()[0]
                ),
                "run_inputs": int(
                    analytical.sql(
                        "SELECT count(*) FROM bms_run_input_registry"
                    ).fetchone()[0]
                ),
                "run_outputs": int(
                    analytical.sql(
                        "SELECT count(*) FROM bms_run_output_registry"
                    ).fetchone()[0]
                ),
                "schema_version": 1,
            }
        finally:
            analytical.close()
        if relations != manifest["relations"]:
            raise RuntimeError("backup restored analytical counts differ")
        if run is not None:
            with sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True) as connection:
                artifact = connection.execute(
                    "SELECT relative_path,sha256,size_bytes FROM artifacts WHERE artifact_id=?",
                    (run[1],),
                ).fetchone()
            if artifact is None:
                raise RuntimeError("backup restored run acceptance failed")
            relative = f"artifacts/{artifact[0]}"
            actual_digest, actual_size, _ = self._stream_hash_file(staging_fd, relative)
            if actual_size != artifact[2] or actual_digest != artifact[1]:
                raise RuntimeError("backup restored run artifact acceptance failed")
        return {
            "run_acceptance_id": str(run[0]) if run is not None else None,
            "artifact_count": manifest["artifact_closure"]["objects"],
            "relations": relations,
        }
