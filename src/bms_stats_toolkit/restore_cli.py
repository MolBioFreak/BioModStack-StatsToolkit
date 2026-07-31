"""Offline restore entrypoint for an isolated acceptance container."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.services.container import ServiceContainer


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify and restore a sealed backup into a fresh isolated root."
    )
    parser.add_argument("--backup-root", type=Path, required=True)
    parser.add_argument("--backup-id", required=True)
    parser.add_argument("--target-root", type=Path, required=True)
    parser.add_argument("--scratch-root", type=Path, required=True)
    parser.add_argument(
        "--pre-migration",
        action="store_true",
        help="restore only an upgrade_* pre-migration package",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    settings = Settings.from_root(
        arguments.scratch_root,
        backup_root=arguments.backup_root,
    )
    services = ServiceContainer.build(settings)
    try:
        result = services.recovery.restore_backup(
            arguments.backup_id,
            arguments.target_root,
            pre_migration=arguments.pre_migration,
        )
    finally:
        services.close()
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
