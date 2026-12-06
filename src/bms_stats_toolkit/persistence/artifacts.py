"""Immutable, content-addressed artifact storage with no-follow publication."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import errno
import hashlib
import json
import os
from pathlib import Path
import stat
import threading
import time
import uuid
from typing import Mapping

from bms_stats_toolkit.config import reject_symlink_components


@dataclass(frozen=True)
class ArtifactReceipt:
    artifact_id: str
    sha256: str
    byte_size: int
    relative_path: str
    kind: str
    media_type: str
    immutable: bool = True

    @property
    def size_bytes(self) -> int:
        return self.byte_size

    def as_dict(self) -> dict[str, object]:
        return asdict(self)

    def as_record(
        self,
        *,
        workspace_id: str | None = None,
        run_id: str | None = None,
        dataset_version_id: str | None = None,
    ) -> dict[str, object]:
        return {
            "artifact_id": self.artifact_id,
            "workspace_id": workspace_id,
            "run_id": run_id,
            "dataset_version_id": dataset_version_id,
            "kind": self.kind,
            "media_type": self.media_type,
            "relative_path": self.relative_path,
            "sha256": self.sha256,
            "size_bytes": self.byte_size,
            "availability_state": "present",
            "immutable": self.immutable,
        }


class ArtifactStore:
    """Publish and read immutable objects beneath an opened root directory."""

    def __init__(self, root: str | Path) -> None:
        requested = reject_symlink_components(root, label="artifact root")
        requested.mkdir(parents=True, exist_ok=True, mode=0o700)
        reject_symlink_components(requested, label="artifact root")
        self.root = requested
        self.staging = self.root / ".staging"
        self._lock = threading.RLock()
        self._last_ready_probe_at: float | None = None
        self._root_fd = os.open(
            self.root,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        staging_fd = self._open_dir_chain((".staging",), create=True)
        os.close(staging_fd)

    def close(self) -> None:
        lock = getattr(self, "_lock", None)
        if lock is None:
            return
        with lock:
            self._last_ready_probe_at = None
            descriptor = getattr(self, "_root_fd", -1)
            if descriptor >= 0:
                os.close(descriptor)
                self._root_fd = -1

    @contextmanager
    def completion_guard(self):
        """Exclude store-mediated publication/closure during terminal verification."""
        with self._lock:
            yield

    def __del__(self) -> None:  # pragma: no cover - best-effort resource cleanup
        try:
            self.close()
        except (AttributeError, OSError):
            pass

    def _open_dir_chain(self, parts: tuple[str, ...], *, create: bool) -> int:
        current = os.dup(self._root_fd)
        try:
            for part in parts:
                if not part or part in {".", ".."} or "/" in part:
                    raise RuntimeError("artifact relative path escapes trusted root")
                if create:
                    try:
                        os.mkdir(part, mode=0o700, dir_fd=current)
                        os.fsync(current)
                    except FileExistsError:
                        pass
                next_fd = os.open(
                    part,
                    os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=current,
                )
                os.close(current)
                current = next_fd
            return current
        except Exception:
            os.close(current)
            raise

    @staticmethod
    def _validate_relative(relative_path: str) -> tuple[str, ...]:
        relative = Path(relative_path)
        if relative.is_absolute() or ".." in relative.parts or len(relative.parts) < 2:
            raise RuntimeError("artifact relative path escapes trusted root")
        return tuple(relative.parts)

    def _put_bytes(
        self,
        data: bytes,
        *,
        kind: str,
        media_type: str,
    ) -> ArtifactReceipt:
        digest = hashlib.sha256(data).hexdigest()
        relative = f"sha256/{digest[:2]}/{digest}"
        staging_fd = self._open_dir_chain((".staging",), create=True)
        destination_fd = self._open_dir_chain(("sha256", digest[:2]), create=True)
        temporary_name = f"{uuid.uuid4().hex}.tmp"
        try:
            descriptor = os.open(
                temporary_name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
                dir_fd=staging_fd,
            )
            try:
                view = memoryview(data)
                while view:
                    written = os.write(descriptor, view)
                    view = view[written:]
                os.fchmod(descriptor, 0o600)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            try:
                os.link(
                    temporary_name,
                    digest,
                    src_dir_fd=staging_fd,
                    dst_dir_fd=destination_fd,
                    follow_symlinks=False,
                )
            except FileExistsError:
                existing = self._read_relative(relative)
                if hashlib.sha256(existing).hexdigest() != digest or existing != data:
                    raise RuntimeError("content-addressed artifact verification failed")
            os.fsync(destination_fd)
        finally:
            try:
                os.unlink(temporary_name, dir_fd=staging_fd)
                os.fsync(staging_fd)
            except FileNotFoundError:
                pass
            os.close(destination_fd)
            os.close(staging_fd)
        receipt = ArtifactReceipt(
            artifact_id=f"art_{uuid.uuid4().hex}",
            sha256=digest,
            byte_size=len(data),
            relative_path=relative,
            kind=kind,
            media_type=media_type,
        )
        if self.read_verified(receipt) != data:
            raise RuntimeError("artifact read-after-write verification failed")
        return receipt

    def put_bytes(
        self,
        data: bytes,
        *,
        kind: str,
        media_type: str,
    ) -> ArtifactReceipt:
        with self._lock:
            return self._put_bytes(data, kind=kind, media_type=media_type)

    @staticmethod
    def _validate_digest(sha256: str) -> None:
        if (
            not isinstance(sha256, str)
            or len(sha256) != 64
            or any(character not in "0123456789abcdef" for character in sha256)
        ):
            raise ValueError("invalid SHA-256 digest")

    def contains_digest(self, sha256: str) -> bool:
        """Check an exact descriptor-bound content-addressed object."""
        self._validate_digest(sha256)
        with self._lock:
            try:
                parent_fd = self._open_dir_chain(("sha256", sha256[:2]), create=False)
            except FileNotFoundError:
                return False
            try:
                try:
                    status = os.stat(sha256, dir_fd=parent_fd, follow_symlinks=False)
                except FileNotFoundError:
                    return False
                if not stat.S_ISREG(status.st_mode):
                    raise RuntimeError("artifact object is not a regular file")
                return True
            finally:
                os.close(parent_fd)

    def delete_digest(self, sha256: str) -> None:
        """Compensate a new object; callers must prove it was not pre-existing."""
        self._validate_digest(sha256)
        with self._lock:
            try:
                parent_fd = self._open_dir_chain(("sha256", sha256[:2]), create=False)
            except FileNotFoundError:
                return
            try:
                try:
                    status = os.stat(sha256, dir_fd=parent_fd, follow_symlinks=False)
                except FileNotFoundError:
                    return
                if not stat.S_ISREG(status.st_mode):
                    raise RuntimeError("artifact object is not a regular file")
                os.unlink(sha256, dir_fd=parent_fd)
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)

    def put_json(self, payload: object, *, kind: str) -> ArtifactReceipt:
        data = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
        return self.put_bytes(data, kind=kind, media_type="application/json")

    def put_result_envelope(self, payload: Mapping[str, object]) -> ArtifactReceipt:
        if "storage_receipt" in payload:
            raise ValueError(
                "storage_receipt is generated only after durable publication"
            )
        return self.put_json(payload, kind="result")

    def verify(self, receipt: ArtifactReceipt | Mapping[str, object]) -> bool:
        self.read_verified(receipt)
        return True

    def _read_relative(self, relative_path: str) -> bytes:
        parts = self._validate_relative(relative_path)
        try:
            parent_fd = self._open_dir_chain(parts[:-1], create=False)
        except OSError as exc:
            raise RuntimeError(
                "artifact object is unavailable or has a symlink component"
            ) from exc
        try:
            try:
                descriptor = os.open(
                    parts[-1],
                    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=parent_fd,
                )
            except OSError as exc:
                if exc.errno in {errno.ELOOP, errno.ENOENT, errno.ENOTDIR}:
                    raise RuntimeError(
                        "artifact object is unavailable or a symlink"
                    ) from exc
                raise
            try:
                metadata = os.fstat(descriptor)
                if not stat.S_ISREG(metadata.st_mode):
                    raise RuntimeError("artifact object is not a regular file")
                chunks: list[bytes] = []
                while chunk := os.read(descriptor, 1024 * 1024):
                    chunks.append(chunk)
                return b"".join(chunks)
            finally:
                os.close(descriptor)
        finally:
            os.close(parent_fd)

    def read_verified(self, receipt: ArtifactReceipt | Mapping[str, object]) -> bytes:
        with self._lock:
            return self._read_verified(receipt)

    def _read_verified(self, receipt: ArtifactReceipt | Mapping[str, object]) -> bytes:
        if isinstance(receipt, ArtifactReceipt):
            expected_hash = receipt.sha256
            expected_size = receipt.byte_size
            relative = receipt.relative_path
            immutable = receipt.immutable
        else:
            expected_hash = str(receipt["sha256"])
            expected_size = int(
                receipt["byte_size"]
                if "byte_size" in receipt
                else receipt["size_bytes"]
            )
            relative = str(receipt["relative_path"])
            immutable = bool(receipt.get("immutable", True))
        if not immutable:
            raise RuntimeError("artifact receipt must be immutable")
        data = self._read_relative(relative)
        if len(data) != expected_size:
            raise RuntimeError("artifact size verification failed")
        if (
            len(data) != expected_size
            or hashlib.sha256(data).hexdigest() != expected_hash
        ):
            raise RuntimeError("artifact integrity verification failed")
        return data

    def read_verified_digest(self, sha256: str) -> bytes:
        self._validate_digest(sha256)
        relative = f"sha256/{sha256[:2]}/{sha256}"
        with self._lock:
            if self._root_fd < 0:
                raise RuntimeError("artifact store is closed")
            data = self._read_relative(relative)
            if hashlib.sha256(data).hexdigest() != sha256:
                raise RuntimeError("artifact integrity verification failed")
            return data

    def _probe_staging_fd(self, staging_fd: int) -> bool:
        name = f"probe-{uuid.uuid4().hex}.tmp"
        try:
            descriptor = os.open(
                name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
                dir_fd=staging_fd,
            )
            try:
                os.write(descriptor, b"ready")
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            descriptor = os.open(
                name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=staging_fd,
            )
            try:
                return os.read(descriptor, 6) == b"ready"
            finally:
                os.close(descriptor)
        finally:
            try:
                os.unlink(name, dir_fd=staging_fd)
                os.fsync(staging_fd)
            except FileNotFoundError:
                pass

    def readiness_status(
        self,
        *,
        lock_timeout: float = 1.0,
        probe_ttl_seconds: float = 5.0,
    ) -> dict[str, object]:
        """Bounded O(1) readiness check with TTL-gated staging probe."""
        acquired = self._lock.acquire(timeout=lock_timeout)
        if not acquired:
            return {"ok": False, "reason": "lock_timeout"}
        try:
            if self._root_fd < 0:
                return {"ok": False, "reason": "closed"}
            try:
                root_meta = os.fstat(self._root_fd)
                if not stat.S_ISDIR(root_meta.st_mode):
                    self._last_ready_probe_at = None
                    return {"ok": False, "reason": "unavailable"}
                staging_fd = os.open(
                    ".staging",
                    os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=self._root_fd,
                )
            except OSError as exc:
                self._last_ready_probe_at = None
                return {"ok": False, "reason": type(exc).__name__}
            try:
                now = time.monotonic()
                if (
                    self._last_ready_probe_at is None
                    or (now - self._last_ready_probe_at) >= probe_ttl_seconds
                ):
                    ok = self._probe_staging_fd(staging_fd)
                    if not ok:
                        self._last_ready_probe_at = None
                        return {"ok": False, "reason": "probe_failed"}
                    self._last_ready_probe_at = now
                return {"ok": True}
            except OSError as exc:
                self._last_ready_probe_at = None
                return {"ok": False, "reason": type(exc).__name__}
            finally:
                os.close(staging_fd)
        finally:
            self._lock.release()

    def list_relative_paths(self) -> set[str]:
        with self._lock:
            if self._root_fd < 0:
                raise RuntimeError("artifact store is closed")
            paths: set[str] = set()

            def walk(directory_fd: int, parts: tuple[str, ...]) -> None:
                for name in sorted(os.listdir(directory_fd)):
                    if not parts and name == ".staging":
                        continue
                    metadata = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                    current = (*parts, name)
                    if stat.S_ISLNK(metadata.st_mode):
                        raise RuntimeError("artifact inventory contains a symlink")
                    if stat.S_ISDIR(metadata.st_mode):
                        try:
                            child = os.open(
                                name,
                                os.O_RDONLY
                                | getattr(os, "O_DIRECTORY", 0)
                                | getattr(os, "O_NOFOLLOW", 0),
                                dir_fd=directory_fd,
                            )
                        except OSError as exc:
                            if exc.errno == errno.ELOOP:
                                raise RuntimeError(
                                    "artifact inventory contains a symlink"
                                ) from exc
                            raise
                        try:
                            walk(child, current)
                        finally:
                            os.close(child)
                        continue
                    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                        raise RuntimeError(
                            "artifact inventory contains an unsafe object"
                        )
                    paths.add("/".join(current))

            root_fd = os.open(
                ".",
                os.O_RDONLY
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=self._root_fd,
            )
            try:
                walk(root_fd, ())
            finally:
                os.close(root_fd)
            return paths

    def integrity_status(self) -> dict[str, object]:
        """Bounded live write/read/unlink probe beneath the trusted staging directory."""
        with self._lock:
            if self._root_fd < 0:
                return {"ok": False, "reason": "closed"}
            staging_fd = self._open_dir_chain((".staging",), create=False)
            try:
                return {"ok": self._probe_staging_fd(staging_fd)}
            finally:
                os.close(staging_fd)

    def inventory(self) -> dict[str, dict[str, object]]:
        """Inventory regular governed objects through the pinned root descriptor."""
        with self._lock:
            if self._root_fd < 0:
                raise RuntimeError("artifact store is closed")
            inventory: dict[str, dict[str, object]] = {}

            def walk(directory_fd: int, parts: tuple[str, ...]) -> None:
                for name in sorted(os.listdir(directory_fd)):
                    if not parts and name == ".staging":
                        continue
                    metadata = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                    current = (*parts, name)
                    if stat.S_ISLNK(metadata.st_mode):
                        raise RuntimeError("artifact inventory contains a symlink")
                    if stat.S_ISDIR(metadata.st_mode):
                        child = os.open(
                            name,
                            os.O_RDONLY
                            | getattr(os, "O_DIRECTORY", 0)
                            | getattr(os, "O_NOFOLLOW", 0),
                            dir_fd=directory_fd,
                        )
                        try:
                            walk(child, current)
                        finally:
                            os.close(child)
                        continue
                    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                        raise RuntimeError(
                            "artifact inventory contains an unsafe object"
                        )
                    relative = "/".join(current)
                    data = self._read_relative(relative)
                    inventory[relative] = {
                        "size": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "mode": stat.S_IMODE(metadata.st_mode),
                    }

            root_fd = os.open(
                ".",
                os.O_RDONLY
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=self._root_fd,
            )
            try:
                walk(root_fd, ())
            finally:
                os.close(root_fd)
            return inventory
