"""Versioned SQLite metadata/control repository.

Only typed operations are public. Routers and adapters never receive a connection or
a free-form query facility.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
import hashlib
import json
from importlib.resources import files
from pathlib import Path
import shutil
import sqlite3
import time
from typing import Any, Iterator, Mapping, Sequence
import uuid

SCHEMA_VERSION = 1
DEFAULT_WORKSPACE_ID = "ws_default"
TERMINAL_STATUSES = {"completed", "rejected", "failed", "recovery_required"}
ALLOWED_TRANSITIONS = {
    "accepted": {"validating", "rejected", "failed", "recovery_required"},
    "validating": {"prepared", "rejected", "failed", "recovery_required"},
    "prepared": {"running", "failed", "recovery_required"},
    "running": {"materializing", "failed", "recovery_required"},
    "materializing": {"completed", "failed", "recovery_required"},
}


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def new_id(prefix: str) -> str:
    # Millisecond time prefix keeps IDs sortable while random bits avoid coordination.
    return f"{prefix}_{int(time.time() * 1000):013x}{uuid.uuid4().hex[:19]}"


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class MetadataStore:
    """SQLite lifecycle authority with forward-only migrations."""

    def __init__(self, path: str | Path, *, application_version: str) -> None:
        self.path = Path(path).expanduser().resolve()
        self.application_version = application_version
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._migrate()
        self._ensure_default_workspace()

    def _connect(self, *, readonly: bool = False) -> sqlite3.Connection:
        if readonly:
            connection = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        else:
            connection = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        if not readonly:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
        return connection

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _migrate(self) -> None:
        with self._connect() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"metadata database uses newer schema {version}; supported {SCHEMA_VERSION}"
            )
        if version == SCHEMA_VERSION:
            self._verify_migration_checksum()
            return
        if version != 0:
            raise RuntimeError(f"unsupported metadata schema upgrade from {version}")
        migration = (
            files("bms_stats_toolkit.persistence.migrations")
            .joinpath("001_initial.sql")
            .read_text(encoding="utf-8")
        )
        digest = hashlib.sha256(migration.encode()).hexdigest()
        applied_at = utc_now()
        connection = self._connect()
        try:
            connection.executescript("BEGIN IMMEDIATE;\n" + migration)
            connection.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?, ?, ?)",
                (1, "initial", digest, applied_at, self.application_version),
            )
            connection.execute("PRAGMA user_version=1")
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _verify_migration_checksum(self) -> None:
        migration = (
            files("bms_stats_toolkit.persistence.migrations")
            .joinpath("001_initial.sql")
            .read_text(encoding="utf-8")
        )
        expected = hashlib.sha256(migration.encode()).hexdigest()
        with self._connect(readonly=True) as connection:
            row = connection.execute(
                "SELECT sha256 FROM schema_migrations WHERE version=1"
            ).fetchone()
        if row is None or row[0] != expected:
            raise RuntimeError("metadata migration checksum mismatch")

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
        with self._connect(readonly=True) as connection:
            return int(connection.execute("PRAGMA user_version").fetchone()[0])

    def connection_policy(self) -> dict[str, Any]:
        with self._connect() as connection:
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

    def integrity_status(self) -> dict[str, Any]:
        probe_id = new_id("probe")
        with self._write() as connection:
            connection.execute(
                "INSERT INTO health_probe VALUES (?, ?)", (probe_id, utc_now())
            )
            assert connection.execute(
                "SELECT probe_id FROM health_probe WHERE probe_id=?", (probe_id,)
            ).fetchone()
            connection.execute("DELETE FROM health_probe WHERE probe_id=?", (probe_id,))
        with self._connect(readonly=True) as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        return {
            "ok": integrity == "ok" and not foreign_keys,
            "integrity": integrity,
            "foreign_key_errors": len(foreign_keys),
            "schema_version": self.schema_version,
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

    def get_workspace(self, workspace_id: str) -> dict[str, Any] | None:
        with self._connect(readonly=True) as connection:
            row = connection.execute(
                "SELECT * FROM workspaces WHERE workspace_id=?", (workspace_id,)
            ).fetchone()
        return self._row(row)

    def list_workspaces(
        self, *, offset: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        self._page(offset, limit)
        with self._connect(readonly=True) as connection:
            rows = connection.execute(
                "SELECT * FROM workspaces ORDER BY created_at, workspace_id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _page(offset: int, limit: int) -> None:
        if offset < 0 or not 1 <= limit <= 500:
            raise ValueError("pagination requires offset >= 0 and 1 <= limit <= 500")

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
    ) -> dict[str, Any]:
        run_id = new_id("run")
        now = utc_now()
        with self._write() as connection:
            connection.execute(
                """INSERT INTO runs
                   (run_id,workspace_id,dataset_version_id,rerun_of_run_id,tool_id,
                    tool_version,schema_version,status,idempotency_key,
                    canonical_request_hash,created_at,application_version)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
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
                ),
            )
            self._insert_event(
                connection, run_id, None, "accepted", "run.accepted", {}, actor
            )
        run = self.get_run(run_id)
        assert run is not None
        return run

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

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect(readonly=True) as connection:
            row = connection.execute(
                "SELECT * FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
        return self._row(row)

    def list_runs(
        self,
        *,
        workspace_id: str | None = None,
        tool_id: str | None = None,
        status: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        self._page(offset, limit)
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
        where = " WHERE " + " AND ".join(predicates) if predicates else ""
        parameters.extend([limit, offset])
        with self._connect(readonly=True) as connection:
            rows = connection.execute(
                f"SELECT * FROM runs{where} ORDER BY created_at DESC, run_id DESC LIMIT ? OFFSET ?",
                parameters,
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
        with self._connect(readonly=True) as connection:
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
                    item_count,content_fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?)""",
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
                    )
                ),
            )

    def record_run_output(self, payload: Mapping[str, Any]) -> None:
        with self._write() as connection:
            connection.execute(
                """INSERT INTO run_outputs
                   (run_id,output_name,output_type,duckdb_relation_key,artifact_id,
                    sha256,media_type,item_count,schema_json)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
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
                ),
            )

    def list_run_inputs(self, run_id: str) -> list[dict[str, Any]]:
        return self._list_owned("run_inputs", run_id, "logical_role")

    def list_run_outputs(self, run_id: str) -> list[dict[str, Any]]:
        return self._list_owned("run_outputs", run_id, "output_name")

    def _list_owned(self, table: str, run_id: str, order: str) -> list[dict[str, Any]]:
        if table not in {"run_inputs", "run_outputs"}:
            raise ValueError("invalid owned table")
        with self._connect(readonly=True) as connection:
            rows = connection.execute(
                f"SELECT * FROM {table} WHERE run_id=? ORDER BY {order}", (run_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def register_artifact(self, artifact: Mapping[str, Any]) -> dict[str, Any]:
        with self._write() as connection:
            connection.execute(
                """INSERT INTO artifacts
                   (artifact_id,workspace_id,run_id,dataset_version_id,kind,media_type,
                    relative_path,sha256,size_bytes,created_at,availability_state,immutable)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,1)""",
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
                ),
            )
        result = self.get_artifact(str(artifact["artifact_id"]))
        assert result is not None
        return result

    def get_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        with self._connect(readonly=True) as connection:
            row = connection.execute(
                "SELECT * FROM artifacts WHERE artifact_id=?", (artifact_id,)
            ).fetchone()
        return self._row(row)

    def list_artifacts_for_run(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect(readonly=True) as connection:
            rows = connection.execute(
                "SELECT * FROM artifacts WHERE run_id=? ORDER BY created_at, artifact_id",
                (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def set_artifact_availability(self, artifact_id: str, state: str) -> None:
        if state not in {"present", "missing", "hash_mismatch", "quarantined"}:
            raise ValueError("invalid artifact availability")
        with self._write() as connection:
            connection.execute(
                "UPDATE artifacts SET availability_state=? WHERE artifact_id=?",
                (state, artifact_id),
            )

    def claim_idempotency(
        self, *, scope: str, key: str, request_hash: str, run_id: str
    ) -> tuple[str, str]:
        with self._write() as connection:
            existing = connection.execute(
                "SELECT canonical_request_hash,run_id FROM idempotency_claims WHERE scope=? AND idempotency_key=?",
                (scope, key),
            ).fetchone()
            if existing is not None:
                if existing[0] != request_hash:
                    return "conflict", str(existing[1])
                return "replay", str(existing[1])
            connection.execute(
                "INSERT INTO idempotency_claims VALUES (?,?,?,?,?,?,NULL)",
                (scope, key, request_hash, run_id, "claimed", utc_now()),
            )
        return "claimed", run_id

    def register_source(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        source_id = str(payload.get("source_id") or new_id("src"))
        with self._write() as connection:
            connection.execute(
                """INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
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
                    payload.get("import_status", "completed"),
                    canonical_json(payload["import_error"])
                    if payload.get("import_error") is not None
                    else None,
                    payload.get("created_at", utc_now()),
                ),
            )
        return self.get_source(source_id) or {}

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        with self._connect(readonly=True) as connection:
            row = connection.execute(
                "SELECT * FROM sources WHERE source_id=?", (source_id,)
            ).fetchone()
        return self._row(row)

    def register_dataset_version(
        self,
        *,
        dataset: Mapping[str, Any],
        version: Mapping[str, Any],
        columns: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        now = utc_now()
        dataset_id = str(dataset.get("dataset_id") or new_id("ds"))
        version_id = str(version.get("dataset_version_id") or new_id("dsv"))
        with self._write() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO datasets
                   (dataset_id,workspace_id,name,current_version_id,created_at,updated_at,revision)
                   VALUES (?,?,?,NULL,?,?,1)""",
                (dataset_id, dataset["workspace_id"], dataset["name"], now, now),
            )
            connection.execute(
                """INSERT INTO dataset_versions VALUES
                   (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    version_id,
                    dataset_id,
                    dataset["workspace_id"],
                    version.get("parent_version_id"),
                    version.get("source_id"),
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
                ),
            )
            for column in columns:
                connection.execute(
                    "INSERT INTO columns VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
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
            connection.execute(
                "UPDATE datasets SET current_version_id=?,updated_at=?,revision=revision+1 WHERE dataset_id=?",
                (version_id, now, dataset_id),
            )
        result = self.get_dataset_version(version_id)
        assert result is not None
        return result

    def get_dataset_version(self, version_id: str) -> dict[str, Any] | None:
        with self._connect(readonly=True) as connection:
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
        with self._connect(readonly=True) as connection:
            rows = connection.execute(
                "SELECT * FROM columns WHERE dataset_version_id=? ORDER BY source_ordinal",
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
        with self._connect(readonly=True) as connection:
            rows = connection.execute(
                f"""SELECT v.*,d.name FROM dataset_versions v JOIN datasets d
                    ON d.dataset_id=v.dataset_id {where}
                    ORDER BY v.created_at DESC,v.dataset_version_id DESC LIMIT ? OFFSET ?""",
                parameters,
            ).fetchall()
        return [dict(row) for row in rows]

    def list_run_events(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect(readonly=True) as connection:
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

    def backup_to(self, destination: str | Path) -> Path:
        target = Path(destination).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        staging = target.with_name(target.name + f".staging-{uuid.uuid4().hex}")
        if staging.exists() or target.exists():
            raise FileExistsError(target)
        with self._write() as source:
            source.execute("PRAGMA wal_checkpoint(FULL)")
            with sqlite3.connect(staging) as backup:
                source.backup(backup)
        with sqlite3.connect(f"file:{staging}?mode=ro", uri=True) as verify:
            if verify.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                staging.unlink(missing_ok=True)
                raise RuntimeError("SQLite backup integrity verification failed")
        staging.replace(target)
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
