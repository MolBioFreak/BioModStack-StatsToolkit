from __future__ import annotations

import importlib
from pathlib import Path
import sqlite3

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
