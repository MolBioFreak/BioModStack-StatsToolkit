from __future__ import annotations

import importlib
import hashlib
from pathlib import Path
import stat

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
    outside = tmp_path / "outside"
    outside.mkdir()
    original_replace = module.os.replace

    def swap_then_replace(source: object, destination: object) -> None:
        displaced = parent.with_name(parent.name + "-displaced")
        parent.rename(displaced)
        parent.symlink_to(outside, target_is_directory=True)
        original_replace(source, destination)

    monkeypatch.setattr(module.os, "replace", swap_then_replace)
    try:
        receipt = store.put_bytes(payload, kind="source", media_type="text/plain")
        assert store.read_verified(receipt) == payload
        assert list(outside.iterdir()) == []
        stored = store.root / receipt.relative_path
        assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    finally:
        if parent.is_symlink():
            parent.unlink()
        displaced = parent.with_name(parent.name + "-displaced")
        if displaced.exists():
            displaced.rename(parent)
