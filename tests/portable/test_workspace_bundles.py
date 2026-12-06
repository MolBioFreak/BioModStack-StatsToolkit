from __future__ import annotations

import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tarfile
from typing import Any

from fastapi.testclient import TestClient
import pytest

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.services.container import ServiceContainer


SOURCE_REVISION = "0123456789abcdef0123456789abcdef01234567"
IMAGE_DIGEST = "sha256:" + "89abcdef" * 8


def settings_for(root: Path, **overrides: object) -> Settings:
    values: dict[str, Any] = {
        "backup_root": root / "backups",
        "source_revision": SOURCE_REVISION,
        "image_digest": IMAGE_DIGEST,
        "max_upload_bytes": 2_000_000,
        "max_decompressed_bytes": 4_000_000,
        "max_archive_members": 200,
        "write_barrier_timeout_seconds": 1,
    }
    values.update(overrides)
    return Settings.from_root(root / "state", **values)


def populated(services: ServiceContainer) -> tuple[str, str, str]:
    workspace = services.workspaces.create("Portable", "round trip")
    dataset = services.datasets.import_inline(
        workspace_id=workspace["workspace_id"],
        name="Measurements",
        records=[
            {"group": "A", "value": 8.0},
            {"group": "B", "value": 10.0},
            {"group": "A", "value": 12.0},
        ],
    )
    run = services.runs.execute(
        {
            "workspace_id": workspace["workspace_id"],
            "tool_id": "inference.one_sample_t",
            "inputs": {"values": [8.0, 10.0, 12.0], "population_mean": 9.0},
        }
    )
    return (
        str(workspace["workspace_id"]),
        str(dataset["dataset_version_id"]),
        str(run["run_id"]),
    )


def bundle_bytes(services: ServiceContainer, artifact_id: str) -> bytes:
    record = services.metadata.get_artifact(artifact_id)
    assert record is not None
    return services.artifacts.read_verified(record)


def tar_members(payload: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=BytesIO(payload), mode="r:") as archive:
        return {
            member.name: archive.extractfile(member).read()  # type: ignore[union-attr]
            for member in archive.getmembers()
        }


def rebuild_tar(members: list[tuple[str, bytes]]) -> bytes:
    stream = BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, payload in members:
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mode = 0o600
            info.mtime = 0
            info.uid = info.gid = 0
            archive.addfile(info, BytesIO(payload))
    return stream.getvalue()


def counts(settings: Settings) -> tuple[dict[str, int], dict[str, int], set[str]]:
    services = ServiceContainer.build(settings)
    try:
        return (
            services.metadata.table_counts(),
            services.analytics.registry_status(),
            set(services.artifacts.inventory()),
        )
    finally:
        services.close()


def test_nonempty_workspace_round_trip_replay_and_canonical_export(
    tmp_path: Path,
) -> None:
    source = ServiceContainer.build(settings_for(tmp_path / "source"))
    try:
        workspace_id, version_id, run_id = populated(source)
        original_run = source.metadata.get_run(run_id)
        original_preview = source.datasets.preview(version_id)
        original_relations = {
            item["duckdb_relation_key"]: source.analytics.verify_relation(
                item["duckdb_relation_key"], expected_rows=item["item_count"]
            )
            for item in [
                *source.metadata.list_run_inputs(run_id),
                *[
                    row
                    for row in source.metadata.list_run_outputs(run_id)
                    if row["duckdb_relation_key"] is not None
                ],
            ]
        }
        first = source.portable.export_workspace(workspace_id)
        first_bytes = bundle_bytes(source, first["artifact_id"])
        second = source.portable.export_workspace(workspace_id)
        assert bundle_bytes(source, second["artifact_id"]) == first_bytes

        members = tar_members(first_bytes)
        manifest = json.loads(members["manifest.json"])
        assert manifest["format"] == "bms-stats-workspace"
        assert manifest["schema_version"] == "1.0"
        assert [item["path"] for item in manifest["members"]] == sorted(
            item["path"] for item in manifest["members"]
        )
        for item in manifest["members"]:
            content = members[item["path"]]
            assert len(content) == item["byte_count"]
            assert hashlib.sha256(content).hexdigest() == item["sha256"]
            assert item["semantic_role"]
            assert item["owners"]
    finally:
        source.close()

    target = ServiceContainer.build(settings_for(tmp_path / "target"))
    try:
        imported = target.portable.import_workspace(
            first_bytes, idempotency_key="round-trip"
        )
        assert imported["status"] == "completed"
        assert imported["source_workspace_id"] == workspace_id
        assert imported["workspace_id"] == workspace_id
        assert target.datasets.preview(version_id) == original_preview
        imported_run = target.metadata.get_run(run_id)
        assert imported_run is not None
        assert original_run is not None
        for field in (
            "run_id",
            "tool_id",
            "status",
            "canonical_request_hash",
            "original_request_hash",
            "normalized_request_hash",
            "result_hash",
            "source_revision",
            "image_digest",
            "rows_total",
            "rows_used",
            "rows_excluded",
        ):
            assert imported_run[field] == original_run[field]
        for relation, receipt in original_relations.items():
            restored = target.analytics.verify_relation(
                relation, expected_rows=receipt["row_count"]
            )
            assert restored["ok"] is True
            assert restored["schema_fingerprint"] == receipt["schema_fingerprint"]
            assert restored["content_fingerprint"] == receipt["content_fingerprint"]

        replay = target.portable.import_workspace(
            first_bytes, idempotency_key="round-trip"
        )
        assert replay == {**imported, "replayed": True}
        with pytest.raises(ValueError, match="conflict"):
            target.portable.import_workspace(first_bytes, idempotency_key="different")
    finally:
        target.close()


def test_operation_and_artifact_collisions_remap_without_workspace_collision(
    tmp_path: Path,
) -> None:
    source = ServiceContainer.build(settings_for(tmp_path / "source"))
    target = ServiceContainer.build(settings_for(tmp_path / "target"))
    try:
        workspace_id, _, _ = populated(source)
        source_snapshot = source.metadata.export_workspace_snapshot(workspace_id)
        source_operation_id = str(
            source_snapshot["tables"]["import_operations"][0]["import_operation_id"]
        )
        source_artifact_id = str(
            source_snapshot["tables"]["import_artifacts"][0]["artifact_id"]
        )
        export = source.portable.export_workspace(workspace_id)
        payload = bundle_bytes(source, export["artifact_id"])

        target.metadata.create_import_operation(
            workspace_id="ws_default",
            operation_type="import",
            import_operation_id=source_operation_id,
        )
        occupied = target.artifacts.put_bytes(
            b"occupied artifact identity",
            kind="collision_fixture",
            media_type="application/octet-stream",
        ).as_record(workspace_id="ws_default")
        occupied["artifact_id"] = source_artifact_id
        target.metadata.register_artifact(occupied)

        imported = target.portable.import_workspace(
            payload, idempotency_key="independent-collisions"
        )
        assert imported["workspace_id"] == workspace_id
        mappings = {
            (row["entity_type"], row["source_id"]): row["target_id"]
            for row in target.metadata.list_portable_id_mappings(imported["import_id"])
        }
        mapped_operation_id = mappings[("import_operations", source_operation_id)]
        mapped_artifact_id = mappings[("artifacts", source_artifact_id)]
        assert mapped_operation_id != source_operation_id
        assert mapped_artifact_id != source_artifact_id
        operation = target.metadata.get_import_operation(mapped_operation_id)
        assert operation is not None
        assert operation["workspace_id"] == workspace_id
        assert any(
            row["artifact_id"] == mapped_artifact_id
            for row in target.metadata.list_import_artifacts(mapped_operation_id)
        )
    finally:
        target.close()
        source.close()


@pytest.mark.parametrize(
    "mutation", ["payload", "manifest_hash", "manifest_schema", "extra"]
)
def test_one_mutation_tampering_fails_before_any_publication(
    tmp_path: Path, mutation: str
) -> None:
    source = ServiceContainer.build(settings_for(tmp_path / "source"))
    try:
        workspace_id, _, _ = populated(source)
        export = source.portable.export_workspace(workspace_id)
        original = bundle_bytes(source, export["artifact_id"])
    finally:
        source.close()
    members = list(tar_members(original).items())
    manifest_index = next(
        i for i, item in enumerate(members) if item[0] == "manifest.json"
    )
    manifest = json.loads(members[manifest_index][1])
    if mutation == "payload":
        target_path = manifest["members"][0]["path"]
        index = next(i for i, item in enumerate(members) if item[0] == target_path)
        members[index] = (target_path, members[index][1] + b"x")
    elif mutation == "manifest_hash":
        manifest["members"][0]["sha256"] = "0" * 64
        members[manifest_index] = (
            "manifest.json",
            json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode(),
        )
    elif mutation == "manifest_schema":
        manifest["schema_version"] = "99.0"
        members[manifest_index] = (
            "manifest.json",
            json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode(),
        )
    else:
        members.append(("extra.bin", b"extra"))
    hostile = rebuild_tar(members)

    target_settings = settings_for(tmp_path / "target")
    before = counts(target_settings)
    target = ServiceContainer.build(target_settings)
    try:
        with pytest.raises(ValueError, match="bundle"):
            target.portable.import_workspace(hostile, idempotency_key="hostile")
    finally:
        target.close()
    assert counts(target_settings) == before


@pytest.mark.parametrize(
    "name",
    ["../escape", "/absolute", "back\\slash", "./alias", "metadata//double.json"],
)
def test_traversal_alias_duplicate_and_unsupported_compression_are_rejected(
    tmp_path: Path, name: str
) -> None:
    bad = rebuild_tar([("manifest.json", b"{}"), (name, b"x")])
    target = ServiceContainer.build(settings_for(tmp_path / "target"))
    try:
        with pytest.raises(ValueError, match="bundle"):
            target.portable.import_workspace(bad, idempotency_key="unsafe")
        duplicate = rebuild_tar([("manifest.json", b"{}"), ("manifest.json", b"{}")])
        with pytest.raises(ValueError, match="bundle"):
            target.portable.import_workspace(duplicate, idempotency_key="duplicate")
        compressed = BytesIO()
        with tarfile.open(fileobj=compressed, mode="w:gz") as archive:
            info = tarfile.TarInfo("manifest.json")
            info.size = 2
            archive.addfile(info, BytesIO(b"{}"))
        with pytest.raises(ValueError, match="compression"):
            target.portable.import_workspace(
                compressed.getvalue(), idempotency_key="compressed"
            )
    finally:
        target.close()


def test_declared_bomb_and_member_count_are_rejected(tmp_path: Path) -> None:
    target = ServiceContainer.build(
        settings_for(
            tmp_path / "target", max_decompressed_bytes=100, max_archive_members=2
        )
    )
    try:
        bomb = rebuild_tar([("manifest.json", b"{}"), ("large.bin", b"x" * 101)])
        with pytest.raises(ValueError, match="limit"):
            target.portable.import_workspace(bomb, idempotency_key="bomb")
        too_many = rebuild_tar([("manifest.json", b"{}"), ("a", b"a"), ("b", b"b")])
        with pytest.raises(ValueError, match="member"):
            target.portable.import_workspace(too_many, idempotency_key="members")
    finally:
        target.close()


def test_rest_export_and_byte_only_import_are_bounded_and_path_free(
    tmp_path: Path,
) -> None:
    source_settings = settings_for(tmp_path / "source")
    with TestClient(create_app(settings=source_settings)) as client:
        workspace = client.post(
            "/api/v1/workspaces", json={"name": "REST portable"}
        ).json()
        client.post(
            "/api/v1/runs",
            json={
                "workspace_id": workspace["workspace_id"],
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [1, 2, 3], "population_mean": 2},
            },
        )
        exported = client.post(
            f"/api/v1/workspaces/{workspace['workspace_id']}/export", json={}
        )
        assert exported.status_code == 201, exported.text
        receipt = exported.json()
        assert "path" not in json.dumps(receipt).lower()
        downloaded = client.get(receipt["download_url"])
        assert downloaded.status_code == 200
        payload = downloaded.content

    target_settings = settings_for(tmp_path / "target", max_upload_bytes=len(payload))
    with TestClient(create_app(settings=target_settings)) as client:
        missing_key = client.post(
            "/api/v1/workspaces/import",
            content=payload,
            headers={"Content-Type": "application/vnd.bms-stats-workspace"},
        )
        assert missing_key.status_code == 422
        imported = client.post(
            "/api/v1/workspaces/import",
            content=payload,
            headers={
                "Content-Type": "application/vnd.bms-stats-workspace",
                "Idempotency-Key": "rest-import",
            },
        )
        assert imported.status_code == 201, imported.text
        hostile_json = client.post(
            "/api/v1/workspaces/import",
            json={"path": "/tmp/bundle.tar"},
            headers={"Idempotency-Key": "path"},
        )
        assert hostile_json.status_code == 415
        oversized = client.post(
            "/api/v1/workspaces/import",
            content=payload + b"x",
            headers={
                "Content-Type": "application/vnd.bms-stats-workspace",
                "Idempotency-Key": "large",
            },
        )
        assert oversized.status_code == 413


def test_sqlite_publication_failure_compensates_duckdb_and_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = ServiceContainer.build(settings_for(tmp_path / "source"))
    try:
        workspace_id, _, _ = populated(source)
        export = source.portable.export_workspace(workspace_id)
        payload = bundle_bytes(source, export["artifact_id"])
    finally:
        source.close()

    target_settings = settings_for(tmp_path / "target")
    target = ServiceContainer.build(target_settings)
    before = (
        target.metadata.table_counts(),
        target.analytics.registry_status(),
        set(target.artifacts.inventory()),
    )
    try:

        def fail_publication(*args: object, **kwargs: object) -> object:
            raise sqlite3.OperationalError("injected commit failure")

        monkeypatch.setattr(
            target.metadata, "publish_portable_import", fail_publication
        )
        with pytest.raises(sqlite3.OperationalError):
            target.portable.import_workspace(payload, idempotency_key="rollback")
        after = (
            target.metadata.table_counts(),
            target.analytics.registry_status(),
            set(target.artifacts.inventory()),
        )
        assert after == before
    finally:
        target.close()
