from __future__ import annotations

import importlib
import json
from pathlib import Path
import sqlite3
import stat

import pytest


def metadata_class():
    module = importlib.import_module("bms_stats_toolkit.persistence.metadata")
    return module.MetadataStore


def test_fresh_store_applies_schema_pragmas_and_default_workspace(
    tmp_path: Path,
) -> None:
    store = metadata_class()(tmp_path / "metadata.sqlite3", application_version="test")

    assert store.schema_version == 4
    assert store.integrity_status()["ok"] is True
    default = store.get_default_workspace()
    assert default["workspace_id"] == "ws_default"
    assert default["name"] == "Default workspace"
    with sqlite3.connect(store.path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 4
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert {
        "schema_migrations",
        "workspaces",
        "sources",
        "datasets",
        "dataset_versions",
        "columns",
        "runs",
        "run_parameters",
        "run_inputs",
        "run_outputs",
        "artifacts",
        "run_events",
        "idempotency_claims",
        "audit_records",
    } <= tables


def test_every_store_connection_enforces_fk_wal_full_and_busy_timeout(
    tmp_path: Path,
) -> None:
    store = metadata_class()(tmp_path / "metadata.sqlite3", application_version="test")

    pragmas = store.connection_policy()

    assert pragmas == {
        "foreign_keys": 1,
        "journal_mode": "wal",
        "synchronous": 2,
        "busy_timeout": 5000,
    }


def test_workspace_survives_reopen_and_lists_in_creation_order(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    first = metadata_class()(path, application_version="test")
    created = first.create_workspace("Analysis", "durable")

    second = metadata_class()(path, application_version="test")

    assert second.get_workspace(created["workspace_id"]) == created
    assert [item["name"] for item in second.list_workspaces()] == [
        "Default workspace",
        "Analysis",
    ]


def test_run_lifecycle_is_conditional_and_terminal_state_is_immutable(
    tmp_path: Path,
) -> None:
    store = metadata_class()(tmp_path / "metadata.sqlite3", application_version="test")
    run = store.create_run(
        workspace_id="ws_default",
        tool_id="inference.welch_t",
        tool_version="1.0.0",
        request_hash="a" * 64,
        actor="rest",
    )

    for previous, current in (
        ("accepted", "validating"),
        ("validating", "prepared"),
        ("prepared", "running"),
        ("running", "materializing"),
        ("materializing", "failed"),
    ):
        run = store.transition_run(run["run_id"], previous, current, actor="system")
        assert run["status"] == current

    with pytest.raises(ValueError, match="terminal"):
        store.transition_run(run["run_id"], "failed", "completed")
    with pytest.raises(ValueError, match="terminal"):
        store.transition_run(run["run_id"], "failed", "running")
    assert [event["new_status"] for event in store.list_run_events(run["run_id"])] == [
        "accepted",
        "validating",
        "prepared",
        "running",
        "materializing",
        "failed",
    ]


def test_run_history_uses_inclusive_utc_bounds_before_pagination(
    tmp_path: Path,
) -> None:
    store = metadata_class()(tmp_path / "metadata.sqlite3", application_version="test")
    created = [
        store.create_run(
            workspace_id="ws_default",
            tool_id="inference.welch_t",
            tool_version="1.0.0",
            request_hash=str(index) * 64,
            actor="rest",
        )
        for index in range(1, 5)
    ]
    timestamps = (
        "2026-07-31T09:00:00.000000Z",
        "2026-07-31T10:00:00.000000Z",
        "2026-07-31T11:00:00.000000Z",
        "2026-07-31T12:00:00.000000Z",
    )
    with sqlite3.connect(store.path) as connection:
        connection.executemany(
            "UPDATE runs SET created_at=? WHERE run_id=?",
            zip(timestamps, (run["run_id"] for run in created), strict=True),
        )

    page = store.list_runs(
        created_from="2026-07-31T09:00:00Z",
        created_to="2026-07-31T11:00:00Z",
        offset=1,
        limit=1,
    )

    assert [run["run_id"] for run in page] == [created[1]["run_id"]]
    assert [
        run["run_id"]
        for run in store.list_runs(
            created_from="2026-07-31T09:00:00Z",
            created_to="2026-07-31T11:00:00Z",
            limit=10,
        )
    ] == [created[2]["run_id"], created[1]["run_id"], created[0]["run_id"]]


@pytest.mark.parametrize(
    ("created_from", "created_to"),
    (
        ("2026-07-31T10:00:00+00:00", None),
        ("2026-07-31T10:00:00", None),
        ("2026-07-31", None),
        ("2026-02-30T10:00:00Z", None),
        ("2026-07-31T11:00:00Z", "2026-07-31T10:00:00Z"),
    ),
)
def test_run_history_rejects_non_utc_or_inverted_bounds(
    tmp_path: Path, created_from: str | None, created_to: str | None
) -> None:
    store = metadata_class()(tmp_path / "metadata.sqlite3", application_version="test")

    with pytest.raises(ValueError, match="created_(from|to)|range"):
        store.list_runs(created_from=created_from, created_to=created_to)


def test_unknown_newer_schema_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version=99")

    with pytest.raises(RuntimeError, match="newer schema"):
        metadata_class()(path, application_version="test")


def test_list_runs_excludes_large_compact_summary_blob(tmp_path: Path) -> None:
    store = metadata_class()(tmp_path / "metadata.sqlite3", application_version="test")
    blob = '{"blob":"' + ("x" * 1_000_000) + '"}'
    with sqlite3.connect(tmp_path / "metadata.sqlite3") as connection:
        for idx in range(3):
            connection.execute(
                """
                INSERT INTO runs(
                    run_id, workspace_id, tool_id, tool_version, kernel_module, kernel_callable,
                    kernel_version, engine_package, engine_version, engine_method, schema_version,
                    status, canonical_request_hash, original_request_artifact_id, original_request_hash,
                    normalized_request_artifact_id, normalized_request_hash, compact_summary_json,
                    created_at, application_version, python_version, numpy_version, revision
                ) VALUES (
                    ?, 'ws_default', 'descriptive.hierarchical_summary', '1.0.0',
                    'mod', 'fn', '1', 'scipy', '1', 'm', '1.0', 'completed',
                    'a' || ?, 'art1', 'h1', 'art2', 'h2', ?, ?, 'test', '3.12', '2.0', 2
                )
                """,
                (f"run_{idx}", str(idx), blob, f"2026-11-26T00:00:0{idx}Z"),
            )
    page = store.list_runs(limit=2)
    assert [row["run_id"] for row in page] == ["run_2", "run_1"]
    assert all("compact_summary_json" not in row for row in page)


def test_readiness_status_is_o1_readonly_and_closes_connections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = metadata_class()(tmp_path / "metadata.sqlite3", application_version="test")
    executed: list[str] = []
    readonly_flags: list[bool] = []
    opened = 0
    closed = 0
    original_connect = store._connect

    class _TrackedConnection:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def execute(self, sql: str, *args: object, **kwargs: object) -> sqlite3.Cursor:
            executed.append(sql)
            return self._inner.execute(sql, *args, **kwargs)

        def close(self) -> None:
            nonlocal closed
            closed += 1
            self._inner.close()

        def __getattr__(self, name: str) -> object:
            return getattr(self._inner, name)

    def tracked_connect(*, readonly: bool = False) -> _TrackedConnection:
        nonlocal opened
        opened += 1
        readonly_flags.append(readonly)
        return _TrackedConnection(original_connect(readonly=readonly))

    monkeypatch.setattr(store, "_connect", tracked_connect)
    before_bytes = store.path.read_bytes()

    status = store.readiness_status()
    assert status == {"ok": True, "schema_version": 4}
    assert readonly_flags == [True]
    assert opened == 1
    assert closed == 1
    assert not any("integrity_check" in sql.lower() for sql in executed)
    assert not any("foreign_key_check" in sql.lower() for sql in executed)
    assert store.path.read_bytes() == before_bytes

    executed.clear()
    integrity = store.integrity_status()
    assert integrity["ok"] is True
    assert opened == 2
    assert closed == 2
    assert any("integrity_check" in sql.lower() for sql in executed)

    assert store.list_runs() == []
    assert store.get_default_workspace()["workspace_id"] == "ws_default"
    assert opened == closed == 4


def test_readiness_status_fails_closed_on_corrupt_missing_or_wrong_schema_db(
    tmp_path: Path,
) -> None:
    corrupt_path = tmp_path / "corrupt.sqlite3"
    corrupt_store = metadata_class()(corrupt_path, application_version="test")
    corrupt_path.write_bytes(b"not a sqlite database" * 64)
    corrupt_status = corrupt_store.readiness_status()
    assert corrupt_status["ok"] is False
    assert "reason" in corrupt_status

    missing_path = tmp_path / "missing.sqlite3"
    missing_store = metadata_class()(missing_path, application_version="test")
    missing_path.unlink()
    missing_status = missing_store.readiness_status()
    assert missing_status["ok"] is False
    assert "reason" in missing_status
    assert not missing_path.exists()

    wrong_schema_path = tmp_path / "wrong-schema.sqlite3"
    wrong_schema_store = metadata_class()(wrong_schema_path, application_version="test")
    connection = sqlite3.connect(wrong_schema_path)
    try:
        connection.execute("PRAGMA user_version=3")
        connection.commit()
    finally:
        connection.close()
    assert wrong_schema_store.readiness_status() == {
        "ok": False,
        "schema_version": 3,
    }

    bad_ledger_path = tmp_path / "bad-ledger.sqlite3"
    bad_ledger_store = metadata_class()(bad_ledger_path, application_version="test")
    connection = sqlite3.connect(bad_ledger_path)
    try:
        connection.execute("DELETE FROM schema_migrations WHERE version=4")
        connection.commit()
    finally:
        connection.close()
    assert bad_ledger_store.readiness_status() == {
        "ok": False,
        "schema_version": 4,
    }


def test_compact_summary_json_write_guard_enforces_8kib_limit(tmp_path: Path) -> None:
    module = importlib.import_module("bms_stats_toolkit.persistence.metadata")
    assert module.MAX_COMPACT_SUMMARY_BYTES == 8192
    store = module.MetadataStore(
        tmp_path / "metadata.sqlite3", application_version="test"
    )
    run = store.create_run(
        workspace_id="ws_default",
        tool_id="inference.one_sample_t",
        tool_version="1.0.0",
        request_hash="a" * 64,
        actor="rest",
    )
    exact_8k = '{"v":"' + ("a" * (8192 - 8)) + '"}'
    assert len(exact_8k.encode("utf-8")) == 8192
    over_8k = '{"v":"' + ("a" * (8193 - 8)) + '"}'
    assert len(over_8k.encode("utf-8")) == 8193
    over_8k_utf8 = '{"v":"' + ("\u03bc" * 4100) + '"}'
    assert len(over_8k_utf8) < 8192
    assert len(over_8k_utf8.encode("utf-8")) > 8192

    run = store.transition_run(
        run["run_id"],
        "accepted",
        "validating",
        updates={"compact_summary_json": exact_8k},
    )
    assert run["status"] == "validating"

    with pytest.raises(ValueError, match="compact_summary_json"):
        store.transition_run(
            run["run_id"],
            "validating",
            "prepared",
            updates={"compact_summary_json": over_8k},
        )
    with pytest.raises(ValueError, match="compact_summary_json"):
        store.transition_run(
            run["run_id"],
            "validating",
            "prepared",
            updates={"compact_summary_json": over_8k_utf8},
        )
    assert store.get_run(run["run_id"])["status"] == "validating"

    run = store.transition_run(
        run["run_id"],
        "validating",
        "prepared",
        updates={
            "original_request_artifact_id": "art_orig",
            "original_request_hash": "1" * 64,
            "normalized_request_artifact_id": "art_norm",
            "normalized_request_hash": "2" * 64,
        },
    )
    run = store.transition_run(run["run_id"], "prepared", "running")
    run = store.transition_run(run["run_id"], "running", "materializing")

    for artifact_id, kind, sha in (
        ("art_orig", "request_original", "1" * 64),
        ("art_norm", "request_normalized", "2" * 64),
        ("art_res", "result", "3" * 64),
    ):
        store.register_artifact(
            {
                "artifact_id": artifact_id,
                "workspace_id": "ws_default",
                "run_id": run["run_id"],
                "kind": kind,
                "media_type": "application/json",
                "relative_path": f"sha256/{sha[:2]}/{sha}",
                "sha256": sha,
                "size_bytes": 12,
                "immutable": True,
            }
        )
    store.record_run_input(
        {
            "run_id": run["run_id"],
            "logical_role": "values",
            "source_type": "inline",
            "duckdb_relation_key": "rel_values",
            "item_count": 3,
            "content_fingerprint": "4" * 64,
        }
    )

    with pytest.raises(ValueError, match="compact_summary_json"):
        store.finalize_run(
            run["run_id"],
            expected_revision=run["revision"],
            result_artifact_id="art_res",
            result_hash="3" * 64,
            artifact_verifier=lambda receipt: True,
            relation_verifier=lambda receipt: True,
            updates={"compact_summary_json": over_8k},
        )
    assert store.get_run(run["run_id"])["status"] == "materializing"

    completed = store.finalize_run(
        run["run_id"],
        expected_revision=run["revision"],
        result_artifact_id="art_res",
        result_hash="3" * 64,
        artifact_verifier=lambda receipt: True,
        relation_verifier=lambda receipt: True,
        updates={"compact_summary_json": exact_8k},
    )
    assert completed["status"] == "completed"
    assert completed["compact_summary_json"] == exact_8k


def test_compact_sqlite_summaries_round_trip_vacuum_and_idempotent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    compact_module = importlib.import_module(
        "bms_stats_toolkit.persistence.compact_sqlite"
    )
    state_root = tmp_path / "state"
    db_path = state_root / "stats-metadata.sqlite3"
    store = metadata_class()(db_path, application_version="test")

    artifact_file = state_root / "artifacts" / "sha256" / "aa" / ("a" * 64)
    artifact_file.parent.mkdir(parents=True, exist_ok=True)
    artifact_file.write_bytes(b"untouched artifact bytes")

    bloated_payload = json.dumps(
        {
            "p_value": 0.0125,
            "significant": True,
            "n": 42,
            "note": None,
            "method": "welch",
            "long_string": "x" * 300,
            "nested_rows": [
                {"bin": idx, "values": [idx, idx + 1]} for idx in range(4000)
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    assert len(bloated_payload.encode("utf-8")) > 100_000
    small_non_scalar = json.dumps(
        {"mean": 1.5, "nested": {"k": [1, 2]}, "long": "z" * 300},
        sort_keys=True,
        separators=(",", ":"),
    )
    clean_scalar = json.dumps(
        {"label": "clean", "mean": 2.5},
        sort_keys=True,
        separators=(",", ":"),
    )

    inserted_rows = [
        (f"run_bloated_{idx}", f"art_res_{idx}", f"{idx:064x}", bloated_payload)
        for idx in range(1, 6)
    ] + [
        ("run_nested_small", "art_res_6", "6" * 64, small_non_scalar),
        ("run_clean", "art_res_7", "7" * 64, clean_scalar),
    ]

    connection = sqlite3.connect(db_path)
    try:
        for idx, (run_id, res_art, res_hash, summary) in enumerate(inserted_rows):
            connection.execute(
                """
                INSERT INTO runs(
                    run_id, workspace_id, tool_id, tool_version, kernel_module, kernel_callable,
                    kernel_version, engine_package, engine_version, engine_method, schema_version,
                    status, canonical_request_hash, original_request_artifact_id, original_request_hash,
                    normalized_request_artifact_id, normalized_request_hash, result_artifact_id,
                    result_hash, compact_summary_json, created_at, application_version,
                    python_version, numpy_version, revision
                ) VALUES (
                    ?, 'ws_default', 'descriptive.hierarchical_summary', '1.0.0',
                    'mod', 'fn', '1', 'scipy', '1', 'm', '1.0', 'completed',
                    ?, 'art_o', 'h_o', 'art_n', 'h_n', ?, ?, ?, ?, 'test', '3.12', '2.0', 2
                )
                """,
                (
                    run_id,
                    f"{idx + 100:064x}",
                    res_art,
                    res_hash,
                    summary,
                    f"2026-11-26T00:00:0{idx}Z",
                ),
            )
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before_migrations = connection.execute(
            "SELECT version, name, sha256, applied_at, application_version FROM schema_migrations ORDER BY version"
        ).fetchall()
    finally:
        connection.close()

    dry_stats = compact_module.compact_sqlite_summaries(state_root, dry_run=True)
    assert dry_stats["dry_run"] is True
    assert dry_stats["rows_scanned"] == 7
    assert dry_stats["rows_compacted"] == 6
    assert dry_stats["before_bytes"] == dry_stats["after_bytes"]
    assert len(store.get_run("run_bloated_1")["compact_summary_json"]) > 100_000

    stats = compact_module.compact_sqlite_summaries(state_root)
    assert stats["dry_run"] is False
    assert stats["rows_scanned"] == 7
    assert stats["rows_compacted"] == 6
    assert stats["after_bytes"] < stats["before_bytes"]
    assert stat.S_IMODE(db_path.stat().st_mode) == 0o600

    for idx in range(1, 6):
        row = store.get_run(f"run_bloated_{idx}")
        assert row is not None
        assert row["result_artifact_id"] == f"art_res_{idx}"
        assert row["result_hash"] == f"{idx:064x}"
        assert len(row["compact_summary_json"].encode("utf-8")) <= 8192
        assert json.loads(row["compact_summary_json"]) == {
            "method": "welch",
            "n": 42,
            "note": None,
            "p_value": 0.0125,
            "significant": True,
        }

    nested_row = store.get_run("run_nested_small")
    assert nested_row is not None
    assert nested_row["result_artifact_id"] == "art_res_6"
    assert nested_row["result_hash"] == "6" * 64
    assert json.loads(nested_row["compact_summary_json"]) == {"mean": 1.5}

    clean_row = store.get_run("run_clean")
    assert clean_row is not None
    assert clean_row["result_artifact_id"] == "art_res_7"
    assert clean_row["result_hash"] == "7" * 64
    assert clean_row["compact_summary_json"] == clean_scalar

    assert artifact_file.read_bytes() == b"untouched artifact bytes"
    assert store.schema_version == 4
    assert store.integrity_status()["ok"] is True
    assert store.readiness_status()["ok"] is True

    connection = sqlite3.connect(db_path)
    try:
        after_migrations = connection.execute(
            "SELECT version, name, sha256, applied_at, application_version FROM schema_migrations ORDER BY version"
        ).fetchall()
    finally:
        connection.close()
    assert after_migrations == before_migrations

    rerun = compact_module.compact_sqlite_summaries(state_root)
    assert rerun["rows_scanned"] == 7
    assert rerun["rows_compacted"] == 0
    assert rerun["after_bytes"] == rerun["before_bytes"]
    assert store.integrity_status()["ok"] is True

    assert compact_module.main(["--state-root", str(state_root), "--dry-run"]) == 0
    cli_payload = json.loads(capsys.readouterr().out)
    assert cli_payload["rows_scanned"] == 7
    assert cli_payload["rows_compacted"] == 0
    assert cli_payload["dry_run"] is True

    linked = tmp_path / "linked-state"
    linked.symlink_to(state_root, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        compact_module.compact_sqlite_summaries(linked)
