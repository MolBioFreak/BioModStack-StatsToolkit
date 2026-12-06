from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import stat
from types import ModuleType

import pytest


ROOT = Path(__file__).resolve().parents[2]
INIT_SCRIPT = ROOT / "docker" / "initialize_stats_toolkit_volumes.py"


def _load_init_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "stats_toolkit_volume_init", INIT_SCRIPT
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_initializer_sets_restrictive_mode_and_creates_tmp_spool(
    tmp_path: Path,
) -> None:
    module = _load_init_module()
    active = tmp_path / "active"
    backup = tmp_path / "backup"
    active.mkdir(mode=0o755)
    backup.mkdir(mode=0o755)
    sentinel = active / "keep.txt"
    sentinel.write_text("ok", encoding="utf-8")

    module.initialize_roots(
        (active, backup), uid=os.getuid(), gid=os.getgid(), require_mounts=False
    )

    assert stat.S_IMODE(active.stat().st_mode) == 0o700
    assert stat.S_IMODE(backup.stat().st_mode) == 0o700
    assert stat.S_IMODE((active / ".tmp").stat().st_mode) == 0o700
    assert sentinel.read_text(encoding="utf-8") == "ok"


def test_initializer_rejects_symlinks_aliases_and_bad_tmp_spool(tmp_path: Path) -> None:
    module = _load_init_module()
    target = tmp_path / "target"
    target.mkdir(mode=0o755)
    active = tmp_path / "active"
    backup = tmp_path / "backup"
    active.mkdir(mode=0o755)
    backup.mkdir(mode=0o755)
    link = tmp_path / "link"
    link.symlink_to(target, target_is_directory=True)

    with pytest.raises(RuntimeError, match="symlink"):
        module.initialize_roots(
            (link, backup), uid=os.getuid(), gid=os.getgid(), require_mounts=False
        )
    assert stat.S_IMODE(target.stat().st_mode) == 0o755

    with pytest.raises(RuntimeError, match="distinct"):
        module.initialize_roots(
            (active, active), uid=os.getuid(), gid=os.getgid(), require_mounts=False
        )

    (active / ".tmp").symlink_to(target, target_is_directory=True)
    with pytest.raises(RuntimeError, match="symlink"):
        module.initialize_roots(
            (active, backup), uid=os.getuid(), gid=os.getgid(), require_mounts=False
        )
    (active / ".tmp").unlink()
    (active / ".tmp").write_text("not-a-dir", encoding="utf-8")
    with pytest.raises(RuntimeError, match="directory"):
        module.initialize_roots(
            (active, backup), uid=os.getuid(), gid=os.getgid(), require_mounts=False
        )


def test_initializer_default_entrypoint_requires_dedicated_mounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_init_module()
    assert module.ROOTS == (
        Path("/var/lib/bms-stats-toolkit"),
        Path("/var/backups/bms-stats-toolkit"),
    )
    monkeypatch.setattr(module, "_read_mount_points", lambda: {})
    with pytest.raises(RuntimeError, match="dedicated mount point"):
        module.initialize_roots()
