"""Offline compaction utility for oversized SQLite compact_summary_json rows."""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
from typing import Any, Sequence

from bms_stats_toolkit.config import reject_symlink_components
from bms_stats_toolkit.persistence.metadata import (
    MAX_COMPACT_SUMMARY_BYTES,
    canonical_json,
)

MAX_SCALAR_STRING_LEN = 256
SQLITE_FILENAME = "stats-metadata.sqlite3"


def _is_compact_scalar(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, str):
        return len(value) <= MAX_SCALAR_STRING_LEN
    return False


def _compact_summary_if_needed(raw: str, *, max_summary_bytes: int) -> str | None:
    """Return a compacted canonical JSON string if rewrite is needed, else None."""
    raw_bytes = len(raw.encode("utf-8"))
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return "{}"
    if not isinstance(parsed, dict):
        return "{}"
    has_non_scalar = any(not _is_compact_scalar(value) for value in parsed.values())
    if raw_bytes <= max_summary_bytes and not has_non_scalar:
        return None
    projected = {
        str(key): value for key, value in parsed.items() if _is_compact_scalar(value)
    }
    compacted = canonical_json(projected)
    if len(compacted.encode("utf-8")) > max_summary_bytes:
        bounded: dict[str, Any] = {}
        for key in sorted(projected):
            candidate = {**bounded, key: projected[key]}
            if len(canonical_json(candidate).encode("utf-8")) <= max_summary_bytes:
                bounded[key] = projected[key]
        compacted = canonical_json(bounded)
    return compacted


def _sqlite_storage_bytes(sqlite_path: Path) -> int:
    total = sqlite_path.stat().st_size
    wal_path = sqlite_path.with_name(sqlite_path.name + "-wal")
    if wal_path.exists():
        total += wal_path.stat().st_size
    return total


def _enforce_private_mode(path: Path) -> None:
    descriptor = os.open(
        path,
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
    )
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f"SQLite path is not a regular file: {path}")
        os.fchmod(descriptor, 0o600)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def compact_sqlite_summaries(
    state_root: Path | str,
    *,
    max_summary_bytes: int = MAX_COMPACT_SUMMARY_BYTES,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Compact oversized or non-scalar compact_summary_json rows offline."""
    if max_summary_bytes < 2:
        raise ValueError("max_summary_bytes must be at least 2")
    root = reject_symlink_components(state_root, label="state root")
    sqlite_path = reject_symlink_components(root / SQLITE_FILENAME, label="SQLite path")
    for suffix in ("-wal", "-shm"):
        reject_symlink_components(
            sqlite_path.with_name(sqlite_path.name + suffix),
            label=f"SQLite {suffix} path",
        )
    if not sqlite_path.exists():
        raise FileNotFoundError(sqlite_path)
    if not stat.S_ISREG(os.lstat(sqlite_path).st_mode):
        raise ValueError(f"SQLite path is not a regular file: {sqlite_path}")

    before_bytes = _sqlite_storage_bytes(sqlite_path)

    if dry_run:
        connection = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=5000")
            rows = connection.execute(
                "SELECT run_id, compact_summary_json FROM runs ORDER BY run_id"
            ).fetchall()
            rows_compacted = sum(
                1
                for row in rows
                if _compact_summary_if_needed(
                    str(row["compact_summary_json"]),
                    max_summary_bytes=max_summary_bytes,
                )
                is not None
            )
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise RuntimeError(f"SQLite integrity check failed: {integrity}")
            foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
            if foreign_keys:
                raise RuntimeError("SQLite foreign key check failed")
        finally:
            connection.close()
        return {
            "rows_scanned": len(rows),
            "rows_compacted": rows_compacted,
            "before_bytes": before_bytes,
            "after_bytes": before_bytes,
            "dry_run": True,
        }

    connection = sqlite3.connect(sqlite_path, timeout=5.0, isolation_level=None)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("BEGIN IMMEDIATE")
        try:
            rows = connection.execute(
                "SELECT run_id, compact_summary_json FROM runs ORDER BY run_id"
            ).fetchall()
            rewrites: list[tuple[str, str]] = []
            for row in rows:
                compacted = _compact_summary_if_needed(
                    str(row["compact_summary_json"]),
                    max_summary_bytes=max_summary_bytes,
                )
                if compacted is not None:
                    rewrites.append((compacted, str(row["run_id"])))
            if rewrites:
                connection.executemany(
                    "UPDATE runs SET compact_summary_json=? WHERE run_id=?",
                    rewrites,
                )
            connection.commit()
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise

        connection.execute("VACUUM")
        checkpoint = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if checkpoint is not None and int(checkpoint[0]) != 0:
            raise RuntimeError("SQLite WAL checkpoint could not complete exclusively")
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {integrity}")
        foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_keys:
            raise RuntimeError("SQLite foreign key check failed")
    finally:
        connection.close()

    _enforce_private_mode(sqlite_path)
    for suffix in ("-wal", "-shm"):
        sidecar = sqlite_path.with_name(sqlite_path.name + suffix)
        if sidecar.exists():
            _enforce_private_mode(sidecar)
    directory = os.open(
        sqlite_path.parent,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
    )
    try:
        os.fsync(directory)
    finally:
        os.close(directory)

    after_bytes = _sqlite_storage_bytes(sqlite_path)
    return {
        "rows_scanned": len(rows),
        "rows_compacted": len(rewrites),
        "before_bytes": before_bytes,
        "after_bytes": after_bytes,
        "dry_run": False,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compact oversized compact_summary_json rows in SQLite metadata."
    )
    parser.add_argument("--state-root", type=Path, required=True)
    parser.add_argument(
        "--max-summary-bytes",
        type=int,
        default=MAX_COMPACT_SUMMARY_BYTES,
    )
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    stats = compact_sqlite_summaries(
        arguments.state_root,
        max_summary_bytes=arguments.max_summary_bytes,
        dry_run=arguments.dry_run,
    )
    print(json.dumps(stats, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
