"""Versioned SQLite metadata/control repository.

Only typed operations are public. Routers and adapters never receive a connection or
a free-form query facility.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import UTC, datetime
import hashlib
import json
import math
from importlib.resources import files
from pathlib import Path
import os
import re
import shutil
import sqlite3
import threading
import time
from typing import Any, Callable, Iterator, Mapping, NoReturn, Sequence
import uuid

from bms_stats_toolkit.config import reject_symlink_components

SCHEMA_VERSION = 5
MAX_COMPACT_SUMMARY_BYTES = 8192
MAX_COMPACT_SUMMARY_STRING_LEN = 256
MAX_RUN_TITLE_LEN = 200
MAX_RUN_NOTES_LEN = 4000
MAX_FIGURE_SETTINGS_BYTES = 65536
MAX_FIGURE_SETTINGS_PANELS = 64
DEFAULT_WORKSPACE_ID = "ws_default"
_UNSET = object()

_ALLOWED_SCALES = frozenset({"linear", "log"})
_ALLOWED_PALETTES = frozenset(
    {"okabe-ito", "viridis", "cividis", "plasma", "rdbu", "portland"}
)
_ALLOWED_GROUP_STYLES = frozenset({"box-beeswarm", "violin-box", "bar-error"})
_ALLOWED_ERROR_BAR_MODES = frozenset({"sd", "sem", "ci95"})
_ALLOWED_SURFACE_MODES = frozenset({"contour", "surface3d"})
_ALLOWED_HEATMAP_ORDERS = frozenset({"original", "clustered"})
_ALLOWED_EXPORT_DPI = frozenset({1, 2, 3})
_FIGURE_STRING_LIMITS = {
    "title": 200,
    "subtitle": 300,
    "caption": 2000,
    "xLabel": 200,
    "yLabel": 200,
}


class RunRevisionConflict(RuntimeError):
    """Raised when a run metadata update fails optimistic concurrency."""


def normalize_run_title(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("run title must be a string")
    normalized = value.strip()
    if not normalized:
        return None
    if len(normalized) > MAX_RUN_TITLE_LEN:
        raise ValueError(f"run title must contain at most {MAX_RUN_TITLE_LEN} characters")
    return normalized


def normalize_run_notes(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("run notes must be a string")
    normalized = value.strip()
    if not normalized:
        return None
    if len(normalized) > MAX_RUN_NOTES_LEN:
        raise ValueError(f"run notes must contain at most {MAX_RUN_NOTES_LEN} characters")
    return normalized


def _normalize_panel_figure_patch(panel_key: Any, raw_patch: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(panel_key, str) or not panel_key.strip() or len(panel_key) > 128:
        raise ValueError("figure_settings panel key must be a 1-128 character string")
    key = panel_key.strip()
    if raw_patch is None:
        return key, {}
    if not isinstance(raw_patch, Mapping):
        raise ValueError(f"figure_settings[{key!r}] must be an object")
    clean: dict[str, Any] = {}
    for field, val in raw_patch.items():
        if field in _FIGURE_STRING_LIMITS:
            if not isinstance(val, str):
                raise ValueError(f"figure_settings.{field} must be a string")
            if len(val) > _FIGURE_STRING_LIMITS[field]:
                raise ValueError(
                    f"figure_settings.{field} must contain at most {_FIGURE_STRING_LIMITS[field]} characters"
                )
            clean[field] = val
        elif field in {"xScale", "yScale"}:
            if not isinstance(val, str) or val not in _ALLOWED_SCALES:
                raise ValueError(f"figure_settings.{field} must be 'linear' or 'log'")
            clean[field] = val
        elif field == "palette":
            if not isinstance(val, str) or val not in _ALLOWED_PALETTES:
                raise ValueError("figure_settings.palette is unsupported")
            clean[field] = val
        elif field == "groupStyle":
            if not isinstance(val, str) or val not in _ALLOWED_GROUP_STYLES:
                raise ValueError("figure_settings.groupStyle is unsupported")
            clean[field] = val
        elif field == "errorBarMode":
            if not isinstance(val, str) or val not in _ALLOWED_ERROR_BAR_MODES:
                raise ValueError("figure_settings.errorBarMode is unsupported")
            clean[field] = val
        elif field == "surfaceMode":
            if not isinstance(val, str) or val not in _ALLOWED_SURFACE_MODES:
                raise ValueError("figure_settings.surfaceMode is unsupported")
            clean[field] = val
        elif field == "heatmapOrder":
            if not isinstance(val, str) or val not in _ALLOWED_HEATMAP_ORDERS:
                raise ValueError("figure_settings.heatmapOrder is unsupported")
            clean[field] = val
        elif field == "showSignificanceBrackets":
            if not isinstance(val, bool):
                raise ValueError("figure_settings.showSignificanceBrackets must be a boolean")
            clean[field] = val
        elif field == "fontSize":
            if isinstance(val, bool) or not isinstance(val, int) or not (8 <= val <= 24):
                raise ValueError("figure_settings.fontSize must be an integer between 8 and 24")
            clean[field] = val
        elif field == "binCount":
            if val is None:
                clean[field] = None
            elif isinstance(val, bool) or not isinstance(val, int) or not (2 <= val <= 200):
                raise ValueError("figure_settings.binCount must be null or an integer between 2 and 200")
            else:
                clean[field] = val
        elif field == "exportDpi":
            if isinstance(val, bool) or not isinstance(val, int) or val not in _ALLOWED_EXPORT_DPI:
                raise ValueError("figure_settings.exportDpi must be 1, 2, or 3")
            clean[field] = val
        else:
            raise ValueError(f"unknown figure_settings field: {field}")
    return key, clean


def normalize_figure_settings(value: Any) -> dict[str, dict[str, Any]]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("figure_settings must be an object")
    if len(value) > MAX_FIGURE_SETTINGS_PANELS:
        raise ValueError(
            f"figure_settings may contain at most {MAX_FIGURE_SETTINGS_PANELS} panels"
        )
    normalized: dict[str, dict[str, Any]] = {}
    for panel_key, raw_patch in value.items():
        key, patch = _normalize_panel_figure_patch(panel_key, raw_patch)
        if patch:
            normalized[key] = patch
    encoded = canonical_json(normalized).encode("utf-8")
    if len(encoded) > MAX_FIGURE_SETTINGS_BYTES:
        raise ValueError(
            f"figure_settings must not exceed {MAX_FIGURE_SETTINGS_BYTES} bytes"
        )
    return normalized


def parse_figure_settings_json(raw: Any) -> dict[str, dict[str, Any]]:
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for k, v in parsed.items():
        if isinstance(k, str) and isinstance(v, dict):
            out[k] = v
    return out
TERMINAL_STATUSES = {"completed", "rejected", "failed", "recovery_required"}
UTC_BOUND_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$")
ALLOWED_TRANSITIONS = {
    "accepted": {"validating", "rejected", "failed", "recovery_required"},
    "validating": {"prepared", "rejected", "failed", "recovery_required"},
    "prepared": {"running", "failed", "recovery_required"},
    "running": {"materializing", "rejected", "failed", "recovery_required"},
    "materializing": {"completed", "failed", "recovery_required"},
}
PORTABLE_TABLES = (
    "workspaces",
    "sources",
    "datasets",
    "dataset_versions",
    "columns",
    "column_lineage",
    "row_lineage",
    "runs",
    "run_parameters",
    "run_inputs",
    "run_outputs",
    "artifacts",
    "import_operations",
    "import_artifacts",
    "run_events",
    "idempotency_claims",
    "audit_records",
)
PORTABLE_ID_COLUMNS = {
    "workspaces": "workspace_id",
    "sources": "source_id",
    "datasets": "dataset_id",
    "dataset_versions": "dataset_version_id",
    "columns": "column_record_id",
    "runs": "run_id",
    "artifacts": "artifact_id",
    "import_operations": "import_operation_id",
    "run_events": "event_id",
    "audit_records": "audit_id",
}


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def new_id(prefix: str) -> str:
    # Millisecond time prefix keeps IDs sortable while random bits avoid coordination.
    return f"{prefix}_{int(time.time() * 1000):013x}{uuid.uuid4().hex[:19]}"


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def compact_summary_payload(
    result: Mapping[str, Any], *, max_bytes: int = MAX_COMPACT_SUMMARY_BYTES
) -> str:
    """Project scalar-only run summary fields bounded to max_bytes UTF-8."""
    projected = {
        str(key): value
        for key, value in result.items()
        if value is None
        or isinstance(value, (bool, int))
        or (isinstance(value, float) and math.isfinite(value))
        or (isinstance(value, str) and len(value) <= MAX_COMPACT_SUMMARY_STRING_LEN)
    }
    encoded = canonical_json(projected)
    if len(encoded.encode("utf-8")) <= max_bytes:
        return encoded
    bounded: dict[str, Any] = {}
    for key in sorted(projected):
        candidate = {**bounded, key: projected[key]}
        if len(canonical_json(candidate).encode("utf-8")) <= max_bytes:
            bounded[key] = projected[key]
    return canonical_json(bounded)


def normalize_utc_bound(value: str, *, label: str) -> str:
    if not isinstance(value, str) or UTC_BOUND_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{label} must be a strict UTC timestamp ending in Z")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError(f"{label} must be a valid UTC timestamp") from exc
    return parsed.isoformat(timespec="microseconds").replace("+00:00", "Z")


class MetadataStore:
    """SQLite lifecycle authority with forward-only migrations."""

    def __init__(self, path: str | Path, *, application_version: str) -> None:
        requested = reject_symlink_components(path, label="SQLite path")
        self.application_version = application_version
        self._writer_lock = threading.RLock()
        self._writer_connection: sqlite3.Connection | None = None
        requested.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        reject_symlink_components(requested, label="SQLite path")
        descriptor = os.open(
            requested,
            os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        try:
            os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)
        self.path = requested
        self._migrate()
        self._ensure_default_workspace()

    def _connect(self, *, readonly: bool = False) -> sqlite3.Connection:
        if readonly:
            connection = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        else:
            connection = sqlite3.connect(
                self.path, timeout=5.0, isolation_level=None, check_same_thread=False
            )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=5000")
            if not readonly:
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=FULL")
        except Exception:
            connection.close()
            raise
        return connection

    def _acquire_writer(self) -> sqlite3.Connection:
        if self._writer_connection is None:
            self._writer_connection = self._connect(readonly=False)
        return self._writer_connection

    def _reset_writer(self) -> None:
        connection = self._writer_connection
        self._writer_connection = None
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass

    def close(self) -> None:
        """Close the persistent writer connection cleanly."""
        with self._writer_lock:
            self._reset_writer()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect(readonly=True)
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._writer_lock:
            connection = self._acquire_writer()
            try:
                connection.execute("BEGIN IMMEDIATE")
                yield connection
                connection.commit()
            except sqlite3.DatabaseError:
                try:
                    if connection.in_transaction:
                        connection.rollback()
                except sqlite3.Error:
                    pass
                self._reset_writer()
                raise
            except Exception:
                try:
                    if connection.in_transaction:
                        connection.rollback()
                except sqlite3.Error:
                    self._reset_writer()
                raise

    def _migrate(self) -> None:
        with closing(self._connect()) as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"metadata database uses newer schema {version}; supported {SCHEMA_VERSION}"
            )
        if version not in range(SCHEMA_VERSION + 1):
            raise RuntimeError(f"unsupported metadata schema upgrade from {version}")
        for migration_version, name, filename in self._migration_definitions():
            if migration_version <= version:
                continue
            migration = (
                files("bms_stats_toolkit.persistence.migrations")
                .joinpath(filename)
                .read_text(encoding="utf-8")
            )
            digest = hashlib.sha256(migration.encode()).hexdigest()
            connection = self._connect()
            try:
                connection.execute("PRAGMA foreign_keys=OFF")
                connection.executescript("BEGIN IMMEDIATE;\n" + migration)
                connection.execute(
                    "INSERT INTO schema_migrations VALUES (?, ?, ?, ?, ?)",
                    (
                        migration_version,
                        name,
                        digest,
                        utc_now(),
                        self.application_version,
                    ),
                )
                connection.execute(f"PRAGMA user_version={migration_version}")
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            finally:
                connection.close()
            version = migration_version
        self._verify_migration_ledger()

    @staticmethod
    def _migration_definitions() -> tuple[tuple[int, str, str], ...]:
        return (
            (1, "initial", "001_initial.sql"),
            (2, "dataset_saga_lineage", "002_dataset_saga_lineage.sql"),
            (3, "run_evidence_fingerprints", "003_run_evidence_fingerprints.sql"),
            (4, "portable_workspaces", "004_portable_workspaces.sql"),
            (5, "run_presentation_metadata", "005_run_presentation_metadata.sql"),
        )

    def _verify_migration_ledger(self) -> None:
        expected = []
        for version, name, filename in self._migration_definitions():
            migration = (
                files("bms_stats_toolkit.persistence.migrations")
                .joinpath(filename)
                .read_text(encoding="utf-8")
            )
            expected.append(
                (version, name, hashlib.sha256(migration.encode()).hexdigest())
            )
        with self._read() as connection:
            rows = connection.execute(
                "SELECT version,name,sha256 FROM schema_migrations ORDER BY version"
            ).fetchall()
        actual = [(int(row[0]), str(row[1]), str(row[2])) for row in rows]
        if actual != expected:
            raise RuntimeError("metadata migration ledger is inconsistent")

    def _ensure_default_workspace(self) -> None:
        now = utc_now()
        with self._write() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO workspaces
                   (workspace_id,schema_version,name,description,status,created_at,
                    updated_at,revision)
                   VALUES (?,?,?,?,?,?,?,1)""",
                (
                    DEFAULT_WORKSPACE_ID,
                    "1.0",
                    "Default workspace",
                    "Reserved workspace for durable direct execution",
                    "active",
                    now,
                    now,
                ),
            )

    @property
    def schema_version(self) -> int:
        with self._read() as connection:
            return int(connection.execute("PRAGMA user_version").fetchone()[0])

    def connection_policy(self) -> dict[str, Any]:
        with closing(self._connect()) as connection:
            return {
                "foreign_keys": int(
                    connection.execute("PRAGMA foreign_keys").fetchone()[0]
                ),
                "journal_mode": str(
                    connection.execute("PRAGMA journal_mode").fetchone()[0]
                ).lower(),
                "synchronous": int(
                    connection.execute("PRAGMA synchronous").fetchone()[0]
                ),
                "busy_timeout": int(
                    connection.execute("PRAGMA busy_timeout").fetchone()[0]
                ),
            }

    def readiness_status(self) -> dict[str, Any]:
        try:
            with self._read() as connection:
                probe = int(connection.execute("SELECT 1").fetchone()[0])
                schema = int(connection.execute("PRAGMA user_version").fetchone()[0])
                ledger_rows = int(
                    connection.execute(
                        "SELECT count(*) FROM schema_migrations"
                    ).fetchone()[0]
                )
        except (sqlite3.Error, OSError) as exc:
            return {
                "ok": False,
                "reason": type(exc).__name__,
            }
        return {
            "ok": (
                probe == 1
                and schema == SCHEMA_VERSION
                and ledger_rows == len(self._migration_definitions())
            ),
            "schema_version": schema,
        }

    def integrity_status(self) -> dict[str, Any]:
        """Verify the live metadata store without crossing the mutation boundary."""
        with self._read() as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
            schema = int(connection.execute("PRAGMA user_version").fetchone()[0])
            ledger_rows = int(
                connection.execute("SELECT count(*) FROM schema_migrations").fetchone()[
                    0
                ]
            )
        return {
            "ok": (
                integrity == "ok"
                and not foreign_keys
                and schema == SCHEMA_VERSION
                and ledger_rows == len(self._migration_definitions())
            ),
            "integrity": integrity,
            "foreign_key_errors": len(foreign_keys),
            "schema_version": schema,
        }

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return None if row is None else dict(row)

    def get_default_workspace(self) -> dict[str, Any]:
        workspace = self.get_workspace(DEFAULT_WORKSPACE_ID)
        if workspace is None:  # pragma: no cover - guarded by initialization
            raise RuntimeError("default workspace missing")
        return workspace

    def create_workspace(self, name: str, description: str = "") -> dict[str, Any]:
        normalized_name = name.strip()
        if not normalized_name or len(normalized_name) > 200:
            raise ValueError("workspace name must contain 1-200 characters")
        workspace_id = new_id("ws")
        now = utc_now()
        with self._write() as connection:
            connection.execute(
                """INSERT INTO workspaces
                   (workspace_id,schema_version,name,description,status,created_at,
                    updated_at,revision) VALUES (?,?,?,?,?,?,?,1)""",
                (
                    workspace_id,
                    "1.0",
                    normalized_name,
                    description.strip(),
                    "active",
                    now,
                    now,
                ),
            )
            self._insert_audit(
                connection,
                "workspace.create",
                workspace_id,
                workspace_id,
                "completed",
                {},
                "rest",
            )
        workspace = self.get_workspace(workspace_id)
        assert workspace is not None
        return workspace

    def update_workspace(
        self,
        workspace_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        status: str | None = None,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        if expected_revision is None:
            raise ValueError("workspace update requires expected revision")
        if workspace_id == DEFAULT_WORKSPACE_ID and status not in {None, "active"}:
            raise ValueError("default workspace must remain active")
        if status is not None and status not in {
            "active",
            "archived",
            "recovery_required",
        }:
            raise ValueError("invalid workspace status")
        values: dict[str, Any] = {}
        if name is not None:
            normalized = name.strip()
            if not normalized or len(normalized) > 200:
                raise ValueError("workspace name must contain 1-200 characters")
            values["name"] = normalized
        if description is not None:
            values["description"] = description.strip()
        if status is not None:
            values["status"] = status
        if not values:
            raise ValueError("workspace update contains no fields")
        values["updated_at"] = utc_now()
        assignments = [f"{key}=?" for key in values]
        parameters = list(values.values())
        where = "workspace_id=?"
        parameters.append(workspace_id)
        where += " AND revision=?"
        parameters.append(expected_revision)
        with self._write() as connection:
            cursor = connection.execute(
                f"UPDATE workspaces SET {', '.join(assignments)},revision=revision+1 WHERE {where}",
                parameters,
            )
            if cursor.rowcount != 1:
                if (
                    connection.execute(
                        "SELECT 1 FROM workspaces WHERE workspace_id=?", (workspace_id,)
                    ).fetchone()
                    is None
                ):
                    raise KeyError(workspace_id)
                raise ValueError("workspace revision conflict")
            self._insert_audit(
                connection,
                "workspace.update",
                workspace_id,
                workspace_id,
                "completed",
                {"fields": sorted(values)},
                "rest",
            )
        result = self.get_workspace(workspace_id)
        assert result is not None
        return result

    def get_workspace(self, workspace_id: str) -> dict[str, Any] | None:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM workspaces WHERE workspace_id=?", (workspace_id,)
            ).fetchone()
        return self._row(row)

    def list_workspaces(
        self, *, offset: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        self._page(offset, limit)
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM workspaces ORDER BY created_at, workspace_id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _page(offset: int, limit: int) -> None:
        if offset < 0 or not 1 <= limit <= 500:
            raise ValueError("pagination requires offset >= 0 and 1 <= limit <= 500")

    @staticmethod
    def _validate_run_ownership(
        connection: sqlite3.Connection,
        *,
        workspace_id: str,
        dataset_version_id: str | None,
    ) -> None:
        workspace = connection.execute(
            "SELECT 1 FROM workspaces WHERE workspace_id=?", (workspace_id,)
        ).fetchone()
        if workspace is None:
            raise KeyError("workspace does not exist")
        if dataset_version_id is None:
            return
        dataset = connection.execute(
            "SELECT workspace_id FROM dataset_versions WHERE dataset_version_id=?",
            (dataset_version_id,),
        ).fetchone()
        if dataset is None:
            raise KeyError("dataset version does not exist")
        if dataset["workspace_id"] != workspace_id:
            raise ValueError("dataset version ownership does not match run workspace")

    def create_run(
        self,
        *,
        workspace_id: str,
        tool_id: str,
        tool_version: str,
        request_hash: str,
        actor: str,
        dataset_version_id: str | None = None,
        idempotency_key: str | None = None,
        rerun_of_run_id: str | None = None,
        run_id: str | None = None,
        title: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        run_id = run_id or new_id("run")
        clean_title = normalize_run_title(title)
        clean_notes = normalize_run_notes(notes)
        now = utc_now()
        with self._write() as connection:
            self._validate_run_ownership(
                connection,
                workspace_id=workspace_id,
                dataset_version_id=dataset_version_id,
            )
            connection.execute(
                """INSERT INTO runs
                   (run_id,workspace_id,dataset_version_id,rerun_of_run_id,tool_id,
                    tool_version,schema_version,status,idempotency_key,
                    canonical_request_hash,created_at,application_version,title,notes)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run_id,
                    workspace_id,
                    dataset_version_id,
                    rerun_of_run_id,
                    tool_id,
                    tool_version,
                    "1.0",
                    "accepted",
                    idempotency_key,
                    request_hash,
                    now,
                    self.application_version,
                    clean_title,
                    clean_notes,
                ),
            )
            self._insert_event(
                connection, run_id, None, "accepted", "run.accepted", {}, actor
            )
        run = self.get_run(run_id)
        assert run is not None
        return run

    def create_rejected_run(
        self,
        *,
        run_id: str,
        workspace_id: str,
        tool_id: str,
        tool_version: str,
        request_hash: str,
        actor: str,
        source_revision: str,
        image_digest: str,
        original_artifact: Mapping[str, Any],
        error_artifact: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Atomically persist a bounded parseable request as a terminal rejection."""
        now = utc_now()
        if original_artifact.get("kind") != "request_original":
            raise ValueError("rejected run requires an original request artifact")
        if error_artifact.get("kind") != "error":
            raise ValueError("rejected run requires an error artifact")
        with self._write() as connection:
            self._validate_run_ownership(
                connection, workspace_id=workspace_id, dataset_version_id=None
            )
            connection.execute(
                """INSERT INTO runs
                   (run_id,workspace_id,tool_id,tool_version,schema_version,status,
                    canonical_request_hash,original_request_artifact_id,
                    original_request_hash,error_artifact_id,error_hash,failed_at,
                    created_at,application_version,source_revision,image_digest,
                    error_count,revision)
                   VALUES (?,?,?,?,?,'rejected',?,?,?,?,?,?,?,?,?,?,1,2)""",
                (
                    run_id,
                    workspace_id,
                    tool_id,
                    tool_version,
                    "1.0",
                    request_hash,
                    original_artifact["artifact_id"],
                    original_artifact["sha256"],
                    error_artifact["artifact_id"],
                    error_artifact["sha256"],
                    now,
                    now,
                    self.application_version,
                    source_revision,
                    image_digest,
                ),
            )
            self._insert_artifact(connection, original_artifact)
            self._insert_artifact(connection, error_artifact)
            self._insert_event(
                connection, run_id, None, "accepted", "run.accepted", {}, actor
            )
            self._insert_event(
                connection,
                run_id,
                "accepted",
                "rejected",
                "run.rejected",
                {},
                actor,
            )
        rejected = self.get_run(run_id)
        assert rejected is not None
        return rejected

    @staticmethod
    def _validate_compact_summary_json(value: Any) -> None:
        if isinstance(value, str):
            encoded_len = len(value.encode("utf-8"))
        elif isinstance(value, (bytes, bytearray)):
            encoded_len = len(value)
        else:
            raise ValueError("compact_summary_json must be a JSON string")
        if encoded_len > MAX_COMPACT_SUMMARY_BYTES:
            raise ValueError(
                f"compact_summary_json exceeds {MAX_COMPACT_SUMMARY_BYTES} bytes"
            )

    def transition_run(
        self,
        run_id: str,
        expected_status: str,
        new_status: str,
        *,
        actor: str = "system",
        event_code: str | None = None,
        detail: Mapping[str, Any] | None = None,
        updates: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if expected_status in TERMINAL_STATUSES:
            raise ValueError("terminal run states are immutable")
        if new_status == "completed":
            raise ValueError("completed status requires the dedicated finalizer")
        if new_status not in ALLOWED_TRANSITIONS.get(expected_status, set()):
            raise ValueError(
                f"illegal run transition {expected_status} -> {new_status}"
            )
        safe_updates = {
            "original_request_artifact_id",
            "original_request_hash",
            "normalized_request_artifact_id",
            "normalized_request_hash",
            "result_artifact_id",
            "result_hash",
            "error_artifact_id",
            "error_hash",
            "compact_summary_json",
            "started_at",
            "completed_at",
            "failed_at",
            "kernel_module",
            "kernel_callable",
            "kernel_version",
            "engine_package",
            "engine_version",
            "engine_method",
            "source_revision",
            "image_digest",
            "python_version",
            "numpy_version",
            "rows_total",
            "rows_used",
            "rows_excluded",
            "warning_count",
            "error_count",
        }
        values = dict(updates or {})
        if set(values) - safe_updates:
            raise ValueError("unsupported run update field")
        if "compact_summary_json" in values:
            self._validate_compact_summary_json(values["compact_summary_json"])
        if new_status == "running":
            values.setdefault("started_at", utc_now())
        elif new_status == "completed":
            values.setdefault("completed_at", utc_now())
        elif new_status in {"failed", "rejected", "recovery_required"}:
            values.setdefault("failed_at", utc_now())
        assignments = ["status=?", "revision=revision+1"]
        parameters: list[Any] = [new_status]
        for key, value in values.items():
            assignments.append(f"{key}=?")
            parameters.append(value)
        parameters.extend([run_id, expected_status])
        with self._write() as connection:
            current = connection.execute(
                "SELECT status FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if current is None:
                raise KeyError(run_id)
            if current[0] in TERMINAL_STATUSES:
                raise ValueError("terminal run states are immutable")
            cursor = connection.execute(
                f"UPDATE runs SET {', '.join(assignments)} WHERE run_id=? AND status=?",
                parameters,
            )
            if cursor.rowcount != 1:
                raise ValueError(
                    "conditional transition lost or expected state mismatched"
                )
            self._insert_event(
                connection,
                run_id,
                expected_status,
                new_status,
                event_code or f"run.{new_status}",
                detail or {},
                actor,
            )
        run = self.get_run(run_id)
        assert run is not None
        return run

    def finalize_run(
        self,
        run_id: str,
        *,
        expected_revision: int,
        result_artifact_id: str,
        result_hash: str,
        artifact_verifier: Callable[[Mapping[str, Any]], bool],
        relation_verifier: Callable[[Mapping[str, Any]], bool],
        actor: str = "system",
        updates: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Publish completion only while all durable receipts verify under CAS."""
        values = dict(updates or {})
        values.update(
            {
                "result_artifact_id": result_artifact_id,
                "result_hash": result_hash,
                "completed_at": values.get("completed_at", utc_now()),
            }
        )
        safe_updates = {
            "result_artifact_id",
            "result_hash",
            "compact_summary_json",
            "completed_at",
            "rows_total",
            "rows_used",
            "rows_excluded",
            "warning_count",
            "error_count",
        }
        if set(values) - safe_updates:
            raise ValueError("unsupported completion update field")
        if "compact_summary_json" in values:
            self._validate_compact_summary_json(values["compact_summary_json"])
        with self._write() as connection:
            run = connection.execute(
                "SELECT * FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if run is None:
                raise KeyError(run_id)
            if (
                run["status"] != "materializing"
                or int(run["revision"]) != expected_revision
            ):
                raise ValueError("completion compare-and-swap conflict")
            artifacts = [
                dict(item)
                for item in connection.execute(
                    "SELECT * FROM artifacts WHERE run_id=? ORDER BY artifact_id",
                    (run_id,),
                ).fetchall()
            ]
            artifact_by_id = {item["artifact_id"]: item for item in artifacts}
            inputs = [
                dict(item)
                for item in connection.execute(
                    "SELECT * FROM run_inputs WHERE run_id=? ORDER BY logical_role",
                    (run_id,),
                ).fetchall()
            ]
            outputs = [
                dict(item)
                for item in connection.execute(
                    "SELECT * FROM run_outputs WHERE run_id=? ORDER BY output_name",
                    (run_id,),
                ).fetchall()
            ]
            required_artifacts: list[tuple[str | None, str | None, str]] = [
                (
                    run["original_request_artifact_id"],
                    run["original_request_hash"],
                    "request_original",
                ),
                (
                    run["normalized_request_artifact_id"],
                    run["normalized_request_hash"],
                    "request_normalized",
                ),
                (result_artifact_id, result_hash, "result"),
            ]
            required_artifacts.extend(
                (
                    item["row_locator_artifact_id"],
                    item["row_locator_sha256"],
                    "table",
                )
                for item in inputs
                if item["row_locator_artifact_id"] is not None
            )
            required_artifacts.extend(
                (item["artifact_id"], item["sha256"], "table")
                for item in outputs
                if item["artifact_id"] is not None
            )
            required_ids = {item[0] for item in required_artifacts}
            if (
                None in required_ids
                or not artifacts
                or required_ids - artifact_by_id.keys()
            ):
                raise RuntimeError(
                    "completion requires every registered artifact receipt"
                )
            relations = [
                *inputs,
                *(item for item in outputs if item["duckdb_relation_key"] is not None),
            ]
            if not relations:
                raise RuntimeError(
                    "completion requires verified DuckDB relation receipts"
                )

            def verify_evidence() -> None:
                for artifact in artifacts:
                    if (
                        artifact["run_id"] != run_id
                        or artifact["availability_state"] != "present"
                        or not artifact["immutable"]
                        or not artifact["kind"]
                        or not artifact["sha256"]
                        or not artifact_verifier(artifact)
                    ):
                        raise RuntimeError("completion artifact verification failed")
                for artifact_id, expected_hash, expected_kind in required_artifacts:
                    artifact = artifact_by_id[str(artifact_id)]
                    if (
                        artifact["sha256"] != expected_hash
                        or artifact["kind"] != expected_kind
                    ):
                        raise RuntimeError("completion artifact receipt mismatch")
                if any(not relation_verifier(item) for item in relations):
                    raise RuntimeError("completion DuckDB relation verification failed")

            # A second full pass is intentional.  Callers hold the artifact and analytical
            # store guards while this SQLite IMMEDIATE transaction holds metadata stable.
            verify_evidence()
            verify_evidence()
            assignments = ["status='completed'", "revision=revision+1"]
            parameters: list[Any] = []
            for key, value in values.items():
                assignments.append(f"{key}=?")
                parameters.append(value)
            parameters.extend([run_id, expected_revision])
            cursor = connection.execute(
                f"UPDATE runs SET {', '.join(assignments)} "
                "WHERE run_id=? AND status='materializing' AND revision=?",
                parameters,
            )
            if cursor.rowcount != 1:
                raise ValueError("completion compare-and-swap conflict")
            self._insert_event(
                connection,
                run_id,
                "materializing",
                "completed",
                "run.completed",
                {},
                actor,
            )
        completed = self.get_run(run_id)
        assert completed is not None
        return completed

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
        return self._row(row)

    def update_run_metadata(
        self,
        run_id: str,
        *,
        title: Any = _UNSET,
        notes: Any = _UNSET,
        figure_settings: Any = _UNSET,
        figure_settings_patch: Any = _UNSET,
        expected_revision: int | None = None,
        actor: str = "rest",
    ) -> dict[str, Any]:
        if figure_settings is not _UNSET and figure_settings_patch is not _UNSET:
            raise ValueError("figure_settings and figure_settings_patch are mutually exclusive")
        if (
            title is _UNSET
            and notes is _UNSET
            and figure_settings is _UNSET
            and figure_settings_patch is _UNSET
        ):
            raise ValueError("run metadata update contains no fields")
        if expected_revision is not None and (
            isinstance(expected_revision, bool)
            or not isinstance(expected_revision, int)
            or expected_revision < 1
        ):
            raise ValueError("expected_revision must be a positive integer")
        clean_title = normalize_run_title(title) if title is not _UNSET else _UNSET
        clean_notes = normalize_run_notes(notes) if notes is not _UNSET else _UNSET
        clean_full_fig = (
            normalize_figure_settings(figure_settings)
            if figure_settings is not _UNSET
            else _UNSET
        )
        if figure_settings_patch is not _UNSET:
            if not isinstance(figure_settings_patch, Mapping):
                raise ValueError("figure_settings_patch must be an object")
            validated_patch_items = [
                _normalize_panel_figure_patch(k, v)
                for k, v in figure_settings_patch.items()
            ]
        else:
            validated_patch_items = None

        with self._write() as connection:
            current = connection.execute(
                "SELECT * FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if current is None:
                raise KeyError("run does not exist")
            current_rev = int(current["revision"])
            if expected_revision is not None and current_rev != expected_revision:
                raise RunRevisionConflict("run revision conflict")
            values: dict[str, Any] = {}
            updated_fields: list[str] = []
            if clean_title is not _UNSET:
                values["title"] = clean_title
                updated_fields.append("title")
            if clean_notes is not _UNSET:
                values["notes"] = clean_notes
                updated_fields.append("notes")
            if clean_full_fig is not _UNSET:
                values["figure_settings_json"] = canonical_json(clean_full_fig)
                updated_fields.append("figure_settings")
            elif validated_patch_items is not None:
                merged = parse_figure_settings_json(current["figure_settings_json"])
                for key, patch in validated_patch_items:
                    if not patch:
                        merged.pop(key, None)
                    else:
                        existing_panel = dict(merged.get(key) or {})
                        existing_panel.update(patch)
                        merged[key] = existing_panel
                final_fig = normalize_figure_settings(merged)
                values["figure_settings_json"] = canonical_json(final_fig)
                updated_fields.append("figure_settings")
            assignments = [f"{col}=?" for col in values]
            params = list(values.values()) + [run_id, current_rev]
            cursor = connection.execute(
                f"UPDATE runs SET {', '.join(assignments)}, revision=revision+1 WHERE run_id=? AND revision=?",
                params,
            )
            if cursor.rowcount != 1:
                raise RunRevisionConflict("run revision conflict")
            self._insert_audit(
                connection,
                operation="run.metadata.update",
                workspace_id=str(current["workspace_id"]),
                entity_id=run_id,
                status="ok",
                detail={"updated_fields": sorted(updated_fields)},
                actor=actor,
            )
            updated = connection.execute(
                "SELECT * FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            assert updated is not None
            return dict(updated)

    def list_runs(
        self,
        *,
        workspace_id: str | None = None,
        tool_id: str | None = None,
        status: str | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        self._page(offset, limit)
        normalized_from = (
            normalize_utc_bound(created_from, label="created_from")
            if created_from is not None
            else None
        )
        normalized_to = (
            normalize_utc_bound(created_to, label="created_to")
            if created_to is not None
            else None
        )
        if (
            normalized_from is not None
            and normalized_to is not None
            and normalized_from > normalized_to
        ):
            raise ValueError("created_from must not be after created_to")
        predicates: list[str] = []
        parameters: list[Any] = []
        for column, value in (
            ("workspace_id", workspace_id),
            ("tool_id", tool_id),
            ("status", status),
        ):
            if value is not None:
                predicates.append(f"{column}=?")
                parameters.append(value)
        if normalized_from is not None:
            predicates.append("created_at>=?")
            parameters.append(normalized_from)
        if normalized_to is not None:
            predicates.append("created_at<=?")
            parameters.append(normalized_to)
        where = " WHERE " + " AND ".join(predicates) if predicates else ""
        parameters.extend([limit, offset])
        with self._read() as connection:
            rows = connection.execute(
                f"SELECT run_id, workspace_id, dataset_version_id, rerun_of_run_id, tool_id, tool_version, kernel_module, kernel_callable, kernel_version, engine_package, engine_version, engine_method, schema_version, status, idempotency_key, canonical_request_hash, original_request_artifact_id, original_request_hash, normalized_request_artifact_id, normalized_request_hash, result_artifact_id, result_hash, error_artifact_id, error_hash, started_at, completed_at, failed_at, created_at, application_version, source_revision, image_digest, python_version, numpy_version, rows_total, rows_used, rows_excluded, warning_count, error_count, revision, title, notes FROM runs "
                f"WHERE run_id IN (SELECT run_id FROM runs{where} "
                "ORDER BY created_at DESC, run_id DESC LIMIT ? OFFSET ?) "
                "ORDER BY created_at DESC, run_id DESC",
                parameters,
            ).fetchall()
        return [dict(row) for row in rows]

    def list_nonterminal_runs_before(self, cutoff: str) -> list[dict[str, Any]]:
        """Return only stale active runs for the explicit reconciler owner."""
        placeholders = ",".join("?" for _ in TERMINAL_STATUSES)
        with self._read() as connection:
            rows = connection.execute(
                f"SELECT * FROM runs WHERE status NOT IN ({placeholders}) "
                "AND created_at < ? ORDER BY created_at,run_id LIMIT 500",
                [*sorted(TERMINAL_STATUSES), cutoff],
            ).fetchall()
        return [dict(row) for row in rows]

    def record_run_parameters(
        self, run_id: str, parameters: Sequence[Mapping[str, Any]]
    ) -> None:
        with self._write() as connection:
            for parameter in parameters:
                connection.execute(
                    """INSERT INTO run_parameters VALUES (?,?,?,?,?,?,?)""",
                    (
                        run_id,
                        parameter["name"],
                        canonical_json(parameter.get("original_value"))
                        if "original_value" in parameter
                        else None,
                        canonical_json(parameter["value"]),
                        parameter["source"],
                        parameter.get("validator_rule", "tool-contract-v1"),
                        parameter.get("explanation", ""),
                    ),
                )

    def list_run_parameters(self, run_id: str) -> list[dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM run_parameters WHERE run_id=? ORDER BY name", (run_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def record_run_input(self, payload: Mapping[str, Any]) -> None:
        with self._write() as connection:
            connection.execute(
                """INSERT INTO run_inputs
                   (run_id,logical_role,source_type,dataset_version_id,column_id,
                    duckdb_relation_key,duckdb_column_key,row_locator_artifact_id,
                    item_count,content_fingerprint,schema_fingerprint,row_locator_sha256)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                tuple(
                    payload.get(key)
                    for key in (
                        "run_id",
                        "logical_role",
                        "source_type",
                        "dataset_version_id",
                        "column_id",
                        "duckdb_relation_key",
                        "duckdb_column_key",
                        "row_locator_artifact_id",
                        "item_count",
                        "content_fingerprint",
                        "schema_fingerprint",
                        "row_locator_sha256",
                    )
                ),
            )

    def record_run_output(self, payload: Mapping[str, Any]) -> None:
        with self._write() as connection:
            connection.execute(
                """INSERT INTO run_outputs
                   (run_id,output_name,output_type,duckdb_relation_key,artifact_id,
                    sha256,media_type,item_count,schema_json,schema_fingerprint,
                    content_fingerprint)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    payload["run_id"],
                    payload["output_name"],
                    payload["output_type"],
                    payload.get("duckdb_relation_key"),
                    payload.get("artifact_id"),
                    payload.get("sha256"),
                    payload.get("media_type"),
                    payload.get("item_count"),
                    canonical_json(payload.get("schema", {})),
                    payload.get("schema_fingerprint"),
                    payload.get("content_fingerprint"),
                ),
            )

    def list_run_inputs(self, run_id: str) -> list[dict[str, Any]]:
        return self._list_owned("run_inputs", run_id, "logical_role")

    def list_run_outputs(self, run_id: str) -> list[dict[str, Any]]:
        return self._list_owned("run_outputs", run_id, "output_name")

    def _list_owned(self, table: str, run_id: str, order: str) -> list[dict[str, Any]]:
        if table not in {"run_inputs", "run_outputs"}:
            raise ValueError("invalid owned table")
        with self._read() as connection:
            rows = connection.execute(
                f"SELECT * FROM {table} WHERE run_id=? ORDER BY {order}", (run_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _insert_artifact(
        connection: sqlite3.Connection, artifact: Mapping[str, Any]
    ) -> None:
        workspace_id = artifact.get("workspace_id")
        run_id = artifact.get("run_id")
        dataset_version_id = artifact.get("dataset_version_id")
        if run_id is not None:
            run = connection.execute(
                "SELECT workspace_id,dataset_version_id FROM runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if run is None:
                raise KeyError("artifact run does not exist")
            if workspace_id != run["workspace_id"]:
                raise ValueError("artifact ownership does not match run workspace")
            if (
                dataset_version_id is not None
                and dataset_version_id != run["dataset_version_id"]
            ):
                raise ValueError("artifact ownership does not match run dataset")
        if dataset_version_id is not None:
            dataset = connection.execute(
                "SELECT workspace_id FROM dataset_versions WHERE dataset_version_id=?",
                (dataset_version_id,),
            ).fetchone()
            if dataset is None:
                raise KeyError("artifact dataset version does not exist")
            if workspace_id != dataset["workspace_id"]:
                raise ValueError("artifact ownership does not match dataset workspace")
        connection.execute(
            """INSERT INTO artifacts
               (artifact_id,workspace_id,run_id,dataset_version_id,kind,media_type,
                relative_path,sha256,size_bytes,created_at,availability_state,immutable)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                artifact["artifact_id"],
                artifact.get("workspace_id"),
                artifact.get("run_id"),
                artifact.get("dataset_version_id"),
                artifact["kind"],
                artifact["media_type"],
                artifact["relative_path"],
                artifact["sha256"],
                artifact["size_bytes"],
                artifact.get("created_at", utc_now()),
                artifact.get("availability_state", "present"),
                int(bool(artifact.get("immutable", True))),
            ),
        )

    def register_artifact(self, artifact: Mapping[str, Any]) -> dict[str, Any]:
        with self._write() as connection:
            self._insert_artifact(connection, artifact)
        result = self.get_artifact(str(artifact["artifact_id"]))
        assert result is not None
        return result

    def get_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM artifacts WHERE artifact_id=?", (artifact_id,)
            ).fetchone()
        return self._row(row)

    def list_artifacts_for_run(self, run_id: str) -> list[dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM artifacts WHERE run_id=? ORDER BY created_at, artifact_id",
                (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_all_artifacts(self) -> list[dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM artifacts ORDER BY relative_path,artifact_id"
            ).fetchall()
        return [dict(row) for row in rows]

    def table_counts(self) -> dict[str, int]:
        """Return fixed-schema counts without exposing a free-form SQL surface."""
        tables = (
            "workspaces",
            "sources",
            "datasets",
            "dataset_versions",
            "columns",
            "runs",
            "run_inputs",
            "run_outputs",
            "artifacts",
            "run_events",
            "import_operations",
            "audit_records",
        )
        with self._read() as connection:
            return {
                table: int(
                    connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                )
                for table in tables
            }

    def relation_keys(self) -> set[str]:
        with self._read() as connection:
            rows = connection.execute(
                """SELECT duckdb_relation_key FROM dataset_versions
                   WHERE duckdb_relation_key IS NOT NULL
                   UNION SELECT duckdb_relation_key FROM run_inputs
                   WHERE duckdb_relation_key IS NOT NULL
                   UNION SELECT duckdb_relation_key FROM run_outputs
                   WHERE duckdb_relation_key IS NOT NULL"""
            ).fetchall()
        return {str(row[0]) for row in rows}

    def set_artifact_availability(self, artifact_id: str, state: str) -> None:
        if state not in {"present", "missing", "hash_mismatch", "quarantined"}:
            raise ValueError("invalid artifact availability")
        with self._write() as connection:
            connection.execute(
                "UPDATE artifacts SET availability_state=? WHERE artifact_id=?",
                (state, artifact_id),
            )

    def get_idempotency(self, *, scope: str, key: str) -> dict[str, Any] | None:
        with self._read() as connection:
            row = connection.execute(
                """SELECT scope,idempotency_key,canonical_request_hash,run_id,
                          claim_status,created_at,expires_at
                   FROM idempotency_claims
                   WHERE scope=? AND idempotency_key=?""",
                (scope, key),
            ).fetchone()
        return self._row(row)

    def create_idempotent_run(
        self,
        *,
        scope: str,
        key: str,
        workspace_id: str,
        tool_id: str,
        tool_version: str,
        request_hash: str,
        actor: str,
        dataset_version_id: str | None = None,
        rerun_of_run_id: str | None = None,
        title: str | None = None,
        notes: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Atomically create a run/claim or return the committed claim winner."""
        run_id = new_id("run")
        clean_title = normalize_run_title(title)
        clean_notes = normalize_run_notes(notes)
        now = utc_now()
        with self._write() as connection:
            existing = connection.execute(
                """SELECT canonical_request_hash,run_id FROM idempotency_claims
                   WHERE scope=? AND idempotency_key=?""",
                (scope, key),
            ).fetchone()
            if existing is not None:
                row = connection.execute(
                    "SELECT * FROM runs WHERE run_id=?", (existing[1],)
                ).fetchone()
                if row is None:  # pragma: no cover - protected by FK
                    raise RuntimeError("idempotency claim references a missing run")
                return (
                    "replay" if existing[0] == request_hash else "conflict",
                    dict(row),
                )
            self._validate_run_ownership(
                connection,
                workspace_id=workspace_id,
                dataset_version_id=dataset_version_id,
            )
            connection.execute(
                """INSERT INTO runs
                   (run_id,workspace_id,dataset_version_id,rerun_of_run_id,tool_id,
                    tool_version,schema_version,status,idempotency_key,
                    canonical_request_hash,created_at,application_version,title,notes)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run_id,
                    workspace_id,
                    dataset_version_id,
                    rerun_of_run_id,
                    tool_id,
                    tool_version,
                    "1.0",
                    "accepted",
                    key,
                    request_hash,
                    now,
                    self.application_version,
                    clean_title,
                    clean_notes,
                ),
            )
            connection.execute(
                "INSERT INTO idempotency_claims VALUES (?,?,?,?,?,?,NULL)",
                (scope, key, request_hash, run_id, "claimed", now),
            )
            self._insert_event(
                connection, run_id, None, "accepted", "run.accepted", {}, actor
            )
            row = connection.execute(
                "SELECT * FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            assert row is not None
            return "claimed", dict(row)

    def create_import_operation(
        self,
        *,
        workspace_id: str,
        operation_type: str,
        dataset_id: str | None = None,
        expected_dataset_revision: int | None = None,
        import_operation_id: str | None = None,
    ) -> dict[str, Any]:
        if operation_type not in {"import", "transform"}:
            raise ValueError("invalid dataset operation type")
        operation_id = import_operation_id or new_id("imp")
        now = utc_now()
        with self._write() as connection:
            workspace = connection.execute(
                "SELECT revision FROM workspaces WHERE workspace_id=?", (workspace_id,)
            ).fetchone()
            if workspace is None:
                raise KeyError("workspace does not exist")
            connection.execute(
                """INSERT INTO import_operations
                   (import_operation_id,workspace_id,dataset_id,operation_type,status,
                    expected_dataset_revision,expected_workspace_revision,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    operation_id,
                    workspace_id,
                    dataset_id,
                    operation_type,
                    "accepted",
                    expected_dataset_revision,
                    int(workspace["revision"]),
                    now,
                    now,
                ),
            )
            self._insert_audit(
                connection,
                f"dataset.{operation_type}",
                workspace_id,
                operation_id,
                "accepted",
                {},
                "system",
            )
        return self.get_import_operation(operation_id) or {}

    def get_import_operation(self, operation_id: str) -> dict[str, Any] | None:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM import_operations WHERE import_operation_id=?",
                (operation_id,),
            ).fetchone()
        return self._row(row)

    def list_import_operations(
        self, *, workspace_id: str | None = None, offset: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        self._page(offset, limit)
        where = "WHERE workspace_id=?" if workspace_id else ""
        parameters: list[Any] = [workspace_id] if workspace_id else []
        parameters.extend([limit, offset])
        with self._read() as connection:
            rows = connection.execute(
                f"""SELECT * FROM import_operations {where}
                    ORDER BY created_at DESC,import_operation_id DESC LIMIT ? OFFSET ?""",
                parameters,
            ).fetchall()
        return [dict(row) for row in rows]

    def transition_import_operation(
        self,
        operation_id: str,
        *,
        expected_status: str,
        new_status: str,
    ) -> dict[str, Any]:
        transitions = {
            "accepted": {"validating"},
            "validating": {"prepared"},
            "prepared": {"materializing"},
            "materializing": {"completed"},
        }
        if new_status not in transitions.get(expected_status, set()):
            raise ValueError("illegal dataset import transition")
        with self._write() as connection:
            operation = connection.execute(
                "SELECT * FROM import_operations WHERE import_operation_id=?",
                (operation_id,),
            ).fetchone()
            if operation is None:
                raise KeyError(operation_id)
            cursor = connection.execute(
                """UPDATE import_operations SET status=?,updated_at=?
                   WHERE import_operation_id=? AND status=?""",
                (new_status, utc_now(), operation_id, expected_status),
            )
            if cursor.rowcount != 1:
                raise ValueError("dataset import state conflict")
            if operation["source_id"]:
                connection.execute(
                    "UPDATE sources SET import_status=? WHERE source_id=?",
                    (new_status, operation["source_id"]),
                )
            self._insert_audit(
                connection,
                f"dataset.{operation['operation_type']}",
                operation["workspace_id"],
                operation_id,
                new_status,
                {},
                "system",
            )
        return self.get_import_operation(operation_id) or {}

    def fail_import_operation(
        self,
        operation_id: str,
        *,
        error_code: str,
        detail: Mapping[str, Any],
        recovery_required: bool = False,
    ) -> dict[str, Any]:
        status = "recovery_required" if recovery_required else "failed"
        with self._write() as connection:
            operation = connection.execute(
                "SELECT * FROM import_operations WHERE import_operation_id=?",
                (operation_id,),
            ).fetchone()
            if operation is None:
                raise KeyError(operation_id)
            if operation["status"] == "completed":
                raise ValueError("completed dataset import is immutable")
            connection.execute(
                """UPDATE import_operations SET status=?,error_code=?,error_json=?,updated_at=?
                   WHERE import_operation_id=?""",
                (status, error_code, canonical_json(detail), utc_now(), operation_id),
            )
            if operation["source_id"]:
                connection.execute(
                    "UPDATE sources SET import_status=?,import_error_json=? WHERE source_id=?",
                    (status, canonical_json(detail), operation["source_id"]),
                )
            connection.execute(
                """UPDATE artifacts SET availability_state='quarantined'
                   WHERE artifact_id IN (
                       SELECT artifact_id FROM import_artifacts
                       WHERE import_operation_id=?
                         AND stage NOT IN ('source','source_manifest'))""",
                (operation_id,),
            )
            self._insert_audit(
                connection,
                f"dataset.{operation['operation_type']}",
                operation["workspace_id"],
                operation_id,
                status,
                {"error_code": error_code},
                "system",
            )
        return self.get_import_operation(operation_id) or {}

    def register_import_artifact(
        self,
        operation_id: str,
        artifact: Mapping[str, Any],
        *,
        stage: str,
    ) -> dict[str, Any]:
        with self._write() as connection:
            operation = connection.execute(
                "SELECT workspace_id,status FROM import_operations WHERE import_operation_id=?",
                (operation_id,),
            ).fetchone()
            if operation is None:
                raise KeyError(operation_id)
            if operation["status"] in {"completed", "failed", "recovery_required"}:
                raise ValueError("dataset import operation is terminal")
            if artifact.get("workspace_id") != operation["workspace_id"]:
                raise ValueError("artifact workspace does not own import operation")
            self._insert_artifact(connection, artifact)
            connection.execute(
                "INSERT INTO import_artifacts VALUES (?,?,?)",
                (operation_id, artifact["artifact_id"], stage),
            )
        return self.get_artifact(str(artifact["artifact_id"])) or {}

    def list_import_artifacts(self, operation_id: str) -> list[dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                """SELECT a.*,ia.stage FROM import_artifacts ia JOIN artifacts a
                   ON a.artifact_id=ia.artifact_id
                   WHERE ia.import_operation_id=? ORDER BY a.created_at,a.artifact_id""",
                (operation_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def register_source(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        source_id = str(payload.get("source_id") or new_id("src"))
        with self._write() as connection:
            operation_id = payload.get("import_operation_id")
            if operation_id:
                receipt = connection.execute(
                    """SELECT o.workspace_id,o.status,a.kind FROM import_operations o
                       JOIN import_artifacts ia ON ia.import_operation_id=o.import_operation_id
                       JOIN artifacts a ON a.artifact_id=ia.artifact_id
                       WHERE o.import_operation_id=? AND ia.artifact_id=? AND ia.stage='source'""",
                    (operation_id, payload["artifact_id"]),
                ).fetchone()
                if (
                    receipt is None
                    or receipt["workspace_id"] != payload["workspace_id"]
                    or receipt["kind"] != "source"
                    or receipt["status"] in {"completed", "failed", "recovery_required"}
                ):
                    raise ValueError(
                        "source artifact does not belong to import operation"
                    )
            connection.execute(
                """INSERT INTO sources
                   (source_id,workspace_id,kind,original_filename,media_type,
                    detected_format,size_bytes,sha256,artifact_id,import_status,
                    import_error_json,created_at,manifest_artifact_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    source_id,
                    payload["workspace_id"],
                    payload["kind"],
                    payload["original_filename"],
                    payload["media_type"],
                    payload["detected_format"],
                    payload["size_bytes"],
                    payload["sha256"],
                    payload["artifact_id"],
                    payload.get("import_status", "accepted"),
                    canonical_json(payload["import_error"])
                    if payload.get("import_error") is not None
                    else None,
                    payload.get("created_at", utc_now()),
                    payload.get("manifest_artifact_id"),
                ),
            )
            if operation_id:
                cursor = connection.execute(
                    """UPDATE import_operations SET source_id=?,updated_at=?
                       WHERE import_operation_id=? AND workspace_id=?""",
                    (source_id, utc_now(), operation_id, payload["workspace_id"]),
                )
                if cursor.rowcount != 1:
                    raise ValueError("source does not belong to import operation")
        return self.get_source(source_id) or {}

    def set_source_manifest(self, source_id: str, artifact_id: str) -> None:
        with self._write() as connection:
            source = connection.execute(
                "SELECT workspace_id FROM sources WHERE source_id=?", (source_id,)
            ).fetchone()
            artifact = connection.execute(
                "SELECT workspace_id,kind FROM artifacts WHERE artifact_id=?",
                (artifact_id,),
            ).fetchone()
            if source is None or artifact is None:
                raise KeyError("source or source manifest missing")
            if (
                source["workspace_id"] != artifact["workspace_id"]
                or artifact["kind"] != "manifest"
            ):
                raise ValueError("source manifest ownership mismatch")
            operation = connection.execute(
                "SELECT import_operation_id FROM import_operations WHERE source_id=?",
                (source_id,),
            ).fetchone()
            linked = (
                connection.execute(
                    """SELECT 1 FROM import_artifacts
                       WHERE import_operation_id=? AND artifact_id=?
                         AND stage='source_manifest'""",
                    (operation["import_operation_id"], artifact_id),
                ).fetchone()
                if operation is not None
                else None
            )
            if linked is None:
                raise ValueError("source manifest does not belong to import operation")
            connection.execute(
                "UPDATE sources SET manifest_artifact_id=? WHERE source_id=?",
                (artifact_id, source_id),
            )

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM sources WHERE source_id=?", (source_id,)
            ).fetchone()
        return self._row(row)

    def get_dataset(self, dataset_id: str) -> dict[str, Any] | None:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM datasets WHERE dataset_id=?", (dataset_id,)
            ).fetchone()
        return self._row(row)

    def publish_dataset_version(
        self,
        *,
        dataset: Mapping[str, Any],
        version: Mapping[str, Any],
        columns: Sequence[Mapping[str, Any]],
        column_lineage: Sequence[Mapping[str, Any]],
        row_lineage: Sequence[Mapping[str, Any]],
        artifacts: Sequence[tuple[Mapping[str, Any], str]],
        import_operation_id: str,
        expected_dataset_revision: int,
        expected_workspace_revision: int,
    ) -> dict[str, Any]:
        now = str(version.get("created_at") or utc_now())
        dataset_id = str(dataset["dataset_id"])
        version_id = str(version["dataset_version_id"])
        workspace_id = str(dataset["workspace_id"])
        with self._write() as connection:
            existing = connection.execute(
                "SELECT * FROM datasets WHERE dataset_id=?", (dataset_id,)
            ).fetchone()
            if existing is None:
                if expected_dataset_revision != 1:
                    raise ValueError("dataset revision conflict")
                connection.execute(
                    """INSERT INTO datasets
                       (dataset_id,workspace_id,name,current_version_id,created_at,updated_at,revision)
                       VALUES (?,?,?,NULL,?,?,1)""",
                    (dataset_id, workspace_id, dataset["name"], now, now),
                )
            elif (
                existing["workspace_id"] != workspace_id
                or int(existing["revision"]) != expected_dataset_revision
            ):
                raise ValueError("dataset revision conflict")
            operation = connection.execute(
                "SELECT * FROM import_operations WHERE import_operation_id=?",
                (import_operation_id,),
            ).fetchone()
            if operation is None or operation["status"] != "materializing":
                raise ValueError("dataset import is not ready for publication")
            if operation["workspace_id"] != workspace_id:
                raise ValueError("dataset import workspace mismatch")
            if (
                int(operation["expected_workspace_revision"])
                != expected_workspace_revision
            ):
                raise ValueError("workspace revision conflict")
            workspace = connection.execute(
                "SELECT revision FROM workspaces WHERE workspace_id=?", (workspace_id,)
            ).fetchone()
            if (
                workspace is None
                or int(workspace["revision"]) != expected_workspace_revision
            ):
                raise ValueError("workspace revision conflict")
            parent_id = version.get("parent_version_id")
            if parent_id:
                parent = connection.execute(
                    """SELECT dataset_id,workspace_id FROM dataset_versions
                       WHERE dataset_version_id=?""",
                    (parent_id,),
                ).fetchone()
                if (
                    parent is None
                    or parent["dataset_id"] != dataset_id
                    or parent["workspace_id"] != workspace_id
                ):
                    raise ValueError("parent dataset version ownership mismatch")
            source_id = version.get("source_id")
            if source_id:
                source = connection.execute(
                    """SELECT s.workspace_id,o.import_operation_id FROM sources s
                       JOIN import_operations o ON o.source_id=s.source_id
                       WHERE s.source_id=?""",
                    (source_id,),
                ).fetchone()
                if (
                    source is None
                    or source["workspace_id"] != workspace_id
                    or source["import_operation_id"] != import_operation_id
                ):
                    raise ValueError("source does not belong to import operation")
            required_receipts = {
                "schema": str(version["schema_artifact_id"]),
                "normalized": str(version["parquet_artifact_id"]),
                "dataset_manifest": str(version["manifest_artifact_id"]),
                "workspace_manifest": str(version["workspace_manifest_artifact_id"]),
            }
            for required_stage, required_artifact_id in required_receipts.items():
                receipt = connection.execute(
                    """SELECT a.workspace_id FROM import_artifacts ia
                       JOIN artifacts a ON a.artifact_id=ia.artifact_id
                       WHERE ia.import_operation_id=? AND ia.artifact_id=? AND ia.stage=?""",
                    (import_operation_id, required_artifact_id, required_stage),
                ).fetchone()
                if receipt is None or receipt["workspace_id"] != workspace_id:
                    raise ValueError(
                        f"{required_stage} receipt does not belong to import operation"
                    )
            for artifact, stage in artifacts:
                if artifact.get("workspace_id") != workspace_id:
                    raise ValueError("artifact workspace ownership mismatch")
                self._insert_artifact(connection, artifact)
                connection.execute(
                    "INSERT INTO import_artifacts VALUES (?,?,?)",
                    (import_operation_id, artifact["artifact_id"], stage),
                )
            connection.execute(
                """INSERT INTO dataset_versions
                   (dataset_version_id,dataset_id,workspace_id,parent_version_id,source_id,
                    schema_version,operation_type,operation_json,row_count,column_count,
                    schema_artifact_id,parquet_artifact_id,parquet_sha256,
                    duckdb_relation_key,dataset_fingerprint,created_at,immutable_status,
                    manifest_artifact_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    version_id,
                    dataset_id,
                    workspace_id,
                    parent_id,
                    source_id,
                    "1.0",
                    version["operation_type"],
                    canonical_json(version.get("operation", {})),
                    version["row_count"],
                    len(columns),
                    version["schema_artifact_id"],
                    version["parquet_artifact_id"],
                    version["parquet_sha256"],
                    version["duckdb_relation_key"],
                    version["dataset_fingerprint"],
                    now,
                    "immutable",
                    version["manifest_artifact_id"],
                ),
            )
            for column in columns:
                record_id = hashlib.sha256(
                    f"{version_id}\x00{column['column_id']}".encode()
                ).hexdigest()
                connection.execute(
                    "INSERT INTO columns VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        f"clr_{record_id[:32]}",
                        column["column_id"],
                        version_id,
                        column["source_ordinal"],
                        column["source_name"],
                        column.get("display_name", column["source_name"]),
                        column["physical_type"],
                        column.get("semantic_type", "unknown"),
                        int(column.get("nullable", True)),
                        column.get("unit"),
                        canonical_json(column.get("role_hints", [])),
                        column.get("missing_count", 0),
                        column["column_fingerprint"],
                    ),
                )
            for edge in column_lineage:
                lineage_parent = connection.execute(
                    """SELECT dataset_id,workspace_id FROM dataset_versions
                       WHERE dataset_version_id=?""",
                    (edge["parent_dataset_version_id"],),
                ).fetchone()
                if (
                    lineage_parent is None
                    or lineage_parent["workspace_id"] != workspace_id
                    or (
                        lineage_parent["dataset_id"] != dataset_id
                        and version["operation_type"] not in {"join", "append"}
                    )
                ):
                    raise ValueError("column lineage parent ownership mismatch")
                connection.execute(
                    "INSERT INTO column_lineage VALUES (?,?,?,?,?)",
                    (
                        version_id,
                        edge["child_column_id"],
                        edge["parent_dataset_version_id"],
                        edge["parent_column_id"],
                        edge.get("edge_type", "derived_from"),
                    ),
                )
            for edge in row_lineage:
                lineage_parent = connection.execute(
                    """SELECT dataset_id,workspace_id FROM dataset_versions
                       WHERE dataset_version_id=?""",
                    (edge["parent_dataset_version_id"],),
                ).fetchone()
                if (
                    lineage_parent is None
                    or lineage_parent["workspace_id"] != workspace_id
                    or (
                        lineage_parent["dataset_id"] != dataset_id
                        and version["operation_type"] not in {"join", "append"}
                    )
                ):
                    raise ValueError("row lineage parent ownership mismatch")
                connection.execute(
                    "INSERT INTO row_lineage VALUES (?,?,?,?,?)",
                    (
                        version_id,
                        edge["child_row_locator"],
                        edge["parent_dataset_version_id"],
                        edge["parent_row_locator"],
                        edge.get("edge_type", "derived_from"),
                    ),
                )
            cursor = connection.execute(
                """UPDATE datasets SET current_version_id=?,updated_at=?,revision=revision+1
                   WHERE dataset_id=? AND revision=?""",
                (version_id, now, dataset_id, expected_dataset_revision),
            )
            if cursor.rowcount != 1:
                raise ValueError("dataset revision conflict")
            cursor = connection.execute(
                """UPDATE workspaces SET manifest_artifact_id=?,updated_at=?,revision=revision+1
                   WHERE workspace_id=? AND revision=?""",
                (
                    version["workspace_manifest_artifact_id"],
                    now,
                    workspace_id,
                    expected_workspace_revision,
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("workspace revision conflict")
            connection.execute(
                """UPDATE artifacts SET dataset_version_id=?
                   WHERE artifact_id IN (?, ?, ?)""",
                (
                    version_id,
                    version["schema_artifact_id"],
                    version["parquet_artifact_id"],
                    version["manifest_artifact_id"],
                ),
            )
            connection.execute(
                """UPDATE import_operations SET dataset_id=?,dataset_version_id=?,status='completed',updated_at=?
                   WHERE import_operation_id=? AND status='materializing'""",
                (dataset_id, version_id, now, import_operation_id),
            )
            if source_id:
                connection.execute(
                    "UPDATE sources SET import_status='completed' WHERE source_id=?",
                    (source_id,),
                )
            self._insert_audit(
                connection,
                f"dataset.{operation['operation_type']}",
                workspace_id,
                version_id,
                "completed",
                {"rows": version["row_count"], "columns": len(columns)},
                "system",
            )
        result = self.get_dataset_version(version_id)
        assert result is not None
        return result

    def register_dataset_version(
        self,
        *,
        dataset: Mapping[str, Any],
        version: Mapping[str, Any],
        columns: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        raise RuntimeError(
            "dataset versions require saga publication with revision CAS"
        )

    def get_dataset_version(self, version_id: str) -> dict[str, Any] | None:
        with self._read() as connection:
            row = connection.execute(
                """SELECT v.*,d.name FROM dataset_versions v
                   JOIN datasets d ON d.dataset_id=v.dataset_id
                   WHERE v.dataset_version_id=?""",
                (version_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["columns"] = self.list_columns(version_id)
        return result

    def list_columns(self, version_id: str) -> list[dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM columns WHERE dataset_version_id=? ORDER BY source_ordinal",
                (version_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_column_lineage(self, version_id: str) -> list[dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                """SELECT * FROM column_lineage
                   WHERE child_dataset_version_id=?
                   ORDER BY child_column_id,parent_dataset_version_id,parent_column_id""",
                (version_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_row_lineage(self, version_id: str) -> list[dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                """SELECT * FROM row_lineage
                   WHERE child_dataset_version_id=?
                   ORDER BY child_row_locator,parent_dataset_version_id,parent_row_locator""",
                (version_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_dataset_versions(
        self, *, workspace_id: str | None = None, offset: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        self._page(offset, limit)
        where = "WHERE v.workspace_id=?" if workspace_id else ""
        parameters: list[Any] = [workspace_id] if workspace_id else []
        parameters.extend([limit, offset])
        with self._read() as connection:
            rows = connection.execute(
                f"""SELECT v.*,d.name FROM dataset_versions v JOIN datasets d
                    ON d.dataset_id=v.dataset_id {where}
                    ORDER BY v.created_at DESC,v.dataset_version_id DESC LIMIT ? OFFSET ?""",
                parameters,
            ).fetchall()
        return [dict(row) for row in rows]

    def list_run_events(self, run_id: str) -> list[dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM run_events WHERE run_id=? ORDER BY created_at,event_id",
                (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def _insert_event(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        prior: str | None,
        current: str,
        code: str,
        detail: Mapping[str, Any],
        actor: str,
    ) -> None:
        connection.execute(
            "INSERT INTO run_events VALUES (?,?,?,?,?,?,?,?)",
            (
                new_id("evt"),
                run_id,
                prior,
                current,
                code,
                canonical_json(detail),
                utc_now(),
                actor,
            ),
        )

    def record_audit(
        self,
        operation: str,
        *,
        workspace_id: str | None = None,
        entity_id: str | None = None,
        status: str,
        detail: Mapping[str, Any] | None = None,
        actor: str = "system",
    ) -> None:
        with self._write() as connection:
            self._insert_audit(
                connection,
                operation,
                workspace_id,
                entity_id,
                status,
                detail or {},
                actor,
            )

    def _insert_audit(
        self,
        connection: sqlite3.Connection,
        operation: str,
        workspace_id: str | None,
        entity_id: str | None,
        status: str,
        detail: Mapping[str, Any],
        actor: str,
    ) -> None:
        connection.execute(
            "INSERT INTO audit_records VALUES (?,?,?,?,?,?,?,?)",
            (
                new_id("aud"),
                operation,
                workspace_id,
                entity_id,
                status,
                canonical_json(detail),
                actor,
                utc_now(),
            ),
        )

    def export_workspace_snapshot(self, workspace_id: str) -> dict[str, Any]:
        """Read one complete workspace projection under the metadata writer lock."""
        queries = {
            "workspaces": (
                "SELECT * FROM workspaces WHERE workspace_id=?",
                (workspace_id,),
            ),
            "sources": ("SELECT * FROM sources WHERE workspace_id=?", (workspace_id,)),
            "datasets": (
                "SELECT * FROM datasets WHERE workspace_id=?",
                (workspace_id,),
            ),
            "dataset_versions": (
                "SELECT * FROM dataset_versions WHERE workspace_id=?",
                (workspace_id,),
            ),
            "columns": (
                "SELECT c.* FROM columns c JOIN dataset_versions v "
                "ON v.dataset_version_id=c.dataset_version_id WHERE v.workspace_id=?",
                (workspace_id,),
            ),
            "column_lineage": (
                "SELECT l.* FROM column_lineage l JOIN dataset_versions v "
                "ON v.dataset_version_id=l.child_dataset_version_id WHERE v.workspace_id=?",
                (workspace_id,),
            ),
            "row_lineage": (
                "SELECT l.* FROM row_lineage l JOIN dataset_versions v "
                "ON v.dataset_version_id=l.child_dataset_version_id WHERE v.workspace_id=?",
                (workspace_id,),
            ),
            "runs": ("SELECT * FROM runs WHERE workspace_id=?", (workspace_id,)),
            "run_parameters": (
                "SELECT p.* FROM run_parameters p JOIN runs r ON r.run_id=p.run_id "
                "WHERE r.workspace_id=?",
                (workspace_id,),
            ),
            "run_inputs": (
                "SELECT i.* FROM run_inputs i JOIN runs r ON r.run_id=i.run_id "
                "WHERE r.workspace_id=?",
                (workspace_id,),
            ),
            "run_outputs": (
                "SELECT o.* FROM run_outputs o JOIN runs r ON r.run_id=o.run_id "
                "WHERE r.workspace_id=?",
                (workspace_id,),
            ),
            "artifacts": (
                "SELECT * FROM artifacts WHERE workspace_id=? "
                "AND kind NOT IN ('workspace_bundle','workspace_bundle_source')",
                (workspace_id,),
            ),
            "import_operations": (
                "SELECT * FROM import_operations WHERE workspace_id=?",
                (workspace_id,),
            ),
            "import_artifacts": (
                "SELECT ia.* FROM import_artifacts ia JOIN import_operations o "
                "ON o.import_operation_id=ia.import_operation_id "
                "WHERE o.workspace_id=?",
                (workspace_id,),
            ),
            "run_events": (
                "SELECT e.* FROM run_events e JOIN runs r ON r.run_id=e.run_id "
                "WHERE r.workspace_id=?",
                (workspace_id,),
            ),
            "idempotency_claims": (
                "SELECT c.* FROM idempotency_claims c JOIN runs r ON r.run_id=c.run_id "
                "WHERE r.workspace_id=?",
                (workspace_id,),
            ),
            "audit_records": (
                "SELECT * FROM audit_records WHERE workspace_id=? "
                "AND operation NOT IN ('workspace.export','workspace.import')",
                (workspace_id,),
            ),
        }
        with self._writer_lock:
            with self._read() as connection:
                connection.execute("BEGIN")
                tables = {
                    table: sorted(
                        (
                            dict(row)
                            for row in connection.execute(sql, parameters).fetchall()
                        ),
                        key=canonical_json,
                    )
                    for table, (sql, parameters) in queries.items()
                }
                connection.commit()
        if len(tables["workspaces"]) != 1:
            raise KeyError("workspace does not exist")
        return {"schema_version": "1.0", "tables": tables}

    @staticmethod
    def _table_columns(connection: sqlite3.Connection, table: str) -> tuple[str, ...]:
        return tuple(
            str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")
        )

    @classmethod
    def _insert_portable_rows(
        cls,
        connection: sqlite3.Connection,
        table: str,
        rows: Sequence[Mapping[str, Any]],
    ) -> None:
        columns = cls._table_columns(connection, table)
        if not columns:
            raise ValueError("portable bundle references an unknown metadata table")
        placeholders = ",".join("?" for _ in columns)
        column_sql = ",".join(columns)
        for row in rows:
            if set(row) != set(columns):
                raise ValueError(f"portable bundle {table} row schema is invalid")
            connection.execute(
                f"INSERT INTO {table} ({column_sql}) VALUES ({placeholders})",
                tuple(row[column] for column in columns),
            )

    @staticmethod
    def _validate_portable_provenance_closure(
        tables: Mapping[str, Sequence[Mapping[str, Any]]],
    ) -> None:
        """Prove dataset-import provenance semantics absent from SQLite FKs."""

        def invalid() -> NoReturn:
            raise ValueError(
                "portable bundle metadata provenance closure is inconsistent"
            )

        def indexed(table: str, field: str) -> dict[str, Mapping[str, Any]]:
            result: dict[str, Mapping[str, Any]] = {}
            for row in tables[table]:
                value = row[field]
                if value is None or str(value) in result:
                    invalid()
                result[str(value)] = row
            return result

        workspace_id = str(tables["workspaces"][0]["workspace_id"])
        sources = indexed("sources", "source_id")
        datasets = indexed("datasets", "dataset_id")
        versions = indexed("dataset_versions", "dataset_version_id")
        artifacts = indexed("artifacts", "artifact_id")
        operations = indexed("import_operations", "import_operation_id")

        for rows in (sources.values(), datasets.values(), versions.values()):
            if any(str(row["workspace_id"]) != workspace_id for row in rows):
                invalid()
        if any(str(row["workspace_id"]) != workspace_id for row in operations.values()):
            invalid()
        if any(str(row["workspace_id"]) != workspace_id for row in artifacts.values()):
            invalid()

        for version in versions.values():
            dataset = datasets.get(str(version["dataset_id"]))
            source_id = version["source_id"]
            source = sources.get(str(source_id)) if source_id is not None else None
            if dataset is None or dataset["workspace_id"] != version["workspace_id"]:
                invalid()
            if source_id is not None and (
                source is None or source["workspace_id"] != version["workspace_id"]
            ):
                invalid()

        operation_versions: dict[str, Mapping[str, Any] | None] = {}
        operation_sources: dict[str, Mapping[str, Any] | None] = {}
        for operation_id, operation in operations.items():
            source_id = operation["source_id"]
            dataset_id = operation["dataset_id"]
            version_id = operation["dataset_version_id"]
            source = sources.get(str(source_id)) if source_id is not None else None
            dataset = datasets.get(str(dataset_id)) if dataset_id is not None else None
            version = versions.get(str(version_id)) if version_id is not None else None
            if source_id is not None and (
                source is None or source["workspace_id"] != operation["workspace_id"]
            ):
                invalid()
            if dataset_id is not None and (
                dataset is None or dataset["workspace_id"] != operation["workspace_id"]
            ):
                invalid()
            if version_id is not None and (
                version is None
                or version["workspace_id"] != operation["workspace_id"]
                or dataset is None
                or version["dataset_id"] != dataset["dataset_id"]
                or version["source_id"] != source_id
            ):
                invalid()
            if operation["status"] == "completed" and (
                dataset is None or version is None
            ):
                invalid()
            operation_versions[operation_id] = version
            operation_sources[operation_id] = source

        stage_kinds = {
            "source": "source",
            "source_manifest": "manifest",
            "normalized": "dataset_parquet",
            "schema": "manifest",
            "dataset_manifest": "manifest",
            "workspace_manifest": "manifest",
        }
        version_artifact_fields = {
            "normalized": "parquet_artifact_id",
            "schema": "schema_artifact_id",
            "dataset_manifest": "manifest_artifact_id",
        }
        stages_by_operation: dict[str, dict[str, str]] = {
            operation_id: {} for operation_id in operations
        }
        linked_artifacts: set[str] = set()
        for edge in tables["import_artifacts"]:
            operation_id = str(edge["import_operation_id"])
            artifact_id = str(edge["artifact_id"])
            stage = str(edge["stage"])
            operation = operations.get(operation_id)
            artifact = artifacts.get(artifact_id)
            if (
                operation is None
                or artifact is None
                or stage not in stage_kinds
                or artifact["workspace_id"] != operation["workspace_id"]
                or artifact["kind"] != stage_kinds[stage]
                or artifact["run_id"] is not None
                or stage in stages_by_operation[operation_id]
                or artifact_id in linked_artifacts
            ):
                invalid()
            stages_by_operation[operation_id][stage] = artifact_id
            linked_artifacts.add(artifact_id)

            version = operation_versions[operation_id]
            source = operation_sources[operation_id]
            if stage == "source":
                if (
                    source is None
                    or source["artifact_id"] != artifact_id
                    or artifact["dataset_version_id"] is not None
                ):
                    invalid()
            elif stage == "source_manifest":
                if (
                    source is None
                    or source["manifest_artifact_id"] != artifact_id
                    or artifact["dataset_version_id"] is not None
                ):
                    invalid()
            elif stage in version_artifact_fields:
                if version is None:
                    if artifact["dataset_version_id"] is not None:
                        invalid()
                elif (
                    version[version_artifact_fields[stage]] != artifact_id
                    or artifact["dataset_version_id"] != version["dataset_version_id"]
                ):
                    invalid()
            elif artifact["dataset_version_id"] is not None:
                invalid()

        dataset_stages = {
            "normalized",
            "schema",
            "dataset_manifest",
            "workspace_manifest",
        }
        for operation_id, operation in operations.items():
            stages = stages_by_operation[operation_id]
            source = operation_sources[operation_id]
            if source is not None and stages.get("source") != source["artifact_id"]:
                invalid()
            if (
                source is not None
                and source["manifest_artifact_id"] is not None
                and (stages.get("source_manifest") != source["manifest_artifact_id"])
            ):
                invalid()
            if operation["status"] == "completed":
                expected = set(dataset_stages)
                if operation["operation_type"] == "import":
                    expected.update(("source", "source_manifest"))
                if set(stages) != expected:
                    invalid()

    def validate_portable_snapshot(self, snapshot: Mapping[str, Any]) -> None:
        """Validate a metadata graph in an isolated in-memory SQLite schema."""
        if (
            set(snapshot) != {"schema_version", "tables"}
            or snapshot.get("schema_version") != "1.0"
        ):
            raise ValueError("portable bundle metadata schema is invalid")
        tables = snapshot.get("tables")
        if not isinstance(tables, Mapping) or set(tables) != set(PORTABLE_TABLES):
            raise ValueError("portable bundle metadata table inventory is invalid")
        if any(not isinstance(tables[table], list) for table in PORTABLE_TABLES):
            raise ValueError("portable bundle metadata rows must be arrays")
        connection = sqlite3.connect(":memory:")
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            for _, _, filename in self._migration_definitions():
                migration = (
                    files("bms_stats_toolkit.persistence.migrations")
                    .joinpath(filename)
                    .read_text(encoding="utf-8")
                )
                connection.executescript(migration)
            for table in PORTABLE_TABLES:
                columns = set(self._table_columns(connection, table))
                if any(set(row) != columns for row in tables[table]):
                    raise ValueError(f"portable bundle {table} row schema is invalid")
            if len(tables["workspaces"]) != 1:
                raise ValueError("portable bundle must contain exactly one workspace")
            self._validate_portable_provenance_closure(tables)
            connection.execute("BEGIN")
            connection.execute("PRAGMA defer_foreign_keys=ON")
            for table in PORTABLE_TABLES:
                self._insert_portable_rows(connection, table, tables[table])
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise ValueError("portable bundle metadata provenance is inconsistent")
            connection.commit()
        except sqlite3.Error as exc:
            connection.rollback()
            raise ValueError(
                "portable bundle metadata provenance is inconsistent"
            ) from exc
        finally:
            connection.close()

    def record_workspace_export(
        self,
        *,
        workspace_id: str,
        artifact: Mapping[str, Any],
        bundle_sha256: str,
        manifest_sha256: str,
    ) -> dict[str, Any]:
        export_id = new_id("wex")
        created_at = utc_now()
        with self._write() as connection:
            if (
                connection.execute(
                    "SELECT 1 FROM workspaces WHERE workspace_id=?", (workspace_id,)
                ).fetchone()
                is None
            ):
                raise KeyError("workspace does not exist")
            self._insert_artifact(connection, artifact)
            connection.execute(
                "INSERT INTO workspace_exports VALUES (?,?,?,?,?,?,?)",
                (
                    export_id,
                    workspace_id,
                    artifact["artifact_id"],
                    bundle_sha256,
                    manifest_sha256,
                    artifact["size_bytes"],
                    created_at,
                ),
            )
            self._insert_audit(
                connection,
                "workspace.export",
                workspace_id,
                export_id,
                "completed",
                {"bundle_sha256": bundle_sha256},
                "rest",
            )
        return {
            "export_id": export_id,
            "workspace_id": workspace_id,
            "artifact_id": artifact["artifact_id"],
            "bundle_sha256": bundle_sha256,
            "manifest_sha256": manifest_sha256,
            "byte_count": artifact["size_bytes"],
            "created_at": created_at,
        }

    def list_workspace_exports(self, workspace_id: str) -> list[dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM workspace_exports WHERE workspace_id=? "
                "ORDER BY created_at,export_id",
                (workspace_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_portable_import_by_key(self, key: str) -> dict[str, Any] | None:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM portable_imports WHERE idempotency_key=?", (key,)
            ).fetchone()
        return self._row(row)

    def get_portable_import_by_bundle(
        self, bundle_sha256: str
    ) -> dict[str, Any] | None:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM portable_imports WHERE bundle_sha256=? "
                "ORDER BY created_at LIMIT 1",
                (bundle_sha256,),
            ).fetchone()
        return self._row(row)

    def portable_identity_exists(self, entity_type: str, durable_id: str) -> bool:
        """Check one allowlisted globally durable identity during import planning."""
        column = PORTABLE_ID_COLUMNS.get(entity_type)
        if column is None:
            raise ValueError("unknown portable durable identity class")
        with self._read() as connection:
            row = connection.execute(
                f"SELECT 1 FROM {entity_type} WHERE {column}=?", (durable_id,)
            ).fetchone()
        return row is not None

    def list_portable_id_mappings(self, import_id: str) -> list[dict[str, Any]]:
        """Expose source-to-target provenance for one completed portable import."""
        with self._read() as connection:
            rows = connection.execute(
                "SELECT entity_type,source_id,target_id FROM portable_id_mappings "
                "WHERE import_id=? ORDER BY entity_type,source_id",
                (import_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def publish_portable_import(
        self,
        *,
        snapshot: Mapping[str, Any],
        import_id: str,
        idempotency_key: str,
        bundle_sha256: str,
        manifest_sha256: str,
        source_workspace_id: str,
        target_workspace_id: str,
        bundle_artifact: Mapping[str, Any],
        mappings: Sequence[Mapping[str, str]],
    ) -> dict[str, Any]:
        """Atomically publish a prevalidated portable metadata graph and claim."""
        tables = snapshot["tables"]
        workspace = dict(tables["workspaces"][0])
        if workspace["workspace_id"] != target_workspace_id:
            raise ValueError("portable bundle target workspace mapping is inconsistent")
        created_at = utc_now()
        with self._write() as connection:
            existing_claim = connection.execute(
                "SELECT bundle_sha256 FROM portable_imports WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if existing_claim is not None:
                raise ValueError("portable import idempotency key already exists")
            existing_workspace = connection.execute(
                "SELECT * FROM workspaces WHERE workspace_id=?", (target_workspace_id,)
            ).fetchone()
            if existing_workspace is None:
                self._insert_portable_rows(connection, "workspaces", [workspace])
            else:
                scoped_count = sum(
                    int(
                        connection.execute(
                            f"SELECT count(*) FROM {table} WHERE workspace_id=?",
                            (target_workspace_id,),
                        ).fetchone()[0]
                    )
                    for table in ("sources", "datasets", "runs", "artifacts")
                )
                if target_workspace_id != DEFAULT_WORKSPACE_ID or scoped_count:
                    raise ValueError("portable bundle workspace identity conflicts")
                assignments = ",".join(
                    f"{column}=?" for column in workspace if column != "workspace_id"
                )
                connection.execute(
                    f"UPDATE workspaces SET {assignments} WHERE workspace_id=?",
                    tuple(
                        workspace[column]
                        for column in workspace
                        if column != "workspace_id"
                    )
                    + (target_workspace_id,),
                )
            connection.execute("PRAGMA defer_foreign_keys=ON")
            for table in PORTABLE_TABLES:
                if table == "workspaces":
                    continue
                self._insert_portable_rows(connection, table, tables[table])
            self._insert_artifact(connection, bundle_artifact)
            connection.execute(
                "INSERT INTO portable_imports VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    import_id,
                    idempotency_key,
                    bundle_sha256,
                    manifest_sha256,
                    source_workspace_id,
                    target_workspace_id,
                    bundle_artifact["artifact_id"],
                    "completed",
                    created_at,
                ),
            )
            for mapping in mappings:
                connection.execute(
                    "INSERT INTO portable_id_mappings VALUES (?,?,?,?)",
                    (
                        import_id,
                        mapping["entity_type"],
                        mapping["source_id"],
                        mapping["target_id"],
                    ),
                )
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise ValueError(
                    "portable bundle publication violates metadata integrity"
                )
            self._insert_audit(
                connection,
                "workspace.import",
                target_workspace_id,
                import_id,
                "completed",
                {
                    "bundle_sha256": bundle_sha256,
                    "source_workspace_id": source_workspace_id,
                },
                "rest",
            )
        return {
            "import_id": import_id,
            "status": "completed",
            "source_workspace_id": source_workspace_id,
            "workspace_id": target_workspace_id,
            "bundle_sha256": bundle_sha256,
            "manifest_sha256": manifest_sha256,
            "bundle_artifact_id": bundle_artifact["artifact_id"],
            "created_at": created_at,
            "replayed": False,
        }

    def backup_to(self, destination: str | Path) -> Path:
        target = reject_symlink_components(destination, label="backup path")
        if target.parent == self.path.parent:
            raise ValueError("backup destination must be separate from active state")
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        reject_symlink_components(target, label="backup path")
        staging = target.with_name(target.name + f".staging-{uuid.uuid4().hex}")
        if os.path.lexists(staging) or os.path.lexists(target):
            raise FileExistsError(target)
        descriptor = os.open(
            staging,
            os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        os.close(descriptor)
        try:
            with self._writer_lock:
                source = self._acquire_writer()
                source.execute("PRAGMA wal_checkpoint(FULL)")
                with closing(sqlite3.connect(staging)) as backup:
                    source.backup(backup)
                    backup.execute("PRAGMA journal_mode=DELETE")
                    if backup.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        raise RuntimeError(
                            "SQLite backup integrity verification failed"
                        )
            descriptor = os.open(staging, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            try:
                os.fchmod(descriptor, 0o600)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            with closing(
                sqlite3.connect(f"file:{staging}?mode=ro&immutable=1", uri=True)
            ) as verify:
                if verify.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("SQLite backup integrity verification failed")
            try:
                os.link(staging, target, follow_symlinks=False)
            except FileExistsError as exc:
                raise FileExistsError(target) from exc
            staging.unlink()
            directory = os.open(
                target.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            )
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            staging.unlink(missing_ok=True)
        return target

    @classmethod
    def restore_copy(
        cls,
        backup: str | Path,
        destination: str | Path,
        *,
        application_version: str,
    ) -> "MetadataStore":
        source = Path(backup).expanduser().resolve(strict=True)
        target = Path(destination).expanduser().resolve()
        if target.exists():
            raise FileExistsError(target)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copyfile(source, target)
        try:
            return cls(target, application_version=application_version)
        except Exception:
            target.unlink(missing_ok=True)
            raise
