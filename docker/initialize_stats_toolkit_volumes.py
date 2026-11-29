#!/usr/bin/env python3
"""Initialize the two fixed Stats Toolkit volume roots, then exit."""

from __future__ import annotations

import errno
import os
from pathlib import Path
import stat
from typing import Iterable


SERVICE_UID = 10001
SERVICE_GID = 10001
ROOT_MODE = 0o700
TMP_SUBDIR = ".tmp"
TMP_MODE = 0o700
ROOTS = (
    Path("/var/lib/bms-stats-toolkit"),
    Path("/var/backups/bms-stats-toolkit"),
)


def _decode_mount_field(value: str) -> str:
    """Decode the escapes permitted in Linux mountinfo path fields."""
    return (
        value.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\134", "\\")
    )


def _read_mount_points() -> dict[Path, int]:
    mount_points: dict[Path, int] = {}
    with Path("/proc/self/mountinfo").open(encoding="utf-8") as mountinfo:
        for line in mountinfo:
            fields = line.split()
            if len(fields) < 6:
                raise RuntimeError("malformed /proc/self/mountinfo record")
            mount_id = int(fields[0])
            mount_point = Path(_decode_mount_field(fields[4]))
            mount_points[mount_point] = mount_id
    return mount_points


def _validate_root_set(roots: tuple[Path, ...]) -> None:
    if len(roots) != 2 or len(set(roots)) != 2:
        raise RuntimeError("exactly two distinct volume roots are required")
    for root in roots:
        if not root.is_absolute():
            raise RuntimeError("volume roots must be absolute")
    if roots[0] in roots[1].parents or roots[1] in roots[0].parents:
        raise RuntimeError("active and backup volume roots must not be nested")


def _open_existing_directory(path: Path) -> tuple[int, os.stat_result]:
    try:
        metadata = os.lstat(path)
    except FileNotFoundError as exc:
        raise RuntimeError(f"required mounted volume root is missing: {path}") from exc
    if stat.S_ISLNK(metadata.st_mode):
        raise RuntimeError(f"volume root must not be a symlink: {path}")
    if not stat.S_ISDIR(metadata.st_mode):
        raise RuntimeError(f"volume root must be a directory: {path}")

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise RuntimeError(
                f"volume root changed or is not a directory: {path}"
            ) from exc
        raise
    opened_metadata = os.fstat(descriptor)
    if not stat.S_ISDIR(opened_metadata.st_mode):
        os.close(descriptor)
        raise RuntimeError(f"opened volume root is not a directory: {path}")
    return descriptor, opened_metadata


def _initialize_tmp_subdir(
    active_root: Path,
    active_descriptor: int,
    *,
    active_dev: int,
    uid: int,
    gid: int,
) -> None:
    """Create and restrict active_root/.tmp without following symlinks."""
    tmp_path = active_root / TMP_SUBDIR
    try:
        os.mkdir(TMP_SUBDIR, mode=TMP_MODE, dir_fd=active_descriptor)
    except FileExistsError:
        pass

    try:
        metadata = os.lstat(TMP_SUBDIR, dir_fd=active_descriptor)
    except FileNotFoundError as exc:
        raise RuntimeError(f"upload spool directory is missing: {tmp_path}") from exc
    if stat.S_ISLNK(metadata.st_mode):
        raise RuntimeError(f"upload spool directory must not be a symlink: {tmp_path}")
    if not stat.S_ISDIR(metadata.st_mode):
        raise RuntimeError(f"upload spool path must be a directory: {tmp_path}")

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        tmp_fd = os.open(TMP_SUBDIR, flags, dir_fd=active_descriptor)
    except OSError as exc:
        if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise RuntimeError(
                f"upload spool directory changed or is not a directory: {tmp_path}"
            ) from exc
        raise
    try:
        opened_meta = os.fstat(tmp_fd)
        if not stat.S_ISDIR(opened_meta.st_mode):
            raise RuntimeError(
                f"opened upload spool path is not a directory: {tmp_path}"
            )
        if opened_meta.st_dev != active_dev:
            raise RuntimeError(
                f"upload spool directory must stay on the active volume device: {tmp_path}"
            )
        os.fchown(tmp_fd, uid, gid)
        os.fchmod(tmp_fd, TMP_MODE)
        verified = os.fstat(tmp_fd)
        if (verified.st_uid, verified.st_gid) != (uid, gid):
            raise RuntimeError(
                f"upload spool directory ownership verification failed: {tmp_path}"
            )
        if stat.S_IMODE(verified.st_mode) != TMP_MODE:
            raise RuntimeError(
                f"upload spool directory mode verification failed: {tmp_path}"
            )
    finally:
        os.close(tmp_fd)


def initialize_roots(
    roots: Iterable[str | os.PathLike[str]] = ROOTS,
    *,
    uid: int = SERVICE_UID,
    gid: int = SERVICE_GID,
    require_mounts: bool = True,
) -> None:
    """Own and restrict two already-mounted roots without traversing their contents."""
    normalized = tuple(Path(root) for root in roots)
    _validate_root_set(normalized)

    if require_mounts:
        mount_points = _read_mount_points()
        missing = [root for root in normalized if root not in mount_points]
        if missing:
            joined = ", ".join(str(root) for root in missing)
            raise RuntimeError(
                f"each root must be a dedicated mount point; missing: {joined}"
            )
        if len({mount_points[root] for root in normalized}) != 2:
            raise RuntimeError("active and backup roots must use distinct mounts")

    opened: list[tuple[Path, int, os.stat_result]] = []
    try:
        for root in normalized:
            descriptor, metadata = _open_existing_directory(root)
            opened.append((root, descriptor, metadata))

        identities = {(metadata.st_dev, metadata.st_ino) for _, _, metadata in opened}
        if len(identities) != 2:
            raise RuntimeError(
                "active and backup roots must not alias the same directory"
            )

        for root, descriptor, _ in opened:
            os.fchown(descriptor, uid, gid)
            os.fchmod(descriptor, ROOT_MODE)
            verified = os.fstat(descriptor)
            if (verified.st_uid, verified.st_gid) != (uid, gid):
                raise RuntimeError(f"volume root ownership verification failed: {root}")
            if stat.S_IMODE(verified.st_mode) != ROOT_MODE:
                raise RuntimeError(f"volume root mode verification failed: {root}")

        active_root, active_descriptor, active_metadata = opened[0]
        _initialize_tmp_subdir(
            active_root,
            active_descriptor,
            active_dev=active_metadata.st_dev,
            uid=uid,
            gid=gid,
        )
    finally:
        for _, descriptor, _ in opened:
            os.close(descriptor)


def main() -> int:
    initialize_roots()
    print("initialized two distinct Stats Toolkit volume roots for uid/gid 10001:10001")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
