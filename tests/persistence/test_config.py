from __future__ import annotations

from pathlib import Path

from bms_stats_toolkit.config import Settings, get_settings
from bms_stats_toolkit.execution import (
    MAX_DESIGN_FACTORS,
    MAX_DESIGN_ROWS,
    MAX_VECTOR_ITEMS,
)


def test_settings_derive_dedicated_store_paths_from_state_root(tmp_path: Path) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")

    assert settings.state_root == (tmp_path / "state").resolve()
    assert settings.sqlite_path == settings.state_root / "stats-metadata.sqlite3"
    assert settings.duckdb_path == settings.state_root / "stats-analytics.duckdb"
    assert settings.artifact_root == settings.state_root / "artifacts"
    assert settings.backup_root == (tmp_path / "backups").resolve()
    assert settings.backup_root != settings.state_root


def test_environment_settings_preserve_all_existing_limits(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("BMS_STATS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("BMS_STATS_BACKUP_ROOT", str(tmp_path / "backups"))

    settings = get_settings()

    assert settings.max_execution_body_bytes == 1_048_576
    assert settings.max_upload_bytes == 104_857_600
    assert settings.max_vector_items == MAX_VECTOR_ITEMS == 10_000
    assert settings.max_response_surface_rows == MAX_DESIGN_ROWS == 5_000
    assert settings.max_response_surface_factors == MAX_DESIGN_FACTORS == 8
