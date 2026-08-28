from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.services.container import ServiceContainer


SOURCE_REVISION = "0123456789abcdef0123456789abcdef01234567"
IMAGE_DIGEST = "sha256:" + "89abcdef" * 8


def test_offline_restore_cli_accepts_sealed_backup_into_fresh_target(
    tmp_path: Path,
) -> None:
    settings = Settings.from_root(
        tmp_path / "active",
        backup_root=tmp_path / "backups",
        source_revision=SOURCE_REVISION,
        image_digest=IMAGE_DIGEST,
    )
    services = ServiceContainer.build(settings)
    marker = services.workspaces.create("offline restore marker")
    receipt = services.recovery.create_backup()
    services.close()
    target = tmp_path / "restore-volume" / "state"
    target.parent.mkdir()
    environment = {
        **os.environ,
        "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
        "BMS_STATS_SOURCE_REVISION": SOURCE_REVISION,
        "BMS_STATS_IMAGE_DIGEST": IMAGE_DIGEST,
    }

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bms_stats_toolkit.restore_cli",
            "--backup-root",
            str(settings.backup_root),
            "--backup-id",
            receipt["backup_id"],
            "--target-root",
            str(target),
            "--scratch-root",
            str(tmp_path / "scratch"),
        ],
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )

    assert result.returncode == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "verified"
    with sqlite3.connect(
        f"file:{target / 'stats-metadata.sqlite3'}?mode=ro", uri=True
    ) as db:
        assert db.execute(
            "SELECT name FROM workspaces WHERE workspace_id=?",
            (marker["workspace_id"],),
        ).fetchone() == ("offline restore marker",)
