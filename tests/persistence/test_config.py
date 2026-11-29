from __future__ import annotations

from pathlib import Path

import pytest

from bms_stats_toolkit.config import Settings, get_settings
from bms_stats_toolkit.execution import (
    MAX_DESIGN_FACTORS,
    MAX_DESIGN_ROWS,
    MAX_VECTOR_ITEMS,
)


SOURCE_REVISION = "0123456789abcdef0123456789abcdef01234567"
IMAGE_DIGEST = "sha256:" + "89abcdef" * 8


def test_settings_derive_dedicated_store_paths_from_state_root(tmp_path: Path) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")

    assert settings.state_root == (tmp_path / "state").resolve()
    assert settings.sqlite_path == settings.state_root / "stats-metadata.sqlite3"
    assert settings.duckdb_path == settings.state_root / "stats-analytics.duckdb"
    assert settings.artifact_root == settings.state_root / "artifacts"
    assert settings.backup_root == (tmp_path / "backups").resolve()
    assert settings.backup_root != settings.state_root


def test_environment_settings_preserve_all_existing_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BMS_STATS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("BMS_STATS_BACKUP_ROOT", str(tmp_path / "backups"))

    settings = get_settings()

    assert settings.max_execution_body_bytes == 16_777_216

    monkeypatch.setenv("BMS_STATS_MAX_EXECUTION_BODY_BYTES", "2097152")
    overridden = get_settings()
    assert overridden.max_execution_body_bytes == 2_097_152
    monkeypatch.delenv("BMS_STATS_MAX_EXECUTION_BODY_BYTES")
    assert settings.max_upload_bytes == 536_870_912
    assert settings.max_import_rows == 5_000_000
    assert settings.max_import_cells == 100_000_000
    assert settings.max_columnar_rows == 5_000_000
    assert settings.allowed_local_parquet_roots == ()
    assert settings.max_vector_items == MAX_VECTOR_ITEMS == 10_000
    assert settings.max_response_surface_rows == MAX_DESIGN_ROWS == 5_000
    assert settings.max_response_surface_factors == MAX_DESIGN_FACTORS == 8

    monkeypatch.setenv("BMS_STATS_MAX_COLUMNAR_ROWS", "250000")
    monkeypatch.setenv(
        "BMS_STATS_ALLOWED_PARQUET_ROOTS", f"{tmp_path / 'a'}:{tmp_path / 'b'}"
    )
    overridden_col = get_settings()
    assert overridden_col.max_columnar_rows == 250_000
    assert overridden_col.allowed_local_parquet_roots == (
        str((tmp_path / "a").resolve()),
        str((tmp_path / "b").resolve()),
    )
    monkeypatch.delenv("BMS_STATS_MAX_COLUMNAR_ROWS")
    monkeypatch.delenv("BMS_STATS_ALLOWED_PARQUET_ROOTS")


def test_environment_settings_accept_exact_deployment_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BMS_STATS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("BMS_STATS_BACKUP_ROOT", str(tmp_path / "backups"))
    monkeypatch.setenv("BMS_STATS_SOURCE_REVISION", SOURCE_REVISION)
    monkeypatch.setenv("BMS_STATS_IMAGE_DIGEST", IMAGE_DIGEST)

    settings = get_settings()

    assert settings.source_revision == SOURCE_REVISION
    assert settings.image_digest == IMAGE_DIGEST


def test_environment_settings_reject_missing_built_source_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BMS_STATS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("BMS_STATS_BACKUP_ROOT", str(tmp_path / "backups"))
    monkeypatch.setenv("BMS_STATS_SOURCE_REVISION", SOURCE_REVISION)
    monkeypatch.setenv("BMS_STATS_IMAGE_DIGEST", IMAGE_DIGEST)
    monkeypatch.delenv("BMS_STATS_BUILT_SOURCE_REVISION", raising=False)

    with pytest.raises(ValueError, match="BMS_STATS_BUILT_SOURCE_REVISION"):
        get_settings()


def test_environment_settings_reject_source_revision_spoof_against_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BMS_STATS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("BMS_STATS_BACKUP_ROOT", str(tmp_path / "backups"))
    monkeypatch.setenv("BMS_STATS_SOURCE_REVISION", "f" * 40)
    monkeypatch.setenv("BMS_STATS_BUILT_SOURCE_REVISION", SOURCE_REVISION)
    monkeypatch.setenv("BMS_STATS_IMAGE_DIGEST", IMAGE_DIGEST)

    with pytest.raises(ValueError, match="does not match image-built source revision"):
        get_settings()


@pytest.mark.parametrize(
    "value",
    [
        None,
        "unknown",
        "not-a-commit",
        "0123456789abcdef0123456789abcdef0123456",
        "0123456789ABCDEF0123456789ABCDEF01234567",
        " 0123456789abcdef0123456789abcdef01234567",
        "0123456789abcdef0123456789abcdef01234567 ",
    ],
)
def test_environment_settings_reject_missing_or_malformed_source_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    monkeypatch.setenv("BMS_STATS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("BMS_STATS_BACKUP_ROOT", str(tmp_path / "backups"))
    monkeypatch.setenv("BMS_STATS_IMAGE_DIGEST", IMAGE_DIGEST)
    if value is None:
        monkeypatch.delenv("BMS_STATS_SOURCE_REVISION", raising=False)
    else:
        monkeypatch.setenv("BMS_STATS_SOURCE_REVISION", value)

    with pytest.raises(ValueError, match="BMS_STATS_SOURCE_REVISION"):
        get_settings()


@pytest.mark.parametrize(
    "value",
    [
        None,
        "unknown",
        "latest",
        "sha256:" + "89abcdef" * 7,
        "sha256:" + "89ABCDEF" * 8,
        " sha256:" + "89abcdef" * 8,
        "sha256:" + "89abcdef" * 8 + " ",
    ],
)
def test_environment_settings_reject_missing_or_malformed_image_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    monkeypatch.setenv("BMS_STATS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("BMS_STATS_BACKUP_ROOT", str(tmp_path / "backups"))
    monkeypatch.setenv("BMS_STATS_SOURCE_REVISION", SOURCE_REVISION)
    if value is None:
        monkeypatch.delenv("BMS_STATS_IMAGE_DIGEST", raising=False)
    else:
        monkeypatch.setenv("BMS_STATS_IMAGE_DIGEST", value)

    with pytest.raises(ValueError, match="BMS_STATS_IMAGE_DIGEST"):
        get_settings()
