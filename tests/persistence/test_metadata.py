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

    assert store.schema_version == 1
    assert store.integrity_status()["ok"] is True
    default = store.get_default_workspace()
    assert default["workspace_id"] == "ws_default"
    assert default["name"] == "Default workspace"
    with sqlite3.connect(store.path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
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
        ("materializing", "completed"),
    ):
        run = store.transition_run(run["run_id"], previous, current, actor="system")
        assert run["status"] == current

    with pytest.raises(ValueError, match="terminal"):
        store.transition_run(run["run_id"], "materializing", "completed")
    with pytest.raises(ValueError, match="terminal"):
        store.transition_run(run["run_id"], "completed", "failed")
    assert [event["new_status"] for event in store.list_run_events(run["run_id"])] == [
        "accepted",
        "validating",
        "prepared",
        "running",
        "materializing",
        "completed",
    ]


def test_unknown_newer_schema_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version=99")

    with pytest.raises(RuntimeError, match="newer schema"):
        metadata_class()(path, application_version="test")
