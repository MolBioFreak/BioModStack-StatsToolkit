from __future__ import annotations

import hashlib
import importlib
import os
from pathlib import Path
import stat
import threading

import pytest


def artifact_store(root: Path):
    return importlib.import_module(
        "bms_stats_toolkit.persistence.artifacts"
    ).ArtifactStore(root)


def test_artifacts_are_exact_content_addressed_atomic_and_deduplicated(
    tmp_path: Path,
) -> None:
    store = artifact_store(tmp_path / "artifacts")
    payload = b"exact original bytes\x00\xff"

    first = store.put_bytes(
        payload, kind="source", media_type="application/octet-stream"
    )
    second = store.put_bytes(
        payload, kind="source", media_type="application/octet-stream"
    )

    assert first.sha256 == second.sha256
    assert first.relative_path == second.relative_path
    assert first.artifact_id != second.artifact_id
    assert store.read_verified(first) == payload
    assert not list((tmp_path / "artifacts" / ".staging").iterdir())


def test_corruption_is_detected_on_every_retrieval(tmp_path: Path) -> None:
    store = artifact_store(tmp_path / "artifacts")
    receipt = store.put_json({"answer": 42}, kind="result")
    (store.root / receipt.relative_path).write_bytes(b"corrupt")

    with pytest.raises(RuntimeError, match="hash|size"):
        store.read_verified(receipt)


def test_result_envelope_must_not_contain_its_own_storage_receipt(
    tmp_path: Path,
) -> None:
    store = artifact_store(tmp_path / "artifacts")

    with pytest.raises(ValueError, match="storage_receipt"):
        store.put_result_envelope({"result": {}, "storage_receipt": {"sha256": "x"}})

    receipt = store.put_result_envelope({"run_id": "run_x", "result": {"mean": 2}})
    assert b"storage_receipt" not in store.read_verified(receipt)


def test_artifact_root_and_objects_refuse_symlink_traversal(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        artifact_store(linked)

    store = artifact_store(tmp_path / "artifacts")
    receipt = store.put_bytes(b"safe", kind="source", media_type="text/plain")
    target = store.root / receipt.relative_path
    target.unlink()
    target.symlink_to(outside / "missing")
    with pytest.raises(RuntimeError, match="symlink"):
        store.read_verified(receipt)


def test_artifact_publish_uses_stable_directory_boundary_during_parent_swap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = importlib.import_module("bms_stats_toolkit.persistence.artifacts")
    store = module.ArtifactStore(tmp_path / "artifacts")
    payload = b"must remain inside the opened artifact root"
    digest = hashlib.sha256(payload).hexdigest()
    parent = store.root / "sha256" / digest[:2]
    displaced = parent.with_name(parent.name + "-displaced")
    outside = tmp_path / "outside"
    outside.mkdir()
    original_link = module.os.link
    swapped = False

    def swap_then_link(*args: object, **kwargs: object) -> None:
        nonlocal swapped
        parent.rename(displaced)
        parent.symlink_to(outside, target_is_directory=True)
        swapped = True
        original_link(*args, **kwargs)

    monkeypatch.setattr(module.os, "link", swap_then_link)
    try:
        with pytest.raises(RuntimeError, match="symlink"):
            store.put_bytes(payload, kind="source", media_type="text/plain")
        assert swapped is True
        assert list(outside.iterdir()) == []
        stored = displaced / digest
        assert stored.read_bytes() == payload
        assert stat.S_IMODE(stored.stat().st_mode) == 0o600
        with pytest.raises(RuntimeError, match="symlink"):
            store.read_verified(
                {
                    "sha256": digest,
                    "byte_size": len(payload),
                    "relative_path": f"sha256/{digest[:2]}/{digest}",
                    "immutable": True,
                }
            )
    finally:
        if parent.is_symlink():
            parent.unlink()
        if displaced.exists():
            displaced.rename(parent)
        store.close()


def test_read_verified_digest_valid_tampered_missing_invalid_and_closed(
    tmp_path: Path,
) -> None:
    store = artifact_store(tmp_path / "artifacts")
    payload = b"digest-addressed artifact payload"
    receipt = store.put_bytes(
        payload, kind="source", media_type="application/octet-stream"
    )
    assert store.read_verified_digest(receipt.sha256) == payload

    with pytest.raises(RuntimeError, match="unavailable"):
        store.read_verified_digest("0" * 64)

    for invalid in ("short", "A" * 64, "../" + "a" * 61, "g" * 64):
        with pytest.raises(ValueError, match="SHA-256"):
            store.read_verified_digest(invalid)

    (store.root / receipt.relative_path).write_bytes(b"tampered bytes")
    with pytest.raises(RuntimeError, match="integrity"):
        store.read_verified_digest(receipt.sha256)

    store.close()
    with pytest.raises(RuntimeError, match="closed"):
        store.read_verified_digest(receipt.sha256)


def test_list_relative_paths_metadata_only_and_rejects_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = importlib.import_module("bms_stats_toolkit.persistence.artifacts")
    store = module.ArtifactStore(tmp_path / "artifacts")
    first = store.put_bytes(b"alpha", kind="source", media_type="text/plain")
    second = store.put_bytes(b"beta", kind="source", media_type="text/plain")
    (store.staging / "ignored.tmp").write_bytes(b"staging")

    original_open = module.os.open

    def assert_dir_only_open(
        path: object, flags: int, *args: object, **kwargs: object
    ) -> int:
        assert flags & getattr(os, "O_DIRECTORY", 0)
        return original_open(path, flags, *args, **kwargs)

    def forbid_read(*args: object, **kwargs: object) -> bytes:
        raise AssertionError("list_relative_paths must not read file contents")

    monkeypatch.setattr(module.os, "open", assert_dir_only_open)
    monkeypatch.setattr(module.os, "read", forbid_read)
    assert store.list_relative_paths() == {first.relative_path, second.relative_path}

    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"outside")
    symlink_entry = store.root / "sha256" / "link-entry"
    symlink_entry.symlink_to(outside)
    with pytest.raises(RuntimeError, match="symlink"):
        store.list_relative_paths()
    symlink_entry.unlink()

    hardlink_alias = tmp_path / "hardlink-alias"
    os.link(store.root / first.relative_path, hardlink_alias)
    with pytest.raises(RuntimeError, match="unsafe"):
        store.list_relative_paths()
    hardlink_alias.unlink()

    store.close()
    with pytest.raises(RuntimeError, match="closed"):
        store.list_relative_paths()


def test_readiness_status_ok_ttl_closed_and_lock_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = importlib.import_module("bms_stats_toolkit.persistence.artifacts")
    store = module.ArtifactStore(tmp_path / "artifacts")
    clock = [100.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: clock[0])
    probes = 0
    original_probe = store._probe_staging_fd

    def counted_probe(staging_fd: int) -> bool:
        nonlocal probes
        probes += 1
        return original_probe(staging_fd)

    monkeypatch.setattr(store, "_probe_staging_fd", counted_probe)

    assert store.readiness_status(probe_ttl_seconds=5.0) == {"ok": True}
    assert probes == 1

    clock[0] = 102.0
    assert store.readiness_status(probe_ttl_seconds=5.0) == {"ok": True}
    assert probes == 1

    assert store.integrity_status() == {"ok": True}
    assert probes == 2

    clock[0] = 105.0
    assert store.readiness_status(probe_ttl_seconds=5.0) == {"ok": True}
    assert probes == 3

    locked = threading.Event()
    release = threading.Event()

    def hold_lock() -> None:
        with store.completion_guard():
            locked.set()
            release.wait(timeout=5.0)

    worker = threading.Thread(target=hold_lock, daemon=True)
    worker.start()
    assert locked.wait(timeout=5.0)
    try:
        assert store.readiness_status(lock_timeout=0.05) == {
            "ok": False,
            "reason": "lock_timeout",
        }
    finally:
        release.set()
        worker.join(timeout=5.0)

    store.close()
    assert store._last_ready_probe_at is None
    clock[0] = 105.1
    assert store.readiness_status(probe_ttl_seconds=60.0) == {
        "ok": False,
        "reason": "closed",
    }
    assert probes == 3
