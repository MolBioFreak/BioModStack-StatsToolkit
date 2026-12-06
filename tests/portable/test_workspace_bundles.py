from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tarfile
import threading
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


def rebuild_with_rehashed_member(payload: bytes, path: str, data: bytes) -> bytes:
    members = tar_members(payload)
    manifest = json.loads(members["manifest.json"])
    receipt = next(item for item in manifest["members"] if item["path"] == path)
    receipt["sha256"] = hashlib.sha256(data).hexdigest()
    receipt["byte_count"] = len(data)
    members[path] = data
    members["manifest.json"] = json.dumps(
        manifest, sort_keys=True, separators=(",", ":")
    ).encode()
    return rebuild_tar(list(members.items()))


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


def test_self_import_reconciles_every_durable_identity_and_rewrites_payloads(
    tmp_path: Path,
) -> None:
    services = ServiceContainer.build(settings_for(tmp_path / "collisions"))
    try:
        workspace_id, version_id, run_id = populated(services)
        rejected = services.runs.execute(
            {
                "workspace_id": workspace_id,
                "tool_id": "unknown.tool",
                "inputs": {},
            }
        )
        rejected_run_id = str(rejected["run_id"])
        idempotent = services.runs.execute(
            {
                "workspace_id": workspace_id,
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [3.0, 4.0, 5.0], "population_mean": 4.0},
            },
            idempotency_key="portable-canonical-hash",
        )
        idempotent_run_id = str(idempotent["run_id"])
        value_column = next(
            row
            for row in services.metadata.list_columns(version_id)
            if row["source_name"] == "value"
        )
        transformed = services.datasets.transform(
            version_id,
            {
                "type": "filter",
                "column_id": value_column["column_id"],
                "operator": "gte",
                "value": 9,
            },
        )
        assert transformed["parent_version_id"] == version_id
        dataset_bound = services.runs.execute(
            {
                "workspace_id": workspace_id,
                "dataset_version_id": version_id,
                "tool_id": "inference.one_sample_t",
                "variables": {"values": [value_column["column_id"]]},
                "parameters": {"population_mean": 9.0},
            }
        )
        dataset_bound_run_id = str(dataset_bound["run_id"])
        source_snapshot = services.metadata.export_workspace_snapshot(workspace_id)
        source_operations = source_snapshot["tables"]["import_operations"]
        source_import_artifacts = source_snapshot["tables"]["import_artifacts"]
        assert source_operations
        assert source_import_artifacts
        source_relations = {
            str(row["duckdb_relation_key"])
            for table in ("dataset_versions", "run_inputs", "run_outputs")
            for row in source_snapshot["tables"][table]
            if row.get("duckdb_relation_key") is not None
        }
        export = services.portable.export_workspace(workspace_id)
        payload = bundle_bytes(services, export["artifact_id"])

        imported = services.portable.import_workspace(
            payload, idempotency_key="all-collisions"
        )
        assert imported["workspace_id"] != workspace_id
        mappings = services.metadata.list_portable_id_mappings(imported["import_id"])
        by_type = {
            (row["entity_type"], row["source_id"]): row["target_id"] for row in mappings
        }
        for entity_type, table, field in (
            ("workspaces", "workspaces", "workspace_id"),
            ("sources", "sources", "source_id"),
            ("datasets", "datasets", "dataset_id"),
            ("dataset_versions", "dataset_versions", "dataset_version_id"),
            ("columns", "columns", "column_record_id"),
            ("runs", "runs", "run_id"),
            ("artifacts", "artifacts", "artifact_id"),
            (
                "import_operations",
                "import_operations",
                "import_operation_id",
            ),
            ("run_events", "run_events", "event_id"),
            ("audit_records", "audit_records", "audit_id"),
        ):
            for row in source_snapshot["tables"][table]:
                source_id = str(row[field])
                assert by_type[(entity_type, source_id)] != source_id

        target_workspace_id = by_type[("workspaces", workspace_id)]
        target_version_id = by_type[("dataset_versions", version_id)]
        target_run_id = by_type[("runs", run_id)]
        target_rejected_run_id = by_type[("runs", rejected_run_id)]
        target_idempotent_run_id = by_type[("runs", idempotent_run_id)]
        target_dataset_bound_run_id = by_type[("runs", dataset_bound_run_id)]
        assert imported["workspace_id"] == target_workspace_id

        restored_dataset = services.datasets.get(target_version_id)
        assert restored_dataset is not None
        assert restored_dataset["workspace_id"] == target_workspace_id
        assert restored_dataset["dataset_version_id"] == target_version_id

        restored = services.runs.get(target_run_id)
        assert restored["workspace_id"] == target_workspace_id
        assert restored["run_id"] == target_run_id
        assert restored["request"]["workspace_id"] == target_workspace_id
        source_completed = next(
            row for row in source_snapshot["tables"]["runs"] if row["run_id"] == run_id
        )
        assert (
            restored["storage_receipt"]["artifact_id"]
            == by_type[("artifacts", source_completed["result_artifact_id"])]
        )
        restored_error = services.runs.get(target_rejected_run_id)
        assert restored_error["workspace_id"] == target_workspace_id
        assert restored_error["run_id"] == target_rejected_run_id
        source_rejected = next(
            row
            for row in source_snapshot["tables"]["runs"]
            if row["run_id"] == rejected_run_id
        )
        assert (
            restored_error["error_storage_receipt"]["artifact_id"]
            == by_type[("artifacts", source_rejected["error_artifact_id"])]
        )

        imported_snapshot = services.metadata.export_workspace_snapshot(
            target_workspace_id
        )
        artifacts_by_id = {
            str(row["artifact_id"]): row
            for row in imported_snapshot["tables"]["artifacts"]
        }
        runs_by_id = {
            str(row["run_id"]): row for row in imported_snapshot["tables"]["runs"]
        }
        imported_operation_ids = {
            str(row["import_operation_id"])
            for row in imported_snapshot["tables"]["import_operations"]
        }
        imported_artifact_ids = set(artifacts_by_id)
        for source_operation in source_operations:
            mapped_operation_id = by_type[
                ("import_operations", source_operation["import_operation_id"])
            ]
            assert mapped_operation_id in imported_operation_ids
            imported_operation = next(
                row
                for row in imported_snapshot["tables"]["import_operations"]
                if row["import_operation_id"] == mapped_operation_id
            )
            assert imported_operation["workspace_id"] == target_workspace_id
        for receipt in imported_snapshot["tables"]["import_artifacts"]:
            assert receipt["import_operation_id"] in imported_operation_ids
            assert receipt["artifact_id"] in imported_artifact_ids
            artifact = artifacts_by_id[str(receipt["artifact_id"])]
            assert artifact["workspace_id"] == target_workspace_id
        assert len(imported_snapshot["tables"]["import_artifacts"]) == len(
            source_import_artifacts
        )
        for source_receipt in source_import_artifacts:
            source_pair = "\x00".join(
                (
                    str(source_receipt["import_operation_id"]),
                    str(source_receipt["artifact_id"]),
                )
            )
            target_pair = "\x00".join(
                (
                    by_type[
                        (
                            "import_operations",
                            source_receipt["import_operation_id"],
                        )
                    ],
                    by_type[("artifacts", source_receipt["artifact_id"])],
                )
            )
            assert by_type[("import_artifacts", source_pair)] == target_pair
        parameters_by_run: dict[str, list[dict[str, Any]]] = {}
        for parameter in imported_snapshot["tables"]["run_parameters"]:
            parameters_by_run.setdefault(str(parameter["run_id"]), []).append(parameter)
        for mapped_run_id in (
            target_run_id,
            target_idempotent_run_id,
            target_dataset_bound_run_id,
        ):
            run_row = runs_by_id[mapped_run_id]
            original_artifact = artifacts_by_id[
                str(run_row["original_request_artifact_id"])
            ]
            original_request = json.loads(
                services.artifacts.read_verified(original_artifact)
            )
            if "inputs" in original_request:
                canonical_request = {
                    "schema_version": "1.0",
                    "workspace_id": target_workspace_id,
                    "dataset_version_id": run_row["dataset_version_id"],
                    "tool_id": run_row["tool_id"],
                    "inputs": original_request["inputs"],
                    "rerun_of_run_id": run_row["rerun_of_run_id"],
                }
            else:
                canonical_request = {
                    "schema_version": "1.0",
                    "workspace_id": target_workspace_id,
                    "dataset_version_id": run_row["dataset_version_id"],
                    "tool_id": run_row["tool_id"],
                    "rerun_of_run_id": run_row["rerun_of_run_id"],
                    "variables": dict(original_request["variables"]),
                    "parameters": dict(original_request.get("parameters", {})),
                }
            assert (
                run_row["canonical_request_hash"]
                == hashlib.sha256(
                    json.dumps(
                        canonical_request, sort_keys=True, separators=(",", ":")
                    ).encode()
                ).hexdigest()
            )
        rejected_row = runs_by_id[target_rejected_run_id]
        assert (
            rejected_row["canonical_request_hash"]
            == rejected_row["original_request_hash"]
        )
        imported_claim = next(
            row
            for row in imported_snapshot["tables"]["idempotency_claims"]
            if row["run_id"] == target_idempotent_run_id
        )
        assert imported_claim["scope"] == f"runs:{target_workspace_id}"
        assert (
            imported_claim["canonical_request_hash"]
            == runs_by_id[target_idempotent_run_id]["canonical_request_hash"]
        )
        imported_claim_replay = services.runs.execute(
            {
                "workspace_id": target_workspace_id,
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [3.0, 4.0, 5.0], "population_mean": 4.0},
            },
            idempotency_key="portable-canonical-hash",
        )
        assert imported_claim_replay["run_id"] == target_idempotent_run_id

        target_relations = {
            str(row["duckdb_relation_key"])
            for table in ("dataset_versions", "run_inputs", "run_outputs")
            for row in imported_snapshot["tables"][table]
            if row.get("duckdb_relation_key") is not None
        }
        assert target_relations.isdisjoint(source_relations)
        for relation in target_relations:
            matching = next(
                row
                for table in ("dataset_versions", "run_inputs", "run_outputs")
                for row in imported_snapshot["tables"][table]
                if row.get("duckdb_relation_key") == relation
            )
            receipt = services.analytics.verify_relation(
                relation,
                expected_rows=int(
                    matching.get("row_count", matching.get("item_count", 0))
                ),
            )
            assert receipt["ok"] is True
            if receipt["registry_type"] == "run_input":
                assert {
                    row["run_id"]
                    for row in services.analytics.query_relation(relation, limit=500)
                } == {receipt["run_id"]}

        forbidden_identity_values = {
            workspace_id,
            run_id,
            rejected_run_id,
            version_id,
            *[
                str(row["import_operation_id"])
                for row in source_snapshot["tables"]["import_operations"]
            ],
            *[
                str(row["artifact_id"])
                for row in source_snapshot["tables"]["artifacts"]
            ],
        }

        def identity_values(value: object, key: str | None = None) -> set[str]:
            identity_keys = {
                "workspace_id",
                "run_id",
                "rerun_of_run_id",
                "dataset_version_id",
                "parent_version_id",
                "current_dataset_version_id",
                "artifact_id",
                "dataset_manifest_artifact_id",
                "import_operation_id",
            }
            if isinstance(value, dict):
                found: set[str] = set()
                for item_key, item in value.items():
                    found.update(identity_values(item, str(item_key)))
                return found
            if isinstance(value, list):
                found = set()
                for item in value:
                    found.update(identity_values(item, key))
                return found
            return {str(value)} if key in identity_keys and value is not None else set()

        for artifact in imported_snapshot["tables"]["artifacts"]:
            if (
                artifact["media_type"] != "application/json"
                or artifact["kind"] == "source"
            ):
                continue
            decoded = json.loads(services.artifacts.read_verified(artifact))
            assert identity_values(decoded).isdisjoint(forbidden_identity_values)

        workspace_manifest = artifacts_by_id[
            str(imported_snapshot["tables"]["workspaces"][0]["manifest_artifact_id"])
        ]
        workspace_manifest_payload = json.loads(
            services.artifacts.read_verified(workspace_manifest)
        )
        assert workspace_manifest_payload["workspace_id"] == target_workspace_id
        assert (
            workspace_manifest_payload["import_operation_id"] in imported_operation_ids
        )

        replay = services.portable.import_workspace(
            payload, idempotency_key="all-collisions"
        )
        assert replay == {**imported, "replayed": True}
        before = (
            services.metadata.table_counts(),
            services.analytics.registry_status(),
            set(services.artifacts.inventory()),
        )
        with pytest.raises(ValueError, match="conflict"):
            services.portable.import_workspace(payload, idempotency_key="new-key")
        assert (
            services.metadata.table_counts(),
            services.analytics.registry_status(),
            set(services.artifacts.inventory()),
        ) == before
    finally:
        services.close()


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
    "mutation",
    [
        "missing_source",
        "wrong_workspace_source",
        "missing_dataset",
        "wrong_workspace_dataset",
        "wrong_dataset_for_version",
        "missing_version",
        "wrong_workspace_version",
        "missing_artifact",
        "wrong_workspace_artifact",
        "missing_operation",
        "wrong_workspace_operation",
        "wrong_stage",
    ],
)
def test_fully_rehashed_provenance_mutants_fail_before_any_publication(
    tmp_path: Path, mutation: str
) -> None:
    source = ServiceContainer.build(settings_for(tmp_path / "source"))
    try:
        workspace_id, version_id, _ = populated(source)
        alternate = source.datasets.import_inline(
            workspace_id=workspace_id,
            name="Alternate dataset",
            records=[{"value": 1.0}],
        )
        export = source.portable.export_workspace(workspace_id)
        original = bundle_bytes(source, export["artifact_id"])
        members = tar_members(original)
        snapshot = json.loads(members["metadata/workspace.json"])
        tables = snapshot["tables"]
        operation = next(
            row
            for row in tables["import_operations"]
            if row["dataset_version_id"] == version_id
        )
        source_row = next(
            row
            for row in tables["sources"]
            if row["source_id"] == operation["source_id"]
        )
        dataset = next(
            row
            for row in tables["datasets"]
            if row["dataset_id"] == operation["dataset_id"]
        )
        version = next(
            row
            for row in tables["dataset_versions"]
            if row["dataset_version_id"] == operation["dataset_version_id"]
        )
        edge = next(
            row
            for row in tables["import_artifacts"]
            if row["import_operation_id"] == operation["import_operation_id"]
            and row["stage"] == "normalized"
        )
        artifact = next(
            row
            for row in tables["artifacts"]
            if row["artifact_id"] == edge["artifact_id"]
        )
        if mutation == "missing_source":
            operation["source_id"] = "src_missing"
        elif mutation == "wrong_workspace_source":
            source_row["workspace_id"] = "ws_wrong"
        elif mutation == "missing_dataset":
            operation["dataset_id"] = "ds_missing"
        elif mutation == "wrong_workspace_dataset":
            dataset["workspace_id"] = "ws_wrong"
        elif mutation == "wrong_dataset_for_version":
            operation["dataset_id"] = alternate["dataset_id"]
        elif mutation == "missing_version":
            operation["dataset_version_id"] = "dsv_missing"
        elif mutation == "wrong_workspace_version":
            version["workspace_id"] = "ws_wrong"
        elif mutation == "missing_artifact":
            edge["artifact_id"] = "art_missing"
        elif mutation == "wrong_workspace_artifact":
            artifact["workspace_id"] = "ws_wrong"
        elif mutation == "missing_operation":
            edge["import_operation_id"] = "imp_missing"
        elif mutation == "wrong_workspace_operation":
            operation["workspace_id"] = "ws_wrong"
        else:
            edge["stage"] = "source"
        hostile = rebuild_with_rehashed_member(
            original,
            "metadata/workspace.json",
            json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode(),
        )
    finally:
        source.close()

    target = ServiceContainer.build(settings_for(tmp_path / "target"))
    try:
        before = (
            target.metadata.table_counts(),
            target.analytics.registry_status(),
            set(target.artifacts.inventory()),
        )
        with pytest.raises(ValueError, match="provenance closure"):
            target.portable.import_workspace(
                hostile, idempotency_key=f"hostile-{mutation}"
            )
        assert (
            target.metadata.table_counts(),
            target.analytics.registry_status(),
            set(target.artifacts.inventory()),
        ) == before
    finally:
        target.close()


def test_fully_rehashed_bundle_with_artifact_receipt_contradiction_fails_closed(
    tmp_path: Path,
) -> None:
    source = ServiceContainer.build(settings_for(tmp_path / "source"))
    try:
        workspace_id, _, _ = populated(source)
        export = source.portable.export_workspace(workspace_id)
        original = bundle_bytes(source, export["artifact_id"])
        members = tar_members(original)
        snapshot = json.loads(members["metadata/workspace.json"])
        source_artifact = next(
            row for row in snapshot["tables"]["artifacts"] if row["kind"] == "source"
        )
        path = f"artifacts/{source_artifact['sha256']}"
        records = json.loads(members[path])
        records[0]["value"] = 8.5
        contradictory = rebuild_with_rehashed_member(
            original,
            path,
            json.dumps(records, sort_keys=True, separators=(",", ":")).encode(),
        )
    finally:
        source.close()

    target_settings = settings_for(tmp_path / "target")
    before = counts(target_settings)
    target = ServiceContainer.build(target_settings)
    try:
        with pytest.raises(ValueError, match="artifact.*metadata"):
            target.portable.import_workspace(
                contradictory, idempotency_key="contradictory-receipt"
            )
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


def test_source_mutation_aborts_export_without_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = ServiceContainer.build(settings_for(tmp_path / "source"))
    try:
        workspace_id, _, _ = populated(services)
        original = services.metadata.export_workspace_snapshot
        calls = 0

        def mutate_between_snapshots(workspace: str) -> dict[str, object]:
            nonlocal calls
            calls += 1
            snapshot = original(workspace)
            if calls == 2:
                snapshot = json.loads(json.dumps(snapshot))
                snapshot["tables"]["workspaces"][0]["description"] = "changed"
            return snapshot

        monkeypatch.setattr(
            services.metadata, "export_workspace_snapshot", mutate_between_snapshots
        )
        before = len(services.metadata.list_workspace_exports(workspace_id))
        with pytest.raises(RuntimeError, match="changed during export"):
            services.portable.export_workspace(workspace_id)
        assert len(services.metadata.list_workspace_exports(workspace_id)) == before
    finally:
        services.close()


def test_export_and_import_obey_shared_backup_barrier(tmp_path: Path) -> None:
    services = ServiceContainer.build(settings_for(tmp_path / "source"))
    try:
        workspace_id, _, _ = populated(services)
        entered = threading.Event()
        release = threading.Event()

        def hold_snapshot() -> None:
            with services.coordination.snapshot():
                entered.set()
                release.wait(timeout=5)

        with ThreadPoolExecutor(max_workers=2) as pool:
            held = pool.submit(hold_snapshot)
            assert entered.wait(timeout=2)
            with pytest.raises(TimeoutError, match="write barrier"):
                services.portable.export_workspace(workspace_id)
            release.set()
            held.result(timeout=2)
    finally:
        services.close()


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


def _artifact_backed_services(settings: Settings) -> ServiceContainer:
    from bms_stats_toolkit.persistence.analytics import AnalyticsStore

    services = ServiceContainer.build(settings)
    services.analytics.close()
    backed = AnalyticsStore(settings.duckdb_path, artifact_store=services.artifacts)
    services.analytics = backed
    services.datasets.analytics = backed
    services.runs.analytics = backed
    services.reconciler.analytics = backed
    services.recovery.analytics = backed
    services.portable.analytics = backed
    return services


def _physical_base_tables(services: ServiceContainer) -> set[str]:
    return {
        str(row[0])
        for row in services.analytics._connection.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema='main' AND table_type='BASE TABLE'"
        ).fetchall()
    }


def test_artifact_backed_workspace_bundle_roundtrip_creates_zero_physical_run_tables(
    tmp_path: Path,
) -> None:
    source = _artifact_backed_services(settings_for(tmp_path / "source"))
    try:
        workspace_id, version_id, run_id = populated(source)
        source_tables = _physical_base_tables(source)
        assert not any(name.startswith(("ri_", "ro_")) for name in source_tables)
        assert len(source_tables) == 4 + source.analytics.registry_status()["datasets"]

        first = source.portable.export_workspace(workspace_id)
        first_bytes = bundle_bytes(source, first["artifact_id"])
        second = source.portable.export_workspace(workspace_id)
        assert bundle_bytes(source, second["artifact_id"]) == first_bytes

        members = tar_members(first_bytes)
        manifest = json.loads(members["manifest.json"])
        assert manifest["schema_version"] == "1.0"
        relations_json = json.loads(members["metadata/relations.json"])
        run_input_descriptors = [
            item for item in relations_json if item["registry_type"] == "run_input"
        ]
        assert run_input_descriptors
        for descriptor in run_input_descriptors:
            assert "storage_mode" not in descriptor
            assert "parquet_sha256" not in descriptor

        self_imported = source.portable.import_workspace(
            first_bytes, idempotency_key="artifact-backed-self-import"
        )
        assert self_imported["status"] == "completed"
        assert self_imported["workspace_id"] != workspace_id
        after_self_tables = _physical_base_tables(source)
        assert not any(name.startswith(("ri_", "ro_")) for name in after_self_tables)
        assert (
            len(after_self_tables) == 4 + source.analytics.registry_status()["datasets"]
        )
        assert source.analytics.integrity_status()["ok"] is True
    finally:
        source.close()

    target = _artifact_backed_services(settings_for(tmp_path / "target"))
    try:
        imported = target.portable.import_workspace(
            first_bytes, idempotency_key="artifact-backed-roundtrip"
        )
        assert imported["status"] == "completed"
        assert imported["workspace_id"] == workspace_id
        target_tables = _physical_base_tables(target)
        assert not any(name.startswith(("ri_", "ro_")) for name in target_tables)
        assert len(target_tables) == 4 + target.analytics.registry_status()["datasets"]
        assert target.analytics.integrity_status()["ok"] is True

        non_artifact = int(
            target.analytics._connection.execute(
                "SELECT count(*) FROM bms_run_input_registry "
                "WHERE storage_mode != 'parquet_artifact' OR parquet_sha256 IS NULL"
            ).fetchone()[0]
        ) + int(
            target.analytics._connection.execute(
                "SELECT count(*) FROM bms_run_output_registry "
                "WHERE storage_mode != 'parquet_artifact' OR parquet_sha256 IS NULL"
            ).fetchone()[0]
        )
        assert non_artifact == 0

        for item in target.metadata.list_run_inputs(run_id):
            rows = target.analytics.query_relation(
                item["duckdb_relation_key"], limit=50
            )
            assert len(rows) == int(item["item_count"])
        assert target.datasets.preview(version_id)["rows"]
    finally:
        target.close()
