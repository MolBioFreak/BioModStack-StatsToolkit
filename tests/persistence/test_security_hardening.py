from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import stat

import pytest

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.persistence.metadata import MetadataStore


def make_store(path: Path) -> MetadataStore:
    return MetadataStore(path, application_version="test")


def test_live_wal_backup_captures_committed_rows_and_is_reopenable(
    tmp_path: Path,
) -> None:
    path = tmp_path / "state" / "metadata.sqlite3"
    store = make_store(path)
    writer = sqlite3.connect(path, isolation_level=None)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE wal_probe(value TEXT NOT NULL)")
    writer.execute("INSERT INTO wal_probe VALUES ('committed-in-wal')")

    backup = store.backup_to(tmp_path / "backups" / "metadata.sqlite3")

    writer.close()
    with sqlite3.connect(f"file:{backup}?mode=ro", uri=True) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert (
            restored.execute("SELECT value FROM wal_probe").fetchone()[0]
            == "committed-in-wal"
        )
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        store.backup_to(backup)


def test_store_rejects_symlink_components_and_creates_database_0600(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        make_store(linked / "metadata.sqlite3")

    path = tmp_path / "safe" / "metadata.sqlite3"
    make_store(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_settings_reject_unresolved_symlink_components_for_defaults_and_overrides(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        Settings.from_root(linked)
    with pytest.raises(ValueError, match="symlink"):
        Settings.from_root(tmp_path / "state", sqlite_path=linked / "db.sqlite3")


def test_exact_migration_ledger_rejects_unknown_missing_name_and_checksum(
    tmp_path: Path,
) -> None:
    path = tmp_path / "metadata.sqlite3"
    make_store(path)
    mutations = (
        "INSERT INTO schema_migrations VALUES (4,'hostile','" + "0" * 64 + "','x','x')",
        "DELETE FROM schema_migrations WHERE version=1",
        "UPDATE schema_migrations SET name='renamed' WHERE version=1",
        "UPDATE schema_migrations SET sha256='" + "0" * 64 + "' WHERE version=1",
    )
    for index, mutation in enumerate(mutations):
        copy = tmp_path / f"tampered-{index}.sqlite3"
        with sqlite3.connect(path) as source, sqlite3.connect(copy) as target:
            source.backup(target)
        with sqlite3.connect(copy) as connection:
            connection.execute(mutation)
        with pytest.raises(RuntimeError, match="migration ledger"):
            make_store(copy)


def test_idempotent_run_claim_is_atomic_across_independent_connections(
    tmp_path: Path,
) -> None:
    path = tmp_path / "metadata.sqlite3"
    first = make_store(path)
    second = make_store(path)

    def claim(store: MetadataStore) -> tuple[str, str]:
        disposition, run = store.create_idempotent_run(
            scope="runs:ws_default",
            key="same",
            workspace_id="ws_default",
            tool_id="inference.one_sample_t",
            tool_version="1.0.0",
            request_hash="a" * 64,
            actor="rest",
        )
        return disposition, str(run["run_id"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(claim, (first, second)))

    assert {item[0] for item in outcomes} == {"claimed", "replay"}
    assert len({item[1] for item in outcomes}) == 1
    assert len(first.list_runs()) == 1
    conflict, existing = second.create_idempotent_run(
        scope="runs:ws_default",
        key="same",
        workspace_id="ws_default",
        tool_id="inference.one_sample_t",
        tool_version="1.0.0",
        request_hash="b" * 64,
        actor="rest",
    )
    assert conflict == "conflict"
    assert existing["run_id"] == outcomes[0][1]
    assert len(first.list_runs()) == 1


def test_generic_transition_cannot_complete_and_finalizer_requires_receipts_and_cas(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path / "metadata.sqlite3")
    run = store.create_run(
        workspace_id="ws_default",
        tool_id="inference.one_sample_t",
        tool_version="1.0.0",
        request_hash="a" * 64,
        actor="rest",
    )
    for previous, current in (
        ("accepted", "validating"),
        ("validating", "prepared"),
        ("prepared", "running"),
        ("running", "materializing"),
    ):
        run = store.transition_run(run["run_id"], previous, current)

    with pytest.raises(ValueError, match="finalizer"):
        store.transition_run(run["run_id"], "materializing", "completed")
    with pytest.raises(RuntimeError, match="artifact"):
        store.finalize_run(
            run["run_id"],
            expected_revision=run["revision"],
            result_artifact_id="art_missing",
            result_hash="0" * 64,
            artifact_verifier=lambda receipt: True,
            relation_verifier=lambda receipt: True,
        )
    assert store.get_run(run["run_id"])["status"] == "materializing"


def test_workspace_update_and_dataset_publication_require_expected_revision(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path / "metadata.sqlite3")
    workspace = store.create_workspace("CAS")
    with pytest.raises(ValueError, match="expected revision"):
        store.update_workspace(workspace["workspace_id"], name="unsafe")
    updated = store.update_workspace(
        workspace["workspace_id"], name="safe", expected_revision=workspace["revision"]
    )
    with pytest.raises(ValueError, match="revision conflict"):
        store.update_workspace(
            workspace["workspace_id"],
            name="stale",
            expected_revision=workspace["revision"],
        )
    assert updated["revision"] == workspace["revision"] + 1
