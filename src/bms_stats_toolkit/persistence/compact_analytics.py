"""Offline compaction CLI migrating DuckDB run relations to Parquet-artifact backing."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
from typing import Any, Sequence
import uuid

import pyarrow as pa
import pyarrow.parquet as pq

from bms_stats_toolkit.config import reject_symlink_components
from bms_stats_toolkit.persistence.analytics import AnalyticsStore, SCHEMA_VERSION
from bms_stats_toolkit.persistence.artifacts import ArtifactStore


def _unlink_if_exists(path: Path) -> None:
    if os.path.lexists(path):
        reject_symlink_components(path, label="compaction cleanup path")
        path.unlink()


def _fsync_directory(directory: Path) -> None:
    dir_fd = os.open(
        directory,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
    )
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def compact_analytics_store(
    state_root: Path, *, dry_run: bool = False
) -> dict[str, Any]:
    """Rebuild stats-analytics.duckdb with all ri_*/ro_* rows backed by verified Parquet artifacts."""
    root = reject_symlink_components(Path(state_root), label="state root")
    if not root.is_dir():
        raise FileNotFoundError(f"state root is not a directory: {root}")
    live_path = reject_symlink_components(
        root / "stats-analytics.duckdb", label="DuckDB path"
    )
    live_wal = reject_symlink_components(
        root / "stats-analytics.duckdb.wal", label="DuckDB WAL path"
    )
    sqlite_path = reject_symlink_components(
        root / "stats-metadata.sqlite3", label="SQLite path"
    )
    artifacts_root = reject_symlink_components(
        root / "artifacts", label="artifact root"
    )
    if not live_path.is_file():
        raise FileNotFoundError(f"missing analytical store: {live_path}")
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"missing metadata store: {sqlite_path}")
    if not artifacts_root.is_dir():
        raise FileNotFoundError(f"missing artifact store: {artifacts_root}")

    tmp_dir = reject_symlink_components(root / ".tmp", label="compaction temp dir")
    tmp_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    reject_symlink_components(tmp_dir, label="compaction temp dir")

    token = uuid.uuid4().hex
    source_copy = reject_symlink_components(
        tmp_dir / f"compact-source-{token}.duckdb", label="compaction source copy"
    )
    source_copy_wal = reject_symlink_components(
        tmp_dir / f"compact-source-{token}.duckdb.wal",
        label="compaction source WAL copy",
    )
    new_path = reject_symlink_components(
        root / ".stats-analytics.duckdb.new", label="compacted DuckDB path"
    )
    new_wal = reject_symlink_components(
        root / ".stats-analytics.duckdb.new.wal", label="compacted DuckDB WAL path"
    )

    source_size_bytes = live_path.stat().st_size
    source_wal_bytes = live_wal.stat().st_size if live_wal.is_file() else 0

    _unlink_if_exists(new_path)
    _unlink_if_exists(new_wal)

    artifacts: ArtifactStore | None = None
    sqlite_conn: sqlite3.Connection | None = None
    source_store: AnalyticsStore | None = None
    new_store: AnalyticsStore | None = None
    verified_store: AnalyticsStore | None = None
    swapped = False

    try:
        shutil.copyfile(live_path, source_copy)
        os.chmod(source_copy, 0o600)
        if live_wal.is_file():
            shutil.copyfile(live_wal, source_copy_wal)
            os.chmod(source_copy_wal, 0o600)

        artifacts = ArtifactStore(artifacts_root)
        sqlite_conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
        sqlite_conn.row_factory = sqlite3.Row

        sqlite_inputs: dict[tuple[str, str], dict[str, Any]] = {}
        for row in sqlite_conn.execute(
            """SELECT ri.run_id, ri.logical_role, ri.duckdb_relation_key,
                      COALESCE(ri.row_locator_sha256, a.sha256) AS parquet_sha256,
                      ri.item_count, ri.schema_fingerprint, ri.content_fingerprint
               FROM run_inputs ri
               LEFT JOIN artifacts a ON a.artifact_id = ri.row_locator_artifact_id"""
        ).fetchall():
            sqlite_inputs[(str(row["run_id"]), str(row["logical_role"]))] = dict(row)

        sqlite_outputs: dict[tuple[str, str], dict[str, Any]] = {}
        for row in sqlite_conn.execute(
            """SELECT ro.run_id, ro.output_name, ro.duckdb_relation_key,
                      COALESCE(ro.sha256, a.sha256) AS parquet_sha256,
                      ro.item_count, ro.schema_fingerprint, ro.content_fingerprint
               FROM run_outputs ro
               LEFT JOIN artifacts a ON a.artifact_id = ro.artifact_id
               WHERE ro.duckdb_relation_key IS NOT NULL"""
        ).fetchall():
            sqlite_outputs[(str(row["run_id"]), str(row["output_name"]))] = dict(row)

        source_store = AnalyticsStore(source_copy, artifact_store=artifacts)
        source_counts = source_store.registry_status()
        schema_rows = source_store._connection.execute(
            "SELECT version, applied_at FROM bms_schema_version ORDER BY version"
        ).fetchall()
        if [int(r[0]) for r in schema_rows] != [SCHEMA_VERSION]:
            raise RuntimeError("unexpected analytical schema version in source store")

        dataset_rows = source_store._connection.execute(
            """SELECT dataset_version_id, workspace_id, relation_name,
                      parquet_sha256, row_count, column_count,
                      schema_fingerprint, content_fingerprint, registered_at
               FROM bms_dataset_registry ORDER BY dataset_version_id"""
        ).fetchall()
        run_input_rows = source_store._connection.execute(
            """SELECT run_id, logical_role, relation_name,
                      source_dataset_version_id, item_count,
                      schema_fingerprint, content_fingerprint, parquet_sha256
               FROM bms_run_input_registry ORDER BY run_id, logical_role"""
        ).fetchall()
        run_output_rows = source_store._connection.execute(
            """SELECT run_id, output_name, output_type, relation_name,
                      parquet_sha256, item_count, schema_fingerprint,
                      content_fingerprint
               FROM bms_run_output_registry ORDER BY run_id, output_name"""
        ).fetchall()

        new_store = AnalyticsStore(new_path, artifact_store=artifacts)
        os.chmod(new_path, 0o600, follow_symlinks=False)

        new_store._connection.sql("BEGIN TRANSACTION")
        try:
            new_store._connection.execute("DELETE FROM bms_schema_version")
            for version, applied_at in schema_rows:
                new_store._connection.execute(
                    "INSERT INTO bms_schema_version VALUES (?, ?)",
                    [int(version), str(applied_at)],
                )

            for row in dataset_rows:
                relation = str(row[2])
                ds_table = source_store._live_relation_table(relation)
                new_store._materialize_arrow(relation, ds_table)
                actual = new_store._relation_fingerprints(relation)
                if (
                    actual["row_count"] != int(row[4])
                    or actual["column_count"] != int(row[5])
                    or actual["schema_fingerprint"] != str(row[6])
                    or actual["content_fingerprint"] != str(row[7])
                ):
                    raise RuntimeError(
                        f"dataset relation fingerprint mismatch during compaction: {relation}"
                    )
                new_store._connection.execute(
                    "INSERT INTO bms_dataset_registry VALUES (?,?,?,?,?,?,?,?,?)",
                    list(row),
                )

            verified_fp: dict[str, dict[str, Any]] = {}

            def verify_digest_fingerprints(sha: str) -> dict[str, Any]:
                cached = verified_fp.get(sha)
                if cached is not None:
                    return cached
                assert artifacts is not None and new_store is not None
                payload = artifacts.read_verified_digest(sha)
                try:
                    pq_table = pq.read_table(pa.BufferReader(payload))
                except Exception as exc:
                    raise RuntimeError(
                        f"parquet artifact unreadable during compaction: {sha}"
                    ) from exc
                fp = new_store._table_fingerprints(pq_table)
                verified_fp[sha] = fp
                return fp

            for row in run_input_rows:
                (
                    run_id,
                    logical_role,
                    relation,
                    source_dataset_version_id,
                    item_count,
                    schema_fingerprint,
                    content_fingerprint,
                    duckdb_sha,
                ) = row
                key = (str(run_id), str(logical_role))
                meta = sqlite_inputs.get(key)
                sqlite_sha = meta.get("parquet_sha256") if meta is not None else None
                if meta is not None and str(meta["duckdb_relation_key"]) != str(
                    relation
                ):
                    raise RuntimeError(f"SQLite run_inputs relation mismatch for {key}")
                if (
                    duckdb_sha is not None
                    and sqlite_sha is not None
                    and str(duckdb_sha) != str(sqlite_sha)
                ):
                    raise RuntimeError(
                        f"conflicting parquet_sha256 for run_input {relation}"
                    )
                resolved_sha = sqlite_sha if sqlite_sha is not None else duckdb_sha
                if not isinstance(resolved_sha, str) or not resolved_sha:
                    raise RuntimeError(
                        f"missing parquet_sha256 for run_input {relation}"
                    )
                actual = verify_digest_fingerprints(resolved_sha)
                if (
                    actual["row_count"] != int(item_count)
                    or actual["schema_fingerprint"] != str(schema_fingerprint)
                    or actual["content_fingerprint"] != str(content_fingerprint)
                ):
                    raise RuntimeError(
                        f"run_input fingerprint mismatch during compaction: {relation}"
                    )
                if meta is not None:
                    if int(meta["item_count"]) != int(item_count):
                        raise RuntimeError(
                            f"SQLite run_inputs item_count mismatch for {relation}"
                        )
                    if str(meta["content_fingerprint"]) != str(content_fingerprint):
                        raise RuntimeError(
                            f"SQLite run_inputs content_fingerprint mismatch for {relation}"
                        )
                    if meta.get("schema_fingerprint") is not None and str(
                        meta["schema_fingerprint"]
                    ) != str(schema_fingerprint):
                        raise RuntimeError(
                            f"SQLite run_inputs schema_fingerprint mismatch for {relation}"
                        )
                new_store._connection.execute(
                    """INSERT INTO bms_run_input_registry
                       (run_id,logical_role,relation_name,
                        source_dataset_version_id,item_count,
                        schema_fingerprint,content_fingerprint,
                        parquet_sha256,storage_mode)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    [
                        str(run_id),
                        str(logical_role),
                        str(relation),
                        source_dataset_version_id,
                        int(item_count),
                        str(schema_fingerprint),
                        str(content_fingerprint),
                        resolved_sha,
                        "parquet_artifact",
                    ],
                )

            for row in run_output_rows:
                (
                    run_id,
                    output_name,
                    output_type,
                    relation,
                    duckdb_sha,
                    item_count,
                    schema_fingerprint,
                    content_fingerprint,
                ) = row
                key = (str(run_id), str(output_name))
                meta = sqlite_outputs.get(key)
                sqlite_sha = meta.get("parquet_sha256") if meta is not None else None
                if meta is not None and str(meta["duckdb_relation_key"]) != str(
                    relation
                ):
                    raise RuntimeError(
                        f"SQLite run_outputs relation mismatch for {key}"
                    )
                if (
                    duckdb_sha is not None
                    and sqlite_sha is not None
                    and str(duckdb_sha) != str(sqlite_sha)
                ):
                    raise RuntimeError(
                        f"conflicting parquet_sha256 for run_output {relation}"
                    )
                resolved_sha = sqlite_sha if sqlite_sha is not None else duckdb_sha
                if not isinstance(resolved_sha, str) or not resolved_sha:
                    raise RuntimeError(
                        f"missing parquet_sha256 for run_output {relation}"
                    )
                actual = verify_digest_fingerprints(resolved_sha)
                if (
                    actual["row_count"] != int(item_count)
                    or actual["schema_fingerprint"] != str(schema_fingerprint)
                    or actual["content_fingerprint"] != str(content_fingerprint)
                ):
                    raise RuntimeError(
                        f"run_output fingerprint mismatch during compaction: {relation}"
                    )
                if meta is not None:
                    if int(meta["item_count"]) != int(item_count):
                        raise RuntimeError(
                            f"SQLite run_outputs item_count mismatch for {relation}"
                        )
                    if meta.get("schema_fingerprint") is not None and str(
                        meta["schema_fingerprint"]
                    ) != str(schema_fingerprint):
                        raise RuntimeError(
                            f"SQLite run_outputs schema_fingerprint mismatch for {relation}"
                        )
                    if meta.get("content_fingerprint") is not None and str(
                        meta["content_fingerprint"]
                    ) != str(content_fingerprint):
                        raise RuntimeError(
                            f"SQLite run_outputs content_fingerprint mismatch for {relation}"
                        )
                new_store._connection.execute(
                    """INSERT INTO bms_run_output_registry
                       (run_id,output_name,output_type,relation_name,
                        parquet_sha256,item_count,schema_fingerprint,
                        content_fingerprint,storage_mode)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    [
                        str(run_id),
                        str(output_name),
                        str(output_type),
                        str(relation),
                        resolved_sha,
                        int(item_count),
                        str(schema_fingerprint),
                        str(content_fingerprint),
                        "parquet_artifact",
                    ],
                )

            new_store._connection.sql("COMMIT")
        except Exception:
            new_store._connection.sql("ROLLBACK")
            raise

        new_store._connection.execute("CHECKPOINT")
        new_store.close()
        new_store = None

        verified_store = AnalyticsStore(new_path, artifact_store=artifacts)
        new_counts = verified_store.registry_status()
        if new_counts != source_counts:
            raise RuntimeError(
                f"compacted registry counts {new_counts} != source counts {source_counts}"
            )
        integrity = verified_store.integrity_status()
        if not integrity["ok"] or integrity["issues"]:
            raise RuntimeError("compacted store failed integrity_status verification")
        base_table_count = int(
            verified_store._connection.execute(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema='main' AND table_type='BASE TABLE'"
            ).fetchone()[0]
        )
        expected_base_tables = 4 + new_counts["datasets"]
        if base_table_count != expected_base_tables:
            raise RuntimeError(
                f"compacted BASE TABLE count {base_table_count} != expected {expected_base_tables}"
            )
        non_artifact_rows = int(
            verified_store._connection.execute(
                "SELECT count(*) FROM bms_run_input_registry "
                "WHERE storage_mode != 'parquet_artifact' OR parquet_sha256 IS NULL"
            ).fetchone()[0]
        ) + int(
            verified_store._connection.execute(
                "SELECT count(*) FROM bms_run_output_registry "
                "WHERE storage_mode != 'parquet_artifact' OR parquet_sha256 IS NULL"
            ).fetchone()[0]
        )
        if non_artifact_rows != 0:
            raise RuntimeError("compacted store retains non-parquet_artifact run rows")
        verified_store._connection.execute("CHECKPOINT")
        verified_store.close()
        verified_store = None
        _unlink_if_exists(new_wal)

        compacted_size_bytes = new_path.stat().st_size
        if not dry_run:
            _unlink_if_exists(live_wal)
            os.replace(new_path, live_path)
            os.chmod(live_path, 0o600, follow_symlinks=False)
            _fsync_directory(root)
            swapped = True

        return {
            "ok": True,
            "dry_run": dry_run,
            "state_root": str(root),
            "registry_counts": new_counts,
            "base_table_count": base_table_count,
            "expected_base_table_count": expected_base_tables,
            "migrated_run_inputs": new_counts["run_inputs"],
            "migrated_run_outputs": new_counts["run_outputs"],
            "unique_parquet_artifacts_verified": len(verified_fp),
            "source_size_bytes": source_size_bytes,
            "source_wal_bytes": source_wal_bytes,
            "compacted_size_bytes": compacted_size_bytes,
            "integrity_ok": bool(integrity["ok"]),
            "relations_checked": int(integrity["relations_checked"]),
        }
    finally:
        if verified_store is not None:
            verified_store.close()
        if new_store is not None:
            new_store.close()
        if source_store is not None:
            source_store.close()
        if sqlite_conn is not None:
            sqlite_conn.close()
        if artifacts is not None:
            artifacts.close()
        if not swapped:
            _unlink_if_exists(new_path)
        _unlink_if_exists(new_wal)
        _unlink_if_exists(source_copy)
        _unlink_if_exists(source_copy_wal)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compact stats-analytics.duckdb to Parquet-artifact-backed run relations."
    )
    parser.add_argument(
        "--state-root",
        type=Path,
        required=True,
        help="State root containing stats-analytics.duckdb, stats-metadata.sqlite3, and artifacts/",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Build and verify the compacted database without replacing the live file.",
    )
    args = parser.parse_args(argv)
    summary = compact_analytics_store(args.state_root, dry_run=args.dry_run)
    print(json.dumps(summary, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
