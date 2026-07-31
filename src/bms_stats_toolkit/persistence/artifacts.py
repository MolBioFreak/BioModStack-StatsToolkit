"""Atomic immutable SHA-256 content-addressed artifact storage."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from bms_stats_toolkit.persistence.metadata import new_id, utc_now


@dataclass(frozen=True)
class ArtifactReceipt:
    artifact_id: str
    kind: str
    media_type: str
    relative_path: str
    sha256: str
    size_bytes: int
    created_at: str

    def as_record(self, **ownership: str | None) -> dict[str, Any]:
        return {**asdict(self), **ownership, "availability_state": "present"}


class ArtifactStore:
    def __init__(self, root: str | Path) -> None:
        requested = Path(root).expanduser()
        self._reject_symlink_components(requested)
        requested.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root = requested.resolve(strict=True)
        self.staging = self.root / ".staging"
        self.staging.mkdir(mode=0o700, exist_ok=True)

    @staticmethod
    def _reject_symlink_components(path: Path) -> None:
        current = Path(path.anchor) if path.is_absolute() else Path.cwd()
        parts = path.parts[1:] if path.is_absolute() else path.parts
        for part in parts:
            current = current / part
            if current.is_symlink():
                raise ValueError(f"artifact path must not contain symlink: {current}")

    def put_json(
        self, value: Any, *, kind: str, media_type: str = "application/json"
    ) -> ArtifactReceipt:
        data = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        return self.put_bytes(data, kind=kind, media_type=media_type)

    def put_result_envelope(self, envelope: dict[str, Any]) -> ArtifactReceipt:
        if "storage_receipt" in envelope:
            raise ValueError("canonical result must exclude its own storage_receipt")
        return self.put_json(envelope, kind="result")

    def put_bytes(self, data: bytes, *, kind: str, media_type: str) -> ArtifactReceipt:
        if not isinstance(data, bytes):
            raise TypeError("artifact data must be exact bytes")
        digest = hashlib.sha256(data).hexdigest()
        relative = Path("sha256") / digest[:2] / digest
        destination = self.root / relative
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if destination.is_symlink():
            raise RuntimeError("artifact destination is a symlink")
        if not destination.exists():
            descriptor, temporary_name = tempfile.mkstemp(
                prefix="publish-", dir=self.staging
            )
            temporary = Path(temporary_name)
            try:
                os.fchmod(descriptor, 0o600)
                with os.fdopen(descriptor, "wb", closefd=True) as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, destination)
                self._fsync_directory(destination.parent)
            finally:
                temporary.unlink(missing_ok=True)
        receipt = ArtifactReceipt(
            artifact_id=new_id("art"),
            kind=kind,
            media_type=media_type,
            relative_path=relative.as_posix(),
            sha256=digest,
            size_bytes=len(data),
            created_at=utc_now(),
        )
        if self.read_verified(receipt) != data:
            raise RuntimeError("artifact read-back differs from supplied bytes")
        return receipt

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        try:
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        except OSError:
            return
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _trusted_path(self, relative_path: str) -> Path:
        relative = Path(relative_path)
        if relative.is_absolute() or ".." in relative.parts:
            raise RuntimeError("artifact relative path escapes trusted root")
        path = self.root / relative
        try:
            self._reject_symlink_components(path)
        except ValueError as exc:
            raise RuntimeError("artifact object is a symlink") from exc
        resolved_parent = path.parent.resolve(strict=True)
        if resolved_parent != self.root and self.root not in resolved_parent.parents:
            raise RuntimeError("artifact path escapes trusted root")
        return path

    def read_verified(self, receipt: ArtifactReceipt | dict[str, Any]) -> bytes:
        relative = (
            receipt.relative_path
            if isinstance(receipt, ArtifactReceipt)
            else str(receipt["relative_path"])
        )
        expected_size = (
            receipt.size_bytes
            if isinstance(receipt, ArtifactReceipt)
            else int(receipt["size_bytes"])
        )
        expected_hash = (
            receipt.sha256
            if isinstance(receipt, ArtifactReceipt)
            else str(receipt["sha256"])
        )
        path = self._trusted_path(relative)
        if path.is_symlink():
            raise RuntimeError("artifact object is a symlink")
        try:
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError as exc:
            raise RuntimeError("artifact is missing") from exc
        try:
            with os.fdopen(descriptor, "rb", closefd=True) as handle:
                data = handle.read()
        except OSError as exc:
            raise RuntimeError("artifact object is a symlink or unreadable") from exc
        if len(data) != expected_size:
            raise RuntimeError("artifact size mismatch")
        if hashlib.sha256(data).hexdigest() != expected_hash:
            raise RuntimeError("artifact hash mismatch")
        return data

    def verify(self, receipt: ArtifactReceipt | dict[str, Any]) -> bool:
        self.read_verified(receipt)
        return True

    def delete_probe(self, receipt: ArtifactReceipt) -> None:
        if receipt.kind != "health_probe":
            raise ValueError("only health probe artifacts may be deleted")
        self._trusted_path(receipt.relative_path).unlink(missing_ok=True)
