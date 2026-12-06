"""Configuration for the durable Stats Toolkit storage planes."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat


DEFAULT_STATE_ROOT = Path("/var/lib/bms-stats-toolkit")
DEFAULT_BACKUP_ROOT = Path("/var/backups/bms-stats-toolkit")
_SOURCE_REVISION = re.compile(r"^[0-9a-f]{40}$")
_IMAGE_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


def _deployment_identity(value: object, *, name: str, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise ValueError(f"{name} must be an exact lowercase deployment identity")
    return value


def reject_symlink_components(path: str | Path, *, label: str = "state path") -> Path:
    """Return an absolute path only after checking its unresolved components."""
    requested = Path(path).expanduser()
    absolute = requested if requested.is_absolute() else Path.cwd() / requested
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current /= part
        try:
            mode = os.lstat(current).st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            raise ValueError(f"{label} must not contain a symlink: {current}")
    return absolute


@dataclass(frozen=True)
class Settings:
    service_name: str = "BioModStack Stats Toolkit"
    version: str = "1.0.0"
    state_root: Path = DEFAULT_STATE_ROOT
    sqlite_path: Path = DEFAULT_STATE_ROOT / "stats-metadata.sqlite3"
    duckdb_path: Path = DEFAULT_STATE_ROOT / "stats-analytics.duckdb"
    artifact_root: Path = DEFAULT_STATE_ROOT / "artifacts"
    backup_root: Path = DEFAULT_BACKUP_ROOT
    source_revision: str = ""
    image_digest: str = ""
    max_execution_body_bytes: int = 16_777_216
    max_upload_bytes: int = 536_870_912
    max_vector_items: int = 10_000
    max_response_surface_rows: int = 5_000
    max_response_surface_factors: int = 8
    max_import_rows: int = 5_000_000
    max_import_columns: int = 1_024
    max_import_cells: int = 100_000_000
    max_columnar_rows: int = 5_000_000
    allowed_local_parquet_roots: tuple[str, ...] = ()
    max_cell_characters: int = 1_000_000
    max_json_nesting: int = 20
    max_decompressed_bytes: int = 536_870_912
    max_archive_members: int = 10_000
    max_archive_compression_ratio: int = 100
    max_parquet_row_groups: int = 10_000
    max_profile_columns: int = 256
    max_profile_top_values: int = 20
    max_profile_output_cells: int = 20_000
    max_operation_seconds: int = 30
    max_memory_bytes: int = 536_870_912
    recovery_grace_seconds: int = 300
    write_barrier_timeout_seconds: int = 30
    mcp_api_base_url: str = "http://127.0.0.1:18181"

    def __post_init__(self) -> None:
        source_revision = _deployment_identity(
            self.source_revision,
            name="BMS_STATS_SOURCE_REVISION",
            pattern=_SOURCE_REVISION,
        )
        _deployment_identity(
            self.image_digest,
            name="BMS_STATS_IMAGE_DIGEST",
            pattern=_IMAGE_DIGEST,
        )
        built_source_revision = _deployment_identity(
            os.environ.get("BMS_STATS_BUILT_SOURCE_REVISION"),
            name="BMS_STATS_BUILT_SOURCE_REVISION",
            pattern=_SOURCE_REVISION,
        )
        if source_revision != built_source_revision:
            raise ValueError(
                "BMS_STATS_SOURCE_REVISION does not match image-built source revision"
            )

    @classmethod
    def from_root(
        cls,
        state_root: str | Path,
        *,
        backup_root: str | Path | None = None,
        sqlite_path: str | Path | None = None,
        duckdb_path: str | Path | None = None,
        artifact_root: str | Path | None = None,
        source_revision: str | None = None,
        image_digest: str | None = None,
        **overrides: object,
    ) -> "Settings":
        root = reject_symlink_components(state_root, label="state root")
        backup = reject_symlink_components(
            backup_root or DEFAULT_BACKUP_ROOT, label="backup root"
        )
        sqlite = reject_symlink_components(
            sqlite_path if sqlite_path is not None else root / "stats-metadata.sqlite3",
            label="SQLite path",
        )
        duckdb = reject_symlink_components(
            duckdb_path if duckdb_path is not None else root / "stats-analytics.duckdb",
            label="DuckDB path",
        )
        artifacts = reject_symlink_components(
            artifact_root if artifact_root is not None else root / "artifacts",
            label="artifact root",
        )
        resolved_root = root.resolve(strict=False)
        resolved_backup = backup.resolve(strict=False)
        if (
            resolved_backup == resolved_root
            or resolved_root in resolved_backup.parents
            or resolved_backup in resolved_root.parents
        ):
            raise ValueError("backup root must be separate from active state root")
        return cls(
            state_root=root,
            sqlite_path=sqlite,
            duckdb_path=duckdb,
            artifact_root=artifacts,
            backup_root=backup,
            source_revision=_deployment_identity(
                source_revision
                if source_revision is not None
                else os.environ.get("BMS_STATS_SOURCE_REVISION"),
                name="BMS_STATS_SOURCE_REVISION",
                pattern=_SOURCE_REVISION,
            ),
            image_digest=_deployment_identity(
                image_digest
                if image_digest is not None
                else os.environ.get("BMS_STATS_IMAGE_DIGEST"),
                name="BMS_STATS_IMAGE_DIGEST",
                pattern=_IMAGE_DIGEST,
            ),
            **overrides,
        )


def _integer_env(name: str, default: int) -> int:
    value = int(os.environ.get(name, default))
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def _colon_paths_env(name: str) -> tuple[str, ...]:
    raw = os.environ.get(name, "")
    if not raw:
        return ()
    return tuple(part.strip() for part in raw.split(":") if part.strip())


def get_settings() -> Settings:
    root = os.environ.get("BMS_STATS_STATE_ROOT", str(DEFAULT_STATE_ROOT))
    return Settings.from_root(
        root,
        backup_root=os.environ.get("BMS_STATS_BACKUP_ROOT", str(DEFAULT_BACKUP_ROOT)),
        sqlite_path=os.environ.get("BMS_STATS_SQLITE_PATH"),
        duckdb_path=os.environ.get("BMS_STATS_DUCKDB_PATH"),
        artifact_root=os.environ.get("BMS_STATS_ARTIFACT_ROOT"),
        max_execution_body_bytes=_integer_env(
            "BMS_STATS_MAX_EXECUTION_BODY_BYTES", 16_777_216
        ),
        max_upload_bytes=_integer_env("BMS_STATS_MAX_UPLOAD_BYTES", 536_870_912),
        max_vector_items=_integer_env("BMS_STATS_MAX_VECTOR_ITEMS", 10_000),
        max_response_surface_rows=_integer_env(
            "BMS_STATS_MAX_RESPONSE_SURFACE_ROWS", 5_000
        ),
        max_response_surface_factors=_integer_env(
            "BMS_STATS_MAX_RESPONSE_SURFACE_FACTORS", 8
        ),
        max_import_rows=_integer_env("BMS_STATS_MAX_IMPORT_ROWS", 5_000_000),
        max_import_columns=_integer_env("BMS_STATS_MAX_IMPORT_COLUMNS", 1_024),
        max_import_cells=_integer_env("BMS_STATS_MAX_IMPORT_CELLS", 100_000_000),
        max_columnar_rows=_integer_env("BMS_STATS_MAX_COLUMNAR_ROWS", 5_000_000),
        allowed_local_parquet_roots=_colon_paths_env("BMS_STATS_ALLOWED_PARQUET_ROOTS"),
        max_cell_characters=_integer_env("BMS_STATS_MAX_CELL_CHARACTERS", 1_000_000),
        max_json_nesting=_integer_env("BMS_STATS_MAX_JSON_NESTING", 20),
        max_decompressed_bytes=_integer_env(
            "BMS_STATS_MAX_DECOMPRESSED_BYTES", 536_870_912
        ),
        max_archive_members=_integer_env("BMS_STATS_MAX_ARCHIVE_MEMBERS", 10_000),
        max_archive_compression_ratio=_integer_env(
            "BMS_STATS_MAX_ARCHIVE_COMPRESSION_RATIO", 100
        ),
        max_parquet_row_groups=_integer_env("BMS_STATS_MAX_PARQUET_ROW_GROUPS", 10_000),
        max_profile_columns=_integer_env("BMS_STATS_MAX_PROFILE_COLUMNS", 256),
        max_profile_top_values=_integer_env("BMS_STATS_MAX_PROFILE_TOP_VALUES", 20),
        max_profile_output_cells=_integer_env(
            "BMS_STATS_MAX_PROFILE_OUTPUT_CELLS", 20_000
        ),
        max_operation_seconds=_integer_env("BMS_STATS_MAX_OPERATION_SECONDS", 30),
        max_memory_bytes=_integer_env("BMS_STATS_MAX_MEMORY_BYTES", 536_870_912),
        recovery_grace_seconds=_integer_env("BMS_STATS_RECOVERY_GRACE_SECONDS", 300),
        write_barrier_timeout_seconds=_integer_env(
            "BMS_STATS_WRITE_BARRIER_TIMEOUT_SECONDS", 30
        ),
        mcp_api_base_url=os.environ.get(
            "BMS_STATS_API_BASE_URL", "http://127.0.0.1:18181"
        ),
    )
