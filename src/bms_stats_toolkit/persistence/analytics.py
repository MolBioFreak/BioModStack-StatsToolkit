"""Dedicated internal DuckDB analytical relation plane."""

from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import threading
from typing import Any

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from bms_stats_toolkit.persistence.metadata import utc_now


class AnalyticsStore:
    """Owns generated relations; callers can only use registered opaque keys."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._lock = threading.RLock()
        self._connection = duckdb.connect(str(self.path))
        self._configure()
        self._initialize()

    def _configure(self) -> None:
        self._connection.sql("SET autoinstall_known_extensions=false")
        self._connection.sql("SET autoload_known_extensions=false")
        self._connection.sql("SET enable_external_access=false")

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
        if version != 1:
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
                   content_fingerprint VARCHAR NOT NULL,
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
                   PRIMARY KEY(run_id, output_name))
            """
        )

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

    def _materialize_arrow(self, relation: str, table: pa.Table) -> None:
        temporary = "bms_arrow_input"
        self._connection.register(temporary, table)
        try:
            self._connection.sql(
                f"CREATE TABLE {self._quoted(relation)} AS SELECT * FROM {temporary}"
            )
        finally:
            self._connection.unregister(temporary)

    def register_dataset(
        self,
        *,
        dataset_version_id: str,
        workspace_id: str,
        parquet_path: str | Path,
        parquet_sha256: str,
        schema_fingerprint: str,
    ) -> str:
        path = Path(parquet_path)
        if path.is_symlink() or not path.is_file():
            raise ValueError("trusted Parquet artifact must be a regular file")
        table = pq.read_table(path)
        relation = self._relation("ds", dataset_version_id)
        with self._lock:
            self._connection.sql("BEGIN TRANSACTION")
            try:
                self._materialize_arrow(relation, table)
                self._connection.execute(
                    """INSERT INTO bms_dataset_registry
                       VALUES (?,?,?,?,?,?,?,?)""",
                    [
                        dataset_version_id,
                        workspace_id,
                        relation,
                        parquet_sha256,
                        table.num_rows,
                        table.num_columns,
                        schema_fingerprint,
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
        values: list[Any],
        row_locators: list[str] | None = None,
        source_dataset_version_id: str | None = None,
    ) -> str:
        if row_locators is None:
            row_locators = [f"{run_id}:{role}:{index}" for index in range(len(values))]
        if len(row_locators) != len(values):
            raise ValueError("row locator count must equal value count")
        table = pa.table(
            {
                "run_id": [run_id] * len(values),
                "role": [role] * len(values),
                "ordinal": list(range(len(values))),
                "row_locator": row_locators,
                "value": values,
            }
        )
        relation = self._relation("ri", run_id, role)
        fingerprint = hashlib.sha256(
            table.to_pandas().to_json(orient="records", double_precision=15).encode()
        ).hexdigest()
        with self._lock:
            self._connection.sql("BEGIN TRANSACTION")
            try:
                self._materialize_arrow(relation, table)
                self._connection.execute(
                    "INSERT INTO bms_run_input_registry VALUES (?,?,?,?,?,?)",
                    [
                        run_id,
                        role,
                        relation,
                        source_dataset_version_id,
                        len(values),
                        fingerprint,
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
        table = (
            pa.Table.from_pandas(frame, preserve_index=False)
            if isinstance(frame, pd.DataFrame)
            else frame
        )
        relation = self._relation("ro", run_id, name)
        schema_fingerprint = hashlib.sha256(str(table.schema).encode()).hexdigest()
        with self._lock:
            self._connection.sql("BEGIN TRANSACTION")
            try:
                self._materialize_arrow(relation, table)
                self._connection.execute(
                    "INSERT INTO bms_run_output_registry VALUES (?,?,?,?,?,?,?)",
                    [
                        run_id,
                        name,
                        output_type,
                        relation,
                        parquet_sha256,
                        table.num_rows,
                        schema_fingerprint,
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
            if not self._known_relation(relation):
                raise KeyError("unknown analytical relation")
            columns = [
                item[0]
                for item in self._connection.sql(
                    f"DESCRIBE {self._quoted(relation)}"
                ).fetchall()
            ]
            if sort_column is not None and sort_column not in columns:
                raise ValueError("sort column is not in relation schema")
            order = ""
            if sort_column:
                order = f" ORDER BY {self._quoted(sort_column)} {'DESC' if descending else 'ASC'}"
            elif "ordinal" in columns:
                order = " ORDER BY ordinal"
            cursor = self._connection.execute(
                f"SELECT * FROM {self._quoted(relation)}{order} LIMIT ? OFFSET ?",
                [limit, offset],
            )
            names = [item[0] for item in cursor.description]
            return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    def verify_relation(self, relation: str, *, expected_rows: int) -> dict[str, Any]:
        with self._lock:
            if not self._known_relation(relation):
                return {"ok": False, "reason": "not_registered"}
            count = int(
                self._connection.sql(
                    f"SELECT count(*) FROM {self._quoted(relation)}"
                ).fetchone()[0]
            )
            return {"ok": count == expected_rows, "row_count": count}

    def export_relation_parquet(self, relation: str) -> bytes:
        if not self._known_relation(relation):
            raise KeyError("unknown analytical relation")
        table = self._connection.sql(
            f"SELECT * FROM {self._quoted(relation)}"
        ).to_arrow_table()
        sink = pa.BufferOutputStream()
        pq.write_table(table, sink)
        return sink.getvalue().to_pybytes()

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
