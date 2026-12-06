from __future__ import annotations

import importlib
from pathlib import Path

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
