"""Dedicated internal DuckDB analytical relation plane."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
import time
from typing import Any, Mapping, Sequence

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from bms_stats_toolkit.config import reject_symlink_components
from bms_stats_toolkit.persistence.artifacts import ArtifactReceipt, ArtifactStore
from bms_stats_toolkit.persistence.metadata import utc_now

SCHEMA_VERSION = 1
REQUIRED_REGISTRY_RECEIPTS = (
    ("bms_dataset_registry", "content_fingerprint"),
    ("bms_run_input_registry", "schema_fingerprint"),
    ("bms_run_output_registry", "content_fingerprint"),
)
_STORAGE_MODE_TABLE = "table"
_STORAGE_MODE_PARQUET = "parquet_artifact"


class AnalyticsStore:
    """Owns generated relations; callers can only use registered opaque keys."""

    def __init__(
        self, path: str | Path, *, artifact_store: ArtifactStore | None = None
    ) -> None:
        requested = reject_symlink_components(path, label="DuckDB path")
        requested.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        reject_symlink_components(requested, label="DuckDB path")
        if os.path.lexists(requested):
            descriptor = os.open(requested, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
            try:
                os.fchmod(descriptor, 0o600)
            finally:
                os.close(descriptor)
        self.path = requested
        self._artifact_store = artifact_store
        self._verified_parquet_fingerprints: dict[str, dict[str, Any]] = {}
        self._default_memory_limit: str | None = None
        self._lock = threading.RLock()
        self._connection = duckdb.connect(str(self.path))
        reject_symlink_components(self.path, label="DuckDB path")
        os.chmod(self.path, 0o600, follow_symlinks=False)
        self._configure()
        self._initialize()

    def _configure(self) -> None:
        self._connection.sql("SET autoinstall_known_extensions=false")
        self._connection.sql("SET autoload_known_extensions=false")
        self._connection.sql("SET enable_external_access=false")
        row = self._connection.execute(
            "SELECT value FROM duckdb_settings() WHERE name = 'memory_limit'"
        ).fetchone()
        if row is not None and row[0] is not None:
            self._default_memory_limit = str(row[0])

    def _initialize(self) -> None:
        self._connection.sql(
            """CREATE TABLE IF NOT EXISTS bms_schema_version (
                   version INTEGER PRIMARY KEY, applied_at VARCHAR NOT NULL)
            """
        )
        self._connection.execute(
            "INSERT OR IGNORE INTO bms_schema_version VALUES (1, ?)", [utc_now()]
        )
        version = self._connection.sql(
            "SELECT max(version) FROM bms_schema_version"
        ).fetchone()[0]
        if version != SCHEMA_VERSION:
            raise RuntimeError(f"unsupported analytical schema version {version}")
        self._connection.sql(
            """CREATE TABLE IF NOT EXISTS bms_dataset_registry (
                   dataset_version_id VARCHAR PRIMARY KEY,
                   workspace_id VARCHAR NOT NULL,
                   relation_name VARCHAR NOT NULL UNIQUE,
                   parquet_sha256 VARCHAR NOT NULL,
                   row_count BIGINT NOT NULL,
                   column_count BIGINT NOT NULL,
                   schema_fingerprint VARCHAR NOT NULL,
                   content_fingerprint VARCHAR NOT NULL,
                   registered_at VARCHAR NOT NULL)
            """
        )
        self._connection.sql(
            """CREATE TABLE IF NOT EXISTS bms_run_input_registry (
                   run_id VARCHAR NOT NULL,
                   logical_role VARCHAR NOT NULL,
                   relation_name VARCHAR NOT NULL UNIQUE,
                   source_dataset_version_id VARCHAR,
                   item_count BIGINT NOT NULL,
                   schema_fingerprint VARCHAR NOT NULL,
                   content_fingerprint VARCHAR NOT NULL,
                   parquet_sha256 VARCHAR,
                   storage_mode VARCHAR DEFAULT 'table',
                   PRIMARY KEY(run_id, logical_role))
            """
        )
        self._connection.sql(
            """CREATE TABLE IF NOT EXISTS bms_run_output_registry (
                   run_id VARCHAR NOT NULL,
                   output_name VARCHAR NOT NULL,
                   output_type VARCHAR NOT NULL,
                   relation_name VARCHAR NOT NULL UNIQUE,
                   parquet_sha256 VARCHAR,
                   item_count BIGINT NOT NULL,
                   schema_fingerprint VARCHAR NOT NULL,
                   content_fingerprint VARCHAR NOT NULL,
                   storage_mode VARCHAR DEFAULT 'table',
                   PRIMARY KEY(run_id, output_name))
            """
        )
        self._upgrade_registry_receipts()
        self._ensure_storage_columns()

    def _ensure_storage_columns(self) -> None:
        """Idempotently ensure artifact-backed storage columns exist on run registries."""
        additions = (
            ("bms_run_input_registry", "parquet_sha256", "VARCHAR"),
            ("bms_run_input_registry", "storage_mode", "VARCHAR DEFAULT 'table'"),
            ("bms_run_output_registry", "storage_mode", "VARCHAR DEFAULT 'table'"),
        )
        missing: list[tuple[str, str, str]] = []
        for table, column, column_def in additions:
            present = self._connection.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema='main' AND table_name=? AND column_name=?",
                [table, column],
            ).fetchone()
            if present is None:
                missing.append((table, column, column_def))
        needs_mode_fill = False
        if not missing:
            for table in ("bms_run_input_registry", "bms_run_output_registry"):
                nulls = int(
                    self._connection.execute(
                        f"SELECT count(*) FROM {self._quoted(table)} "
                        "WHERE storage_mode IS NULL"
                    ).fetchone()[0]
                )
                if nulls > 0:
                    needs_mode_fill = True
                    break
        if not missing and not needs_mode_fill:
            return
        self._connection.sql("BEGIN TRANSACTION")
        try:
            for table, column, column_def in missing:
                self._connection.sql(
                    f"ALTER TABLE {self._quoted(table)} "
                    f"ADD COLUMN {self._quoted(column)} {column_def}"
                )
            for table in ("bms_run_input_registry", "bms_run_output_registry"):
                self._connection.sql(
                    f"UPDATE {self._quoted(table)} SET storage_mode='table' "
                    "WHERE storage_mode IS NULL"
                )
            self._connection.sql("COMMIT")
        except Exception:
            self._connection.sql("ROLLBACK")
            raise

    def _upgrade_registry_receipts(self) -> None:
        """Backfill exact-prior receipt columns from authoritative relations."""
        upgrades = (
            ("bms_dataset_registry", "content_fingerprint"),
            ("bms_run_input_registry", "schema_fingerprint"),
            ("bms_run_output_registry", "content_fingerprint"),
        )
        needs_backfill = False
        self._connection.sql("BEGIN TRANSACTION")
        try:
            for table, column in upgrades:
                present = self._connection.execute(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema='main' AND table_name=? AND column_name=?",
                    [table, column],
                ).fetchone()
                if present is None:
                    self._connection.sql(
                        f"ALTER TABLE {self._quoted(table)} "
                        f"ADD COLUMN {self._quoted(column)} VARCHAR"
                    )
                    needs_backfill = True
                null_count = int(
                    self._connection.execute(
                        f"SELECT count(*) FROM {self._quoted(table)} "
                        f"WHERE {self._quoted(column)} IS NULL"
                    ).fetchone()[0]
                )
                needs_backfill = needs_backfill or null_count > 0
            if not needs_backfill:
                self._connection.sql("COMMIT")
                return

            registries = (
                ("bms_dataset_registry", "row_count", "column_count"),
                ("bms_run_input_registry", "item_count", None),
                ("bms_run_output_registry", "item_count", None),
            )
            for table, row_field, column_field in registries:
                table_cols = {
                    str(col_row[0])
                    for col_row in self._connection.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema='main' AND table_name=?",
                        [table],
                    ).fetchall()
                }
                selected = [
                    "relation_name",
                    row_field,
                    "schema_fingerprint",
                    "content_fingerprint",
                ]
                if column_field is not None:
                    selected.append(column_field)
                has_mode = "storage_mode" in table_cols
                has_sha = "parquet_sha256" in table_cols
                if has_mode:
                    selected.append("storage_mode")
                if has_sha:
                    selected.append("parquet_sha256")
                rows = self._connection.execute(
                    "SELECT "
                    + ",".join(self._quoted(field) for field in selected)
                    + f" FROM {self._quoted(table)}"
                ).fetchall()
                for row in rows:
                    relation = str(row[0])
                    col_idx = 5 if column_field is not None else 4
                    mode = str(row[col_idx] or "table") if has_mode else "table"
                    if has_mode:
                        col_idx += 1
                    parquet_sha = row[col_idx] if has_sha else None
                    if mode == "parquet_artifact":
                        if self._artifact_store is None or not isinstance(
                            parquet_sha, str
                        ):
                            raise ValueError(
                                "parquet-backed relation missing verified artifact"
                            )
                        payload = self._artifact_store.read_verified_digest(parquet_sha)
                        pq_table = pq.read_table(pa.BufferReader(payload))
                        actual = self._table_fingerprints(pq_table)
                    else:
                        actual = self._relation_fingerprints(relation)
                    expected_rows = int(row[1])
                    expected_schema = row[2]
                    expected_content = row[3]
                    if actual["row_count"] != expected_rows:
                        raise ValueError("registered row count contradicts relation")
                    if (
                        expected_schema is not None
                        and expected_schema != actual["schema_fingerprint"]
                    ):
                        raise ValueError(
                            "registered schema receipt contradicts relation"
                        )
                    if (
                        expected_content is not None
                        and expected_content != actual["content_fingerprint"]
                    ):
                        raise ValueError(
                            "registered content receipt contradicts relation"
                        )
                    if column_field is not None and actual["column_count"] != int(
                        row[4]
                    ):
                        raise ValueError("registered column count contradicts relation")
                    self._connection.execute(
                        f"UPDATE {self._quoted(table)} SET "
                        "schema_fingerprint=?,content_fingerprint=? "
                        "WHERE relation_name=?",
                        [
                            actual["schema_fingerprint"],
                            actual["content_fingerprint"],
                            relation,
                        ],
                    )
            self._connection.sql("COMMIT")
        except Exception as exc:
            self._connection.sql("ROLLBACK")
            raise RuntimeError(
                "unable to backfill analytical registry receipts from authoritative relations"
            ) from exc

    @staticmethod
    def _relation(prefix: str, *identity: str) -> str:
        digest = hashlib.sha256("\x00".join(identity).encode()).hexdigest()[:24]
        return f"{prefix}_{digest}"

    @staticmethod
    def _quoted(identifier: str) -> str:
        # Generated identifiers are always a closed lowercase ASCII alphabet.
        if not identifier.replace("_", "").isalnum() or not identifier.isascii():
            raise ValueError("invalid internal relation key")
        return f'"{identifier}"'

    @staticmethod
    def _quoted_approved_column(identifier: str, approved: frozenset[str]) -> str:
        # Column names originate in imported data, but may enter SQL only after
        # exact catalog approval. SQL-standard quote doubling then makes the
        # approved value an identifier rather than executable text.
        if identifier not in approved or "\x00" in identifier:
            raise ValueError("unapproved analytical column identifier")
        return f'"{identifier.replace(chr(34), chr(34) * 2)}"'

    def _materialize_arrow(self, relation: str, table: pa.Table) -> None:
        temporary = "bms_arrow_input"
        self._connection.register(temporary, table)
        try:
            self._connection.sql(
                f"CREATE TABLE {self._quoted(relation)} AS SELECT * FROM {temporary}"
            )
        finally:
            self._connection.unregister(temporary)

    def _normalize_arrow_locked(self, table: pa.Table) -> pa.Table:
        probe = "_bms_arrow_probe"
        self._connection.register(probe, table)
        try:
            described = self._connection.sql(f"DESCRIBE {probe}").fetchall()
            columns = [str(row[0]) for row in described]
            order = ""
            for candidate in ("ordinal", "row_locator"):
                if candidate in columns:
                    order = f" ORDER BY {self._quoted(candidate)}"
                    break
            return (
                self._connection.sql(f"SELECT * FROM {probe}{order}")
                .to_arrow_table()
                .combine_chunks()
            )
        finally:
            self._connection.unregister(probe)

    def normalize_arrow_for_parquet(self, table: pa.Table) -> pa.Table:
        """Normalize an Arrow table via DuckDB temp view (null->int32, large_string->string)."""
        with self._lock:
            return self._normalize_arrow_locked(table)

    def _live_relation_table(self, relation: str) -> pa.Table:
        described = self._connection.sql(
            f"DESCRIBE {self._quoted(relation)}"
        ).fetchall()
        columns = [str(row[0]) for row in described]
        order = ""
        for candidate in ("ordinal", "row_locator"):
            if candidate in columns:
                order = f" ORDER BY {self._quoted(candidate)}"
                break
        return self._connection.sql(
            f"SELECT * FROM {self._quoted(relation)}{order}"
        ).to_arrow_table()

    @staticmethod
    def _fingerprints_from_live(
        described: Sequence[tuple[Any, ...]], live: pa.Table
    ) -> dict[str, Any]:
        schema = [
            {
                "name": str(row[0]),
                "physical_type": str(row[1]),
                "nullable": str(row[2]).upper() == "YES",
            }
            for row in described
        ]
        schema_fingerprint = hashlib.sha256(
            json.dumps(schema, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        table = live.combine_chunks()
        if any(column.null_count for column in table.columns):
            # Arrow validity buffers may contain unspecified padding bits. DuckDB can
            # emit different physical padding bytes for repeated reads of the same
            # nullable logical table, so hashing raw IPC bytes produces false
            # integrity failures. Rebuild nullable arrays from logical values to
            # canonicalize those buffers. Keep the historical non-null algorithm so
            # existing deployed receipts remain valid.
            table = pa.Table.from_arrays(
                [
                    pa.array(column.to_pylist(), type=column.type)
                    for column in table.columns
                ],
                schema=table.schema,
            )
        sink = pa.BufferOutputStream()
        with pa.ipc.new_stream(sink, table.schema) as writer:
            writer.write_table(table)
        content_fingerprint = hashlib.sha256(sink.getvalue().to_pybytes()).hexdigest()
        return {
            "row_count": table.num_rows,
            "column_count": table.num_columns,
            "schema": schema,
            "schema_fingerprint": schema_fingerprint,
            "content_fingerprint": content_fingerprint,
        }

    def _table_fingerprints(self, table: pa.Table) -> dict[str, Any]:
        probe = "_bms_arrow_probe"
        with self._lock:
            self._connection.register(probe, table)
            try:
                described = self._connection.sql(f"DESCRIBE {probe}").fetchall()
                columns = [str(row[0]) for row in described]
                order = ""
                for candidate in ("ordinal", "row_locator"):
                    if candidate in columns:
                        order = f" ORDER BY {self._quoted(candidate)}"
                        break
                live = self._connection.sql(
                    f"SELECT * FROM {probe}{order}"
                ).to_arrow_table()
            finally:
                self._connection.unregister(probe)
        return self._fingerprints_from_live(described, live)

    def _relation_fingerprints(self, relation: str) -> dict[str, Any]:
        described = self._connection.sql(
            f"DESCRIBE {self._quoted(relation)}"
        ).fetchall()
        live = self._live_relation_table(relation)
        return self._fingerprints_from_live(described, live)

    def _lookup_registry(self, relation: str) -> dict[str, Any] | None:
        row = self._connection.execute(
            """SELECT dataset_version_id,workspace_id,relation_name,row_count,
                      column_count,schema_fingerprint,content_fingerprint,
                      parquet_sha256
               FROM bms_dataset_registry WHERE relation_name=?""",
            [relation],
        ).fetchone()
        if row is not None:
            return {
                "registry_type": "dataset",
                "dataset_version_id": str(row[0]),
                "workspace_id": str(row[1]),
                "relation_name": str(row[2]),
                "row_count": int(row[3]),
                "column_count": int(row[4]),
                "schema_fingerprint": row[5],
                "content_fingerprint": row[6],
                "parquet_sha256": str(row[7]),
                "storage_mode": _STORAGE_MODE_TABLE,
            }
        row = self._connection.execute(
            """SELECT run_id,logical_role,relation_name,item_count,
                      schema_fingerprint,content_fingerprint,
                      source_dataset_version_id,parquet_sha256,storage_mode
               FROM bms_run_input_registry WHERE relation_name=?""",
            [relation],
        ).fetchone()
        if row is not None:
            return {
                "registry_type": "run_input",
                "run_id": str(row[0]),
                "logical_role": str(row[1]),
                "relation_name": str(row[2]),
                "row_count": int(row[3]),
                "schema_fingerprint": row[4],
                "content_fingerprint": row[5],
                "source_dataset_version_id": row[6],
                "parquet_sha256": row[7],
                "storage_mode": row[8],
            }
        row = self._connection.execute(
            """SELECT run_id,output_name,output_type,relation_name,
                      parquet_sha256,item_count,schema_fingerprint,
                      content_fingerprint,storage_mode
               FROM bms_run_output_registry WHERE relation_name=?""",
            [relation],
        ).fetchone()
        if row is not None:
            return {
                "registry_type": "run_output",
                "run_id": str(row[0]),
                "output_name": str(row[1]),
                "output_type": str(row[2]),
                "relation_name": str(row[3]),
                "parquet_sha256": row[4],
                "row_count": int(row[5]),
                "schema_fingerprint": row[6],
                "content_fingerprint": row[7],
                "storage_mode": row[8],
            }
        return None

    def _load_relation_table(
        self, relation: str, registry: Mapping[str, Any]
    ) -> pa.Table:
        mode = registry.get("storage_mode")
        if mode == _STORAGE_MODE_PARQUET:
            if self._artifact_store is None:
                raise RuntimeError(
                    "artifact store is required to resolve parquet_artifact relation"
                )
            sha256 = registry.get("parquet_sha256")
            if not isinstance(sha256, str) or not sha256:
                raise RuntimeError(
                    "missing parquet_sha256 for parquet_artifact relation"
                )
            payload = self._artifact_store.read_verified_digest(sha256)
            try:
                return pq.read_table(pa.BufferReader(payload))
            except Exception as exc:
                raise RuntimeError("artifact parquet is unreadable") from exc
        if mode == _STORAGE_MODE_TABLE:
            with self._lock:
                return self._live_relation_table(relation)
        raise RuntimeError(f"unsupported relation storage_mode: {mode!r}")

    @staticmethod
    def _rewrite_arrow_identities(
        table: pa.Table, replacements: Mapping[str, str]
    ) -> pa.Table:
        rewritten = table
        for name in ("workspace_id", "dataset_version_id", "run_id", "artifact_id"):
            if name not in rewritten.column_names:
                continue
            index = rewritten.column_names.index(name)
            column = rewritten.column(index)
            values = [
                replacements.get(str(value), str(value)) if value is not None else None
                for value in column.to_pylist()
            ]
            rewritten = rewritten.set_column(
                index, name, pa.array(values, type=column.type)
            )
        if "row_locator" in rewritten.column_names:
            index = rewritten.column_names.index("row_locator")
            column = rewritten.column(index)
            values = []
            for value in column.to_pylist():
                text = str(value) if value is not None else None
                if text is not None:
                    for source, target in replacements.items():
                        if text.startswith(source + ":"):
                            text = target + text[len(source) :]
                            break
                values.append(text)
            rewritten = rewritten.set_column(
                index, "row_locator", pa.array(values, type=column.type)
            )
        return rewritten

    @staticmethod
    def _portable_parquet_bytes(table: pa.Table) -> bytes:
        sink = pa.BufferOutputStream()
        pq.write_table(
            table.combine_chunks(),
            sink,
            compression="NONE",
            use_dictionary=False,
            write_statistics=True,
        )
        return sink.getvalue().to_pybytes()

    def remap_portable_parquet(
        self, payload: bytes, replacements: Mapping[str, str]
    ) -> bytes:
        """Rewrite identity-bearing columns in one verified portable Parquet object."""
        try:
            table = pq.read_table(pa.BufferReader(payload))
        except Exception as exc:
            raise ValueError("portable artifact is not readable Parquet") from exc
        return self._portable_parquet_bytes(
            self._rewrite_arrow_identities(table, replacements)
        )

    def remap_portable_relation(
        self,
        descriptor: Mapping[str, Any],
        payload: bytes,
        replacements: Mapping[str, str],
    ) -> tuple[bytes, dict[str, Any]]:
        """Rewrite relation rows and recompute receipts from target-authoritative bytes."""
        try:
            table = pq.read_table(pa.BufferReader(payload))
        except Exception as exc:
            raise ValueError(
                "portable bundle relation is not readable Parquet"
            ) from exc
        table = self._rewrite_arrow_identities(table, replacements)
        rewritten_payload = self._portable_parquet_bytes(table)
        fingerprints = self._table_fingerprints(table)
        rewritten = dict(descriptor)
        for field in (
            "row_count",
            "schema_fingerprint",
            "content_fingerprint",
        ):
            rewritten[field] = fingerprints[field]
        if rewritten.get("registry_type") == "dataset":
            rewritten["column_count"] = fingerprints["column_count"]
        return rewritten_payload, rewritten

    def relation_registered(self, relation: str) -> bool:
        """Return whether a generated relation identity is already occupied."""
        with self._lock:
            return self._known_relation(relation)

    def register_dataset(
        self,
        *,
        dataset_version_id: str,
        workspace_id: str,
        artifact_store: ArtifactStore,
        artifact: ArtifactReceipt | Mapping[str, object],
    ) -> str:
        payload = artifact_store.read_verified(artifact)
        expected_sha256 = (
            artifact.sha256
            if isinstance(artifact, ArtifactReceipt)
            else str(artifact["sha256"])
        )
        relation = self._relation("ds", dataset_version_id)
        with self._lock:
            existing = self._connection.execute(
                "SELECT workspace_id,parquet_sha256,row_count "
                "FROM bms_dataset_registry WHERE dataset_version_id=?",
                [dataset_version_id],
            ).fetchone()
            if existing is not None:
                if (
                    str(existing[0]) != workspace_id
                    or str(existing[1]) != expected_sha256
                ):
                    raise ValueError("dataset relation identity conflict")
                status = self.verify_relation(relation, expected_rows=int(existing[2]))
                if not status["ok"]:
                    raise RuntimeError(
                        "registered dataset relation failed verification"
                    )
                return relation
            try:
                table = pq.read_table(pa.BufferReader(payload))
            except Exception as exc:
                raise ValueError("verified artifact is not readable Parquet") from exc
            self._connection.sql("BEGIN TRANSACTION")
            try:
                self._materialize_arrow(relation, table)
                fingerprints = self._relation_fingerprints(relation)
                self._connection.execute(
                    """INSERT INTO bms_dataset_registry
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    [
                        dataset_version_id,
                        workspace_id,
                        relation,
                        expected_sha256,
                        fingerprints["row_count"],
                        fingerprints["column_count"],
                        fingerprints["schema_fingerprint"],
                        fingerprints["content_fingerprint"],
                        utc_now(),
                    ],
                )
                self._connection.sql("COMMIT")
            except Exception:
                self._connection.sql("ROLLBACK")
                raise
        return relation

    def materialize_run_input(
        self,
        *,
        run_id: str,
        role: str,
        values: Sequence[Any] | pa.Array | pa.ChunkedArray | Any,
        row_locators: list[str] | None = None,
        source_dataset_version_id: str | None = None,
        parquet_sha256: str | None = None,
    ) -> str:
        value_count = len(values)
        if row_locators is None:
            row_locators = [f"{run_id}:{role}:{index}" for index in range(value_count)]
        if len(row_locators) != value_count:
            raise ValueError("row locator count must equal value count")
        relation = self._relation("ri", run_id, role)
        if self._artifact_store is not None and parquet_sha256 is not None:
            payload = self._artifact_store.read_verified_digest(parquet_sha256)
            try:
                pq_table = pq.read_table(pa.BufferReader(payload))
            except Exception as exc:
                raise ValueError("verified artifact is not readable Parquet") from exc
            if pq_table.num_rows != value_count:
                raise ValueError("run input parquet row count contradicts values")
            with self._lock:
                fingerprints = self._table_fingerprints(pq_table)
                if fingerprints["row_count"] != value_count:
                    raise ValueError("run input parquet row count contradicts values")
                self._verified_parquet_fingerprints[parquet_sha256] = dict(fingerprints)
                self._connection.sql("BEGIN TRANSACTION")
                try:
                    self._connection.execute(
                        """INSERT INTO bms_run_input_registry
                           (run_id,logical_role,relation_name,
                            source_dataset_version_id,item_count,
                            schema_fingerprint,content_fingerprint,
                            parquet_sha256,storage_mode)
                           VALUES (?,?,?,?,?,?,?,?,?)""",
                        [
                            run_id,
                            role,
                            relation,
                            source_dataset_version_id,
                            value_count,
                            fingerprints["schema_fingerprint"],
                            fingerprints["content_fingerprint"],
                            parquet_sha256,
                            _STORAGE_MODE_PARQUET,
                        ],
                    )
                    self._connection.sql("COMMIT")
                except Exception:
                    self._connection.sql("ROLLBACK")
                    raise
            return relation
        value_col = (
            values
            if isinstance(values, (pa.Array, pa.ChunkedArray))
            else pa.array(values)
        )
        table = pa.table(
            {
                "run_id": [run_id] * value_count,
                "role": [role] * value_count,
                "ordinal": list(range(value_count)),
                "row_locator": row_locators,
                "value": value_col,
            }
        )
        with self._lock:
            self._connection.sql("BEGIN TRANSACTION")
            try:
                self._materialize_arrow(relation, table)
                fingerprints = self._relation_fingerprints(relation)
                self._connection.execute(
                    """INSERT INTO bms_run_input_registry
                       (run_id,logical_role,relation_name,
                        source_dataset_version_id,item_count,
                        schema_fingerprint,content_fingerprint,
                        parquet_sha256,storage_mode)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    [
                        run_id,
                        role,
                        relation,
                        source_dataset_version_id,
                        value_count,
                        fingerprints["schema_fingerprint"],
                        fingerprints["content_fingerprint"],
                        parquet_sha256,
                        _STORAGE_MODE_TABLE,
                    ],
                )
                self._connection.sql("COMMIT")
            except Exception:
                self._connection.sql("ROLLBACK")
                raise
        return relation

    def materialize_run_output(
        self,
        *,
        run_id: str,
        name: str,
        output_type: str,
        frame: pd.DataFrame | pa.Table,
        parquet_sha256: str | None = None,
    ) -> str:
        expected_rows = (
            len(frame) if isinstance(frame, pd.DataFrame) else frame.num_rows
        )
        relation = self._relation("ro", run_id, name)
        if self._artifact_store is not None and parquet_sha256 is not None:
            payload = self._artifact_store.read_verified_digest(parquet_sha256)
            try:
                pq_table = pq.read_table(pa.BufferReader(payload))
            except Exception as exc:
                raise ValueError("verified artifact is not readable Parquet") from exc
            if pq_table.num_rows != expected_rows:
                raise ValueError("run output parquet row count contradicts frame")
            with self._lock:
                fingerprints = self._table_fingerprints(pq_table)
                if fingerprints["row_count"] != expected_rows:
                    raise ValueError("run output parquet row count contradicts frame")
                self._verified_parquet_fingerprints[parquet_sha256] = dict(fingerprints)
                self._connection.sql("BEGIN TRANSACTION")
                try:
                    self._connection.execute(
                        """INSERT INTO bms_run_output_registry
                           (run_id,output_name,output_type,relation_name,
                            parquet_sha256,item_count,schema_fingerprint,
                            content_fingerprint,storage_mode)
                           VALUES (?,?,?,?,?,?,?,?,?)""",
                        [
                            run_id,
                            name,
                            output_type,
                            relation,
                            parquet_sha256,
                            expected_rows,
                            fingerprints["schema_fingerprint"],
                            fingerprints["content_fingerprint"],
                            _STORAGE_MODE_PARQUET,
                        ],
                    )
                    self._connection.sql("COMMIT")
                except Exception:
                    self._connection.sql("ROLLBACK")
                    raise
            return relation
        table = (
            pa.Table.from_pandas(frame, preserve_index=False)
            if isinstance(frame, pd.DataFrame)
            else frame
        )
        with self._lock:
            self._connection.sql("BEGIN TRANSACTION")
            try:
                self._materialize_arrow(relation, table)
                fingerprints = self._relation_fingerprints(relation)
                self._connection.execute(
                    """INSERT INTO bms_run_output_registry
                       (run_id,output_name,output_type,relation_name,
                        parquet_sha256,item_count,schema_fingerprint,
                        content_fingerprint,storage_mode)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    [
                        run_id,
                        name,
                        output_type,
                        relation,
                        parquet_sha256,
                        table.num_rows,
                        fingerprints["schema_fingerprint"],
                        fingerprints["content_fingerprint"],
                        _STORAGE_MODE_TABLE,
                    ],
                )
                self._connection.sql("COMMIT")
            except Exception:
                self._connection.sql("ROLLBACK")
                raise
        return relation

    def _known_relation(self, relation: str) -> bool:
        row = self._connection.execute(
            """SELECT relation_name FROM bms_dataset_registry WHERE relation_name=?
               UNION ALL SELECT relation_name FROM bms_run_input_registry WHERE relation_name=?
               UNION ALL SELECT relation_name FROM bms_run_output_registry WHERE relation_name=?""",
            [relation, relation, relation],
        ).fetchone()
        return row is not None

    def read_columns_arrow(
        self,
        relation: str,
        columns: Sequence[str],
    ) -> pa.Table:
        """Read selected approved columns from a registered relation as an Arrow table."""
        if not columns:
            raise ValueError("at least one column must be requested")
        with self._lock:
            registry = self._lookup_registry(relation)
            if registry is None:
                raise KeyError("unknown analytical relation")
            mode = registry.get("storage_mode")
            if mode == _STORAGE_MODE_TABLE:
                return self._read_columns_sql_locked(self._quoted(relation), columns)
        table = self._load_relation_table(relation, registry)
        probe = "_bms_arrow_probe"
        with self._lock:
            self._connection.register(probe, table)
            try:
                return self._read_columns_sql_locked(probe, columns)
            finally:
                self._connection.unregister(probe)

    def _read_columns_sql_locked(
        self, target_sql: str, columns: Sequence[str]
    ) -> pa.Table:
        described = [
            str(item[0])
            for item in self._connection.sql(f"DESCRIBE {target_sql}").fetchall()
        ]
        approved = frozenset(described)
        projected = ",".join(
            self._quoted_approved_column(str(column), approved) for column in columns
        )
        order = ""
        for candidate in ("ordinal", "row_locator"):
            if candidate in approved:
                order = f" ORDER BY {self._quoted(candidate)}"
                break
        return self._connection.sql(
            f"SELECT {projected} FROM {target_sql}{order}"
        ).to_arrow_table()

    def _query_sql_locked(
        self,
        target_sql: str,
        *,
        offset: int,
        limit: int,
        sort_column: str | None,
        descending: bool,
    ) -> list[dict[str, Any]]:
        columns = [
            str(item[0])
            for item in self._connection.sql(f"DESCRIBE {target_sql}").fetchall()
        ]
        if sort_column is not None and sort_column not in columns:
            raise ValueError("sort column is not in relation schema")
        order = ""
        if sort_column:
            approved = frozenset(columns)
            quoted_sort = self._quoted_approved_column(sort_column, approved)
            order = f" ORDER BY {quoted_sort} {'DESC' if descending else 'ASC'}"
        elif "ordinal" in columns:
            order = " ORDER BY ordinal"
        cursor = self._connection.execute(
            f"SELECT * FROM {target_sql}{order} LIMIT ? OFFSET ?",
            [limit, offset],
        )
        names = [item[0] for item in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    def query_relation(
        self,
        relation: str,
        *,
        offset: int = 0,
        limit: int = 500,
        sort_column: str | None = None,
        descending: bool = False,
    ) -> list[dict[str, Any]]:
        if offset < 0 or not 1 <= limit <= 5000:
            raise ValueError("bounded relation pagination required")
        with self._lock:
            registry = self._lookup_registry(relation)
            if registry is None:
                raise KeyError("unknown analytical relation")
            mode = registry.get("storage_mode")
            if mode == _STORAGE_MODE_TABLE:
                return self._query_sql_locked(
                    self._quoted(relation),
                    offset=offset,
                    limit=limit,
                    sort_column=sort_column,
                    descending=descending,
                )
        table = self._load_relation_table(relation, registry)
        probe = "_bms_arrow_probe"
        with self._lock:
            self._connection.register(probe, table)
            try:
                return self._query_sql_locked(
                    probe,
                    offset=offset,
                    limit=limit,
                    sort_column=sort_column,
                    descending=descending,
                )
            finally:
                self._connection.unregister(probe)

    def _profile_sql_locked(
        self,
        target_sql: str,
        *,
        columns: list[Mapping[str, Any]],
        max_rows: int,
        max_top_values: int,
        max_output_cells: int,
        timeout_seconds: int,
        memory_bytes: int,
    ) -> dict[str, Any]:
        described = {
            str(row[0]): str(row[1]).upper()
            for row in self._connection.sql(f"DESCRIBE {target_sql}").fetchall()
        }
        requested = [str(column["source_name"]) for column in columns]
        if len(set(requested)) != len(requested) or any(
            name not in described for name in requested
        ):
            raise ValueError("profile columns do not match registered relation schema")
        approved_columns = frozenset(described)
        estimated_output_cells = len(columns) * (7 + 2 * max_top_values)
        if estimated_output_cells > max_output_cells:
            raise ValueError("profile exceeds configured output limit")

        prev_row = self._connection.execute(
            "SELECT value FROM duckdb_settings() WHERE name = 'memory_limit'"
        ).fetchone()
        previous_memory_limit = (
            str(prev_row[0])
            if prev_row is not None and prev_row[0] is not None
            else None
        )
        self._connection.execute(f"SET memory_limit='{int(memory_bytes)}B'")
        try:
            deadline = time.monotonic() + timeout_seconds

            def execute(sql: str, parameters: list[Any] | None = None) -> Any:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("profile exceeded configured time limit")
                timer = threading.Timer(remaining, self._connection.interrupt)
                timer.daemon = True
                timer.start()
                try:
                    return self._connection.execute(sql, parameters or []).fetchall()
                except duckdb.InterruptException as exc:
                    raise TimeoutError(
                        "profile exceeded configured time limit"
                    ) from exc
                finally:
                    timer.cancel()

            row_count = int(execute(f"SELECT count(*) FROM {target_sql}")[0][0])
            if row_count > max_rows:
                raise ValueError("profile exceeds configured row limit")
            profile_columns: list[dict[str, Any]] = []
            numeric_prefixes = (
                "TINYINT",
                "SMALLINT",
                "INTEGER",
                "BIGINT",
                "HUGEINT",
                "UTINYINT",
                "USMALLINT",
                "UINTEGER",
                "UBIGINT",
                "FLOAT",
                "DOUBLE",
                "DECIMAL",
            )
            for column in columns:
                name = str(column["source_name"])
                quoted = self._quoted_approved_column(name, approved_columns)
                missing, distinct = execute(
                    f"SELECT count(*) FILTER (WHERE {quoted} IS NULL), "
                    f"count(DISTINCT {quoted}) FROM {target_sql}"
                )[0]
                item: dict[str, Any] = {
                    "column_id": str(column["column_id"]),
                    "name": name,
                    "physical_type": str(column["physical_type"]),
                    "missing_count": int(missing),
                    "distinct_count": int(distinct),
                }
                if described[name].startswith(numeric_prefixes):
                    minimum, maximum, mean, stddev = execute(
                        f"SELECT min({quoted}),max({quoted}),avg({quoted}),"
                        f"stddev_samp({quoted}) FROM {target_sql}"
                    )[0]
                    item["summary"] = (
                        {}
                        if minimum is None
                        else {
                            "min": float(minimum),
                            "max": float(maximum),
                            "mean": float(mean),
                            "stddev": float(stddev) if stddev is not None else None,
                        }
                    )
                else:
                    top = execute(
                        f"SELECT CAST({quoted} AS VARCHAR),count(*) AS frequency "
                        f"FROM {target_sql} WHERE {quoted} IS NOT NULL "
                        f"GROUP BY {quoted} ORDER BY frequency DESC,1 ASC LIMIT ?",
                        [max_top_values],
                    )
                    item["top_values"] = [
                        {"value": value, "count": int(count)} for value, count in top
                    ]
                profile_columns.append(item)
            return {"row_count": row_count, "columns": profile_columns}
        finally:
            if (
                previous_memory_limit is None
                or previous_memory_limit == self._default_memory_limit
            ):
                self._connection.execute("RESET memory_limit")
            else:
                escaped = previous_memory_limit.replace("'", "''")
                self._connection.execute(f"SET memory_limit='{escaped}'")

    def profile_relation(
        self,
        relation: str,
        *,
        columns: list[Mapping[str, Any]],
        max_rows: int,
        max_columns: int,
        max_top_values: int,
        max_output_cells: int,
        timeout_seconds: int,
        memory_bytes: int,
    ) -> dict[str, Any]:
        """Return bounded aggregate-only profile data for a registered relation."""
        if (
            min(
                max_rows,
                max_columns,
                max_top_values,
                max_output_cells,
                timeout_seconds,
                memory_bytes,
            )
            <= 0
        ):
            raise ValueError("profile limits must be positive")
        if len(columns) > max_columns:
            raise ValueError("profile exceeds configured column limit")
        with self._lock:
            registry = self._lookup_registry(relation)
            if registry is None:
                raise KeyError("unknown analytical relation")
            mode = registry.get("storage_mode")
            if mode == _STORAGE_MODE_TABLE:
                return self._profile_sql_locked(
                    self._quoted(relation),
                    columns=columns,
                    max_rows=max_rows,
                    max_top_values=max_top_values,
                    max_output_cells=max_output_cells,
                    timeout_seconds=timeout_seconds,
                    memory_bytes=memory_bytes,
                )
        table = self._load_relation_table(relation, registry)
        probe = "_bms_arrow_probe"
        with self._lock:
            self._connection.register(probe, table)
            try:
                return self._profile_sql_locked(
                    probe,
                    columns=columns,
                    max_rows=max_rows,
                    max_top_values=max_top_values,
                    max_output_cells=max_output_cells,
                    timeout_seconds=timeout_seconds,
                    memory_bytes=memory_bytes,
                )
            finally:
                self._connection.unregister(probe)

    def quarantine_dataset(
        self, dataset_version_id: str, *, relation: str | None = None
    ) -> bool:
        """Remove an unpublished dataset relation and its registry receipt atomically."""
        with self._lock:
            row = self._connection.execute(
                "SELECT relation_name FROM bms_dataset_registry WHERE dataset_version_id=?",
                [dataset_version_id],
            ).fetchone()
            if row is None:
                return False
            registered_relation = str(row[0])
            if relation is not None and relation != registered_relation:
                raise ValueError("dataset quarantine relation identity mismatch")
            self._connection.sql("BEGIN TRANSACTION")
            try:
                self._connection.sql(f"DROP TABLE {self._quoted(registered_relation)}")
                self._connection.execute(
                    "DELETE FROM bms_dataset_registry WHERE dataset_version_id=?",
                    [dataset_version_id],
                )
                self._connection.sql("COMMIT")
            except Exception:
                self._connection.sql("ROLLBACK")
                raise
            return True

    @staticmethod
    def _compare_receipt(
        registry: Mapping[str, Any],
        actual: Mapping[str, Any],
        *,
        expected_rows: int,
    ) -> dict[str, Any]:
        mismatches: list[str] = []
        if (
            registry["row_count"] != expected_rows
            or actual["row_count"] != expected_rows
        ):
            mismatches.append("row_count")
        expected_columns = registry.get("column_count")
        if expected_columns is not None and actual["column_count"] != expected_columns:
            mismatches.append("column_count")
        for field in ("schema_fingerprint", "content_fingerprint"):
            if not registry.get(field):
                mismatches.append(f"{field}_receipt")
            elif actual[field] != registry[field]:
                mismatches.append(field)
        return {
            **registry,
            **{f"actual_{key}": value for key, value in actual.items()},
            "ok": not mismatches,
            "mismatches": mismatches,
        }

    def verify_relation(self, relation: str, *, expected_rows: int) -> dict[str, Any]:
        with self._lock:
            registry = self._lookup_registry(relation)
            if registry is None:
                return {
                    "ok": False,
                    "reason": "not_registered",
                    "mismatches": ["registry"],
                }
            mode = registry.get("storage_mode")
            if mode == _STORAGE_MODE_TABLE:
                try:
                    actual = self._relation_fingerprints(relation)
                except (duckdb.Error, RuntimeError):
                    return {
                        **registry,
                        "ok": False,
                        "reason": "relation_unavailable",
                        "mismatches": ["relation"],
                    }
                return self._compare_receipt(
                    registry, actual, expected_rows=expected_rows
                )
        try:
            table = self._load_relation_table(relation, registry)
            with self._lock:
                actual = self._table_fingerprints(table)
                sha256 = registry.get("parquet_sha256")
                if isinstance(sha256, str) and sha256:
                    self._verified_parquet_fingerprints[sha256] = dict(actual)
        except (duckdb.Error, pa.ArrowException, RuntimeError, ValueError, OSError):
            sha256 = registry.get("parquet_sha256")
            if isinstance(sha256, str) and sha256:
                with self._lock:
                    self._verified_parquet_fingerprints.pop(sha256, None)
            return {
                **registry,
                "ok": False,
                "reason": "relation_unavailable",
                "mismatches": ["relation"],
            }
        return self._compare_receipt(registry, actual, expected_rows=expected_rows)

    @contextmanager
    def completion_guard(self) -> Any:
        """Hold the analytical writer boundary through metadata terminal CAS."""
        with self._lock:
            yield

    def readiness_status(self, *, lock_timeout: float = 1.0) -> dict[str, Any]:
        acquired = self._lock.acquire(timeout=lock_timeout)
        if not acquired:
            return {
                "ok": False,
                "reason": "lock_timeout",
                "schema_version": SCHEMA_VERSION,
            }
        try:
            probe = int(self._connection.sql("SELECT 1").fetchone()[0])
            version_rows = self._connection.sql(
                "SELECT version FROM bms_schema_version ORDER BY version"
            ).fetchall()
            required = {
                "bms_dataset_registry",
                "bms_run_input_registry",
                "bms_run_output_registry",
                "bms_schema_version",
            }
            tables = {
                str(row[0])
                for row in self._connection.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='main' AND table_name IN ('bms_dataset_registry','bms_run_input_registry','bms_run_output_registry','bms_schema_version')"
                ).fetchall()
            }
            return {
                "ok": probe == 1
                and version_rows == [(SCHEMA_VERSION,)]
                and required <= tables,
                "schema_version": SCHEMA_VERSION,
            }
        except (duckdb.Error, RuntimeError):
            return {
                "ok": False,
                "reason": "unavailable",
                "schema_version": SCHEMA_VERSION,
            }
        finally:
            self._lock.release()

    def integrity_status(self) -> dict[str, Any]:
        """Validate catalogs and every registered relation receipt."""
        with self._lock:
            probe = int(self._connection.sql("SELECT 1").fetchone()[0])
            version_rows = self._connection.sql(
                "SELECT version FROM bms_schema_version ORDER BY version"
            ).fetchall()
            required = {
                "bms_dataset_registry",
                "bms_run_input_registry",
                "bms_run_output_registry",
                "bms_schema_version",
            }
            tables = {
                str(row[0])
                for row in self._connection.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema='main'"
                ).fetchall()
            }
            catalog_ok = probe == 1 and version_rows == [(1,)] and required <= tables
            checks_by_relation: dict[str, dict[str, Any]] = {}
            artifact_entries: list[dict[str, Any]] = []
            cached_digests: set[str] = set()
            if required <= tables:
                dataset_rows = self._connection.execute(
                    """SELECT dataset_version_id,workspace_id,relation_name,row_count,
                              column_count,schema_fingerprint,content_fingerprint,
                              parquet_sha256
                       FROM bms_dataset_registry ORDER BY relation_name"""
                ).fetchall()
                for row in dataset_rows:
                    relation = str(row[2])
                    checks_by_relation[relation] = self.verify_relation(
                        relation, expected_rows=int(row[3])
                    )
                input_rows = self._connection.execute(
                    """SELECT run_id,logical_role,relation_name,item_count,
                              schema_fingerprint,content_fingerprint,
                              source_dataset_version_id,parquet_sha256,storage_mode
                       FROM bms_run_input_registry ORDER BY relation_name"""
                ).fetchall()
                for row in input_rows:
                    entry: dict[str, Any] = {
                        "registry_type": "run_input",
                        "run_id": str(row[0]),
                        "logical_role": str(row[1]),
                        "relation_name": str(row[2]),
                        "row_count": int(row[3]),
                        "schema_fingerprint": row[4],
                        "content_fingerprint": row[5],
                        "source_dataset_version_id": row[6],
                        "parquet_sha256": row[7],
                        "storage_mode": row[8],
                    }
                    if entry["storage_mode"] == _STORAGE_MODE_TABLE:
                        checks_by_relation[entry["relation_name"]] = (
                            self.verify_relation(
                                entry["relation_name"],
                                expected_rows=entry["row_count"],
                            )
                        )
                    else:
                        artifact_entries.append(entry)
                output_rows = self._connection.execute(
                    """SELECT run_id,output_name,output_type,relation_name,
                              parquet_sha256,item_count,schema_fingerprint,
                              content_fingerprint,storage_mode
                       FROM bms_run_output_registry ORDER BY relation_name"""
                ).fetchall()
                for row in output_rows:
                    entry = {
                        "registry_type": "run_output",
                        "run_id": str(row[0]),
                        "output_name": str(row[1]),
                        "output_type": str(row[2]),
                        "relation_name": str(row[3]),
                        "parquet_sha256": row[4],
                        "row_count": int(row[5]),
                        "schema_fingerprint": row[6],
                        "content_fingerprint": row[7],
                        "storage_mode": row[8],
                    }
                    if entry["storage_mode"] == _STORAGE_MODE_TABLE:
                        checks_by_relation[entry["relation_name"]] = (
                            self.verify_relation(
                                entry["relation_name"],
                                expected_rows=entry["row_count"],
                            )
                        )
                    else:
                        artifact_entries.append(entry)
                cached_digests = set(self._verified_parquet_fingerprints)

        if artifact_entries:
            unique_digests: set[str] = set()
            for entry in artifact_entries:
                sha = entry.get("parquet_sha256")
                if (
                    entry.get("storage_mode") == _STORAGE_MODE_PARQUET
                    and isinstance(sha, str)
                    and sha
                ):
                    unique_digests.add(sha)
            failed_digests: set[str] = set()
            decoded_misses: dict[str, pa.Table] = {}
            if self._artifact_store is None:
                failed_digests.update(unique_digests)
            else:
                for sha in sorted(unique_digests):
                    try:
                        payload = self._artifact_store.read_verified_digest(sha)
                        if sha not in cached_digests:
                            decoded_misses[sha] = pq.read_table(
                                pa.BufferReader(payload)
                            )
                    except (pa.ArrowException, RuntimeError, ValueError, OSError):
                        failed_digests.add(sha)
            with self._lock:
                for sha in failed_digests:
                    self._verified_parquet_fingerprints.pop(sha, None)
                for sha, table in decoded_misses.items():
                    try:
                        self._verified_parquet_fingerprints[sha] = (
                            self._table_fingerprints(table)
                        )
                    except (duckdb.Error, pa.ArrowException, RuntimeError, ValueError):
                        failed_digests.add(sha)
                        self._verified_parquet_fingerprints.pop(sha, None)
                for entry in artifact_entries:
                    relation = str(entry["relation_name"])
                    sha = entry.get("parquet_sha256")
                    if (
                        entry.get("storage_mode") != _STORAGE_MODE_PARQUET
                        or not isinstance(sha, str)
                        or not sha
                        or sha in failed_digests
                        or sha not in self._verified_parquet_fingerprints
                    ):
                        checks_by_relation[relation] = {
                            **entry,
                            "ok": False,
                            "reason": "relation_unavailable",
                            "mismatches": ["relation"],
                        }
                    else:
                        actual = self._verified_parquet_fingerprints[sha]
                        checks_by_relation[relation] = self._compare_receipt(
                            entry, actual, expected_rows=int(entry["row_count"])
                        )

        checks = [
            checks_by_relation[relation] for relation in sorted(checks_by_relation)
        ]
        issues = [check for check in checks if not check["ok"]]
        return {
            "ok": catalog_ok and not issues,
            "schema_version": 1,
            "relations_checked": len(checks),
            "issues": issues,
        }

    def export_relation_parquet(self, relation: str) -> bytes:
        with self._lock:
            registry = self._lookup_registry(relation)
            if registry is None:
                raise KeyError("unknown analytical relation")
            if registry.get("storage_mode") == _STORAGE_MODE_TABLE:
                table = self._live_relation_table(relation)
                return self._portable_parquet_bytes(table)
        raw_table = self._load_relation_table(relation, registry)
        with self._lock:
            table = self._normalize_arrow_locked(raw_table)
        return self._portable_parquet_bytes(table)

    def _validate_portable_descriptor(
        self, descriptor: Mapping[str, Any]
    ) -> tuple[str, str, set[str]]:
        required = {
            "registry_type",
            "relation_name",
            "row_count",
            "schema_fingerprint",
            "content_fingerprint",
        }
        registry_type = descriptor.get("registry_type")
        extras = {
            "dataset": {
                "dataset_version_id",
                "workspace_id",
                "column_count",
                "parquet_sha256",
            },
            "run_input": {"run_id", "logical_role", "source_dataset_version_id"},
            "run_output": {"run_id", "output_name", "output_type", "parquet_sha256"},
        }
        if (
            registry_type not in extras
            or set(descriptor) != required | extras[registry_type]
        ):
            raise ValueError("portable bundle relation receipt schema is invalid")
        relation = str(descriptor["relation_name"])
        expected_relation = {
            "dataset": self._relation("ds", str(descriptor.get("dataset_version_id"))),
            "run_input": self._relation(
                "ri", str(descriptor.get("run_id")), str(descriptor.get("logical_role"))
            ),
            "run_output": self._relation(
                "ro", str(descriptor.get("run_id")), str(descriptor.get("output_name"))
            ),
        }[str(registry_type)]
        if relation != expected_relation:
            raise ValueError("portable bundle relation identity conflicts")
        return str(registry_type), relation, required | extras[str(registry_type)]

    @staticmethod
    def _decode_portable_parquet(
        payload: bytes, *, max_relation_bytes: int
    ) -> pa.Table:
        try:
            table = pq.read_table(pa.BufferReader(payload))
        except Exception as exc:
            raise ValueError(
                "portable bundle relation is not readable Parquet"
            ) from exc
        if table.nbytes > max_relation_bytes:
            raise ValueError("portable bundle relation exceeds decompressed limit")
        return table

    @staticmethod
    def _assert_portable_fingerprints(
        descriptor: Mapping[str, Any],
        actual: Mapping[str, Any],
        *,
        registry_type: str,
    ) -> None:
        for field in ("row_count", "schema_fingerprint", "content_fingerprint"):
            if actual[field] != descriptor[field]:
                raise ValueError(
                    "portable bundle relation receipt contradicts its data"
                )
        if (
            registry_type == "dataset"
            and actual["column_count"] != descriptor["column_count"]
        ):
            raise ValueError("portable bundle relation receipt contradicts its schema")

    def import_portable_relations(
        self,
        relations: Sequence[tuple[Mapping[str, Any], bytes]],
        *,
        max_relation_bytes: int,
        validate_only: bool = False,
        artifact_sha256_by_relation: Mapping[str, str] | None = None,
    ) -> list[str]:
        """Validate or atomically publish a complete portable relation set."""
        seen_relations: set[str] = set()
        prepared: list[tuple[Mapping[str, Any], str, str, set[str], bytes]] = []
        for descriptor, payload in relations:
            registry_type, relation, fields = self._validate_portable_descriptor(
                descriptor
            )
            if relation in seen_relations:
                raise ValueError("portable bundle relation identity conflicts")
            seen_relations.add(relation)
            prepared.append((descriptor, registry_type, relation, fields, payload))

        if validate_only:
            imported: list[str] = []
            for descriptor, registry_type, relation, fields, payload in prepared:
                if self.relation_registered(relation):
                    existing = self.verify_relation(
                        relation, expected_rows=int(descriptor["row_count"])
                    )
                    compared = set(fields) - {"column_count"}
                    if not existing["ok"] or any(
                        existing.get(field) != descriptor[field] for field in compared
                    ):
                        raise ValueError("portable bundle relation identity conflicts")
                    if (
                        registry_type == "dataset"
                        and existing.get("column_count") != descriptor["column_count"]
                    ):
                        raise ValueError("portable bundle relation identity conflicts")
                    imported.append(relation)
                    continue
                table = self._decode_portable_parquet(
                    payload, max_relation_bytes=max_relation_bytes
                )
                actual = self._table_fingerprints(table)
                self._assert_portable_fingerprints(
                    descriptor, actual, registry_type=registry_type
                )
                imported.append(relation)
            return imported

        decoded_rows: list[
            tuple[
                Mapping[str, Any],
                str,
                str,
                pa.Table,
                str | None,
                pa.Table | None,
            ]
        ] = []
        for descriptor, registry_type, relation, _fields, payload in prepared:
            table = self._decode_portable_parquet(
                payload, max_relation_bytes=max_relation_bytes
            )
            resolved_sha: str | None = None
            artifact_table: pa.Table | None = None
            if registry_type in {"run_input", "run_output"}:
                if artifact_sha256_by_relation is not None:
                    resolved_sha = artifact_sha256_by_relation.get(relation)
                if resolved_sha is None:
                    raw_sha = descriptor.get("parquet_sha256")
                    resolved_sha = str(raw_sha) if raw_sha is not None else None
                if self._artifact_store is not None:
                    if resolved_sha is None:
                        raise ValueError(
                            "portable bundle relation is missing backing artifact digest"
                        )
                    try:
                        artifact_payload = self._artifact_store.read_verified_digest(
                            resolved_sha
                        )
                    except (RuntimeError, ValueError, OSError) as exc:
                        raise ValueError(
                            "portable bundle backing artifact failed verification"
                        ) from exc
                    artifact_table = self._decode_portable_parquet(
                        artifact_payload, max_relation_bytes=max_relation_bytes
                    )
            decoded_rows.append(
                (
                    descriptor,
                    registry_type,
                    relation,
                    table,
                    resolved_sha,
                    artifact_table,
                )
            )

        with self._lock:
            self._connection.sql("BEGIN TRANSACTION")
            imported = []
            cached_updates: dict[str, dict[str, Any]] = {}
            try:
                for (
                    descriptor,
                    registry_type,
                    relation,
                    table,
                    resolved_sha,
                    artifact_table,
                ) in decoded_rows:
                    if self._known_relation(relation):
                        raise ValueError("portable bundle relation identity conflicts")
                    if registry_type == "dataset":
                        self._materialize_arrow(relation, table)
                        actual = self._relation_fingerprints(relation)
                        self._assert_portable_fingerprints(
                            descriptor, actual, registry_type=registry_type
                        )
                        self._connection.execute(
                            "INSERT INTO bms_dataset_registry VALUES (?,?,?,?,?,?,?,?,?)",
                            [
                                descriptor["dataset_version_id"],
                                descriptor["workspace_id"],
                                relation,
                                descriptor["parquet_sha256"],
                                descriptor["row_count"],
                                descriptor["column_count"],
                                descriptor["schema_fingerprint"],
                                descriptor["content_fingerprint"],
                                utc_now(),
                            ],
                        )
                    elif self._artifact_store is not None:
                        assert resolved_sha is not None and artifact_table is not None
                        payload_actual = self._table_fingerprints(table)
                        self._assert_portable_fingerprints(
                            descriptor, payload_actual, registry_type=registry_type
                        )
                        actual = self._table_fingerprints(artifact_table)
                        self._assert_portable_fingerprints(
                            descriptor, actual, registry_type=registry_type
                        )
                        cached_updates[resolved_sha] = dict(actual)
                        if registry_type == "run_input":
                            self._connection.execute(
                                """INSERT INTO bms_run_input_registry
                                   (run_id,logical_role,relation_name,
                                    source_dataset_version_id,item_count,
                                    schema_fingerprint,content_fingerprint,
                                    parquet_sha256,storage_mode)
                                   VALUES (?,?,?,?,?,?,?,?,?)""",
                                [
                                    descriptor["run_id"],
                                    descriptor["logical_role"],
                                    relation,
                                    descriptor["source_dataset_version_id"],
                                    descriptor["row_count"],
                                    descriptor["schema_fingerprint"],
                                    descriptor["content_fingerprint"],
                                    resolved_sha,
                                    _STORAGE_MODE_PARQUET,
                                ],
                            )
                        else:
                            self._connection.execute(
                                """INSERT INTO bms_run_output_registry
                                   (run_id,output_name,output_type,relation_name,
                                    parquet_sha256,item_count,schema_fingerprint,
                                    content_fingerprint,storage_mode)
                                   VALUES (?,?,?,?,?,?,?,?,?)""",
                                [
                                    descriptor["run_id"],
                                    descriptor["output_name"],
                                    descriptor["output_type"],
                                    relation,
                                    resolved_sha,
                                    descriptor["row_count"],
                                    descriptor["schema_fingerprint"],
                                    descriptor["content_fingerprint"],
                                    _STORAGE_MODE_PARQUET,
                                ],
                            )
                    else:
                        self._materialize_arrow(relation, table)
                        actual = self._relation_fingerprints(relation)
                        self._assert_portable_fingerprints(
                            descriptor, actual, registry_type=registry_type
                        )
                        if registry_type == "run_input":
                            self._connection.execute(
                                """INSERT INTO bms_run_input_registry
                                   (run_id,logical_role,relation_name,
                                    source_dataset_version_id,item_count,
                                    schema_fingerprint,content_fingerprint,
                                    parquet_sha256,storage_mode)
                                   VALUES (?,?,?,?,?,?,?,?,?)""",
                                [
                                    descriptor["run_id"],
                                    descriptor["logical_role"],
                                    relation,
                                    descriptor["source_dataset_version_id"],
                                    descriptor["row_count"],
                                    descriptor["schema_fingerprint"],
                                    descriptor["content_fingerprint"],
                                    resolved_sha,
                                    _STORAGE_MODE_TABLE,
                                ],
                            )
                        else:
                            self._connection.execute(
                                """INSERT INTO bms_run_output_registry
                                   (run_id,output_name,output_type,relation_name,
                                    parquet_sha256,item_count,schema_fingerprint,
                                    content_fingerprint,storage_mode)
                                   VALUES (?,?,?,?,?,?,?,?,?)""",
                                [
                                    descriptor["run_id"],
                                    descriptor["output_name"],
                                    descriptor["output_type"],
                                    relation,
                                    descriptor["parquet_sha256"],
                                    descriptor["row_count"],
                                    descriptor["schema_fingerprint"],
                                    descriptor["content_fingerprint"],
                                    _STORAGE_MODE_TABLE,
                                ],
                            )
                    imported.append(relation)
                self._connection.sql("COMMIT")
                self._verified_parquet_fingerprints.update(cached_updates)
            except Exception:
                self._connection.sql("ROLLBACK")
                raise
            return imported

    def remove_portable_relations(self, relations: list[str]) -> None:
        """Compensate a relation set when later metadata publication fails."""
        with self._lock:
            self._connection.sql("BEGIN TRANSACTION")
            try:
                for relation in relations:
                    for registry in (
                        "bms_dataset_registry",
                        "bms_run_input_registry",
                        "bms_run_output_registry",
                    ):
                        self._connection.execute(
                            f"DELETE FROM {self._quoted(registry)} WHERE relation_name=?",
                            [relation],
                        )
                    self._connection.sql(
                        f"DROP TABLE IF EXISTS {self._quoted(relation)}"
                    )
                self._connection.sql("COMMIT")
            except Exception:
                self._connection.sql("ROLLBACK")
                raise

    def registry_status(self) -> dict[str, int]:
        with self._lock:
            return {
                "datasets": int(
                    self._connection.sql(
                        "SELECT count(*) FROM bms_dataset_registry"
                    ).fetchone()[0]
                ),
                "run_inputs": int(
                    self._connection.sql(
                        "SELECT count(*) FROM bms_run_input_registry"
                    ).fetchone()[0]
                ),
                "run_outputs": int(
                    self._connection.sql(
                        "SELECT count(*) FROM bms_run_output_registry"
                    ).fetchone()[0]
                ),
                "schema_version": 1,
            }

    def registered_relations(self) -> list[str]:
        with self._lock:
            rows = self._connection.execute(
                """SELECT relation_name FROM bms_dataset_registry
                   UNION ALL SELECT relation_name FROM bms_run_input_registry
                   UNION ALL SELECT relation_name FROM bms_run_output_registry
                   ORDER BY relation_name"""
            ).fetchall()
            return [str(row[0]) for row in rows]

    def checkpoint_copy(self, destination: str | Path) -> Path:
        target = Path(destination).resolve()
        if target.exists():
            raise FileExistsError(target)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._lock:
            self._connection.execute("CHECKPOINT")
            shutil.copyfile(self.path, target)
        verification = duckdb.connect(str(target), read_only=True)
        try:
            verification.sql("SELECT count(*) FROM bms_schema_version").fetchone()
        finally:
            verification.close()
        return target

    def close(self) -> None:
        with self._lock:
            self._connection.close()
