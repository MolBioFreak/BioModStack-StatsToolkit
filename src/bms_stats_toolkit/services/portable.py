"""Secure deterministic portable workspace bundle export and import."""

from __future__ import annotations

import copy
import hashlib
from io import BytesIO
import json
import tarfile
from typing import Any, Mapping

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.persistence.analytics import AnalyticsStore
from bms_stats_toolkit.persistence.artifacts import ArtifactStore
from bms_stats_toolkit.persistence.metadata import MetadataStore, canonical_json, new_id
from bms_stats_toolkit.services.coordination import MutationGate


FORMAT = "bms-stats-workspace"
SCHEMA_VERSION = "1.0"
MANIFEST_KEYS = {
    "format",
    "schema_version",
    "source_workspace_id",
    "build_identity",
    "members",
}
MEMBER_KEYS = {"path", "sha256", "byte_count", "semantic_role", "owners"}
OWNER_KEYS = {"entity_type", "id"}
ID_FIELDS = {
    "workspaces": ("workspace_id",),
    "sources": ("source_id",),
    "datasets": ("dataset_id",),
    "dataset_versions": ("dataset_version_id",),
    "columns": ("column_record_id",),
    "runs": ("run_id",),
    "artifacts": ("artifact_id",),
    "import_operations": ("import_operation_id",),
    "import_artifacts": ("import_operation_id", "artifact_id"),
    "run_events": ("event_id",),
    "audit_records": ("audit_id",),
}
REFERENCE_ENTITIES = {
    "workspace_id": "workspaces",
    "source_id": "sources",
    "dataset_id": "datasets",
    "dataset_version_id": "dataset_versions",
    "current_version_id": "dataset_versions",
    "current_dataset_version_id": "dataset_versions",
    "parent_version_id": "dataset_versions",
    "parent_dataset_version_id": "dataset_versions",
    "child_dataset_version_id": "dataset_versions",
    "rerun_of_run_id": "runs",
    "run_id": "runs",
    "artifact_id": "artifacts",
    "import_operation_id": "import_operations",
    "manifest_artifact_id": "artifacts",
    "schema_artifact_id": "artifacts",
    "parquet_artifact_id": "artifacts",
    "original_request_artifact_id": "artifacts",
    "normalized_request_artifact_id": "artifacts",
    "result_artifact_id": "artifacts",
    "error_artifact_id": "artifacts",
    "row_locator_artifact_id": "artifacts",
    "dataset_manifest_artifact_id": "artifacts",
    "event_id": "run_events",
    "audit_id": "audit_records",
    "column_record_id": "columns",
    "parent_column_record_id": "columns",
    "child_column_record_id": "columns",
}


def _json_bytes(value: object) -> bytes:
    return canonical_json(value).encode("utf-8")


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _owner(entity_type: str, durable_id: str) -> dict[str, str]:
    return {"entity_type": entity_type, "id": durable_id}


def _member(
    path: str, payload: bytes, role: str, owners: list[dict[str, str]]
) -> dict[str, Any]:
    return {
        "path": path,
        "sha256": _sha256(payload),
        "byte_count": len(payload),
        "semantic_role": role,
        "owners": sorted(owners, key=canonical_json),
    }


def _archive(manifest: bytes, payloads: Mapping[str, bytes]) -> bytes:
    stream = BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for path, payload in [("manifest.json", manifest), *sorted(payloads.items())]:
            info = tarfile.TarInfo(path)
            info.size = len(payload)
            info.mode = 0o600
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            archive.addfile(info, BytesIO(payload))
    return stream.getvalue()


class PortableWorkspaceService:
    """Coordinates portable bundles across SQLite, DuckDB, and immutable objects."""

    def __init__(
        self,
        *,
        settings: Settings,
        metadata: MetadataStore,
        analytics: AnalyticsStore,
        artifacts: ArtifactStore,
        coordination: MutationGate,
    ) -> None:
        self.settings = settings
        self.metadata = metadata
        self.analytics = analytics
        self.artifacts = artifacts
        self.coordination = coordination

    @staticmethod
    def _relation_descriptor(receipt: Mapping[str, Any]) -> dict[str, Any]:
        common = {
            "registry_type": receipt["registry_type"],
            "relation_name": receipt["relation_name"],
            "row_count": receipt["row_count"],
            "schema_fingerprint": receipt["schema_fingerprint"],
            "content_fingerprint": receipt["content_fingerprint"],
        }
        if receipt["registry_type"] == "dataset":
            return {
                **common,
                "dataset_version_id": receipt["dataset_version_id"],
                "workspace_id": receipt["workspace_id"],
                "column_count": receipt["column_count"],
                "parquet_sha256": receipt["parquet_sha256"],
            }
        if receipt["registry_type"] == "run_input":
            return {
                **common,
                "run_id": receipt["run_id"],
                "logical_role": receipt["logical_role"],
                "source_dataset_version_id": receipt["source_dataset_version_id"],
            }
        return {
            **common,
            "run_id": receipt["run_id"],
            "output_name": receipt["output_name"],
            "output_type": receipt["output_type"],
            "parquet_sha256": receipt["parquet_sha256"],
        }

    @staticmethod
    def _relation_owners(descriptor: Mapping[str, Any]) -> list[dict[str, str]]:
        if descriptor["registry_type"] == "dataset":
            return [_owner("dataset_version", str(descriptor["dataset_version_id"]))]
        if descriptor["registry_type"] == "run_input":
            return [
                _owner("run", str(descriptor["run_id"])),
                _owner("run_input", str(descriptor["logical_role"])),
            ]
        return [
            _owner("run", str(descriptor["run_id"])),
            _owner("run_output", str(descriptor["output_name"])),
        ]

    def _export_relation_inventory(
        self, snapshot: Mapping[str, Any]
    ) -> tuple[list[dict[str, Any]], dict[str, bytes]]:
        tables = snapshot["tables"]
        candidates: dict[str, int] = {}
        for version in tables["dataset_versions"]:
            candidates[str(version["duckdb_relation_key"])] = int(version["row_count"])
        for relation in (*tables["run_inputs"], *tables["run_outputs"]):
            key = relation["duckdb_relation_key"]
            if key is not None:
                candidates[str(key)] = int(relation["item_count"])
        descriptors: list[dict[str, Any]] = []
        payloads: dict[str, bytes] = {}
        for relation, expected_rows in sorted(candidates.items()):
            receipt = self.analytics.verify_relation(
                relation, expected_rows=expected_rows
            )
            if not receipt["ok"]:
                raise RuntimeError("workspace relation failed export verification")
            descriptor = self._relation_descriptor(receipt)
            descriptors.append(descriptor)
            payloads[f"relations/{relation}.parquet"] = (
                self.analytics.export_relation_parquet(relation)
            )
        return sorted(descriptors, key=canonical_json), payloads

    def export_workspace(self, workspace_id: str) -> dict[str, Any]:
        with self.coordination.mutation():
            with self.artifacts.completion_guard(), self.analytics.completion_guard():
                snapshot = self.metadata.export_workspace_snapshot(workspace_id)
                relation_descriptors, relation_payloads = (
                    self._export_relation_inventory(snapshot)
                )
                payloads: dict[str, bytes] = {
                    "metadata/workspace.json": _json_bytes(snapshot),
                    "metadata/relations.json": _json_bytes(relation_descriptors),
                    **relation_payloads,
                }
                artifact_owners: dict[str, list[dict[str, str]]] = {}
                for artifact in snapshot["tables"]["artifacts"]:
                    digest = str(artifact["sha256"])
                    expected_relative = f"sha256/{digest[:2]}/{digest}"
                    if artifact["relative_path"] != expected_relative:
                        raise RuntimeError(
                            "workspace artifact receipt path is not canonical"
                        )
                    data = self.artifacts.read_verified(artifact)
                    if len(data) != artifact["size_bytes"] or _sha256(data) != digest:
                        raise RuntimeError(
                            "workspace artifact failed export verification"
                        )
                    path = f"artifacts/{digest}"
                    prior = payloads.setdefault(path, data)
                    if prior != data:
                        raise RuntimeError("artifact digest collision detected")
                    artifact_owners.setdefault(path, []).append(
                        _owner("artifact", str(artifact["artifact_id"]))
                    )
                members = [
                    _member(
                        "metadata/workspace.json",
                        payloads["metadata/workspace.json"],
                        "workspace_metadata",
                        [_owner("workspace", workspace_id)],
                    ),
                    _member(
                        "metadata/relations.json",
                        payloads["metadata/relations.json"],
                        "relation_receipts",
                        [_owner("workspace", workspace_id)],
                    ),
                ]
                by_relation = {
                    str(item["relation_name"]): item for item in relation_descriptors
                }
                for path, data in sorted(relation_payloads.items()):
                    relation = path.removeprefix("relations/").removesuffix(".parquet")
                    members.append(
                        _member(
                            path,
                            data,
                            "duckdb_relation",
                            self._relation_owners(by_relation[relation]),
                        )
                    )
                for path, owners in sorted(artifact_owners.items()):
                    members.append(
                        _member(path, payloads[path], "immutable_artifact", owners)
                    )
                members.sort(key=lambda item: str(item["path"]))
                manifest_object = {
                    "format": FORMAT,
                    "schema_version": SCHEMA_VERSION,
                    "source_workspace_id": workspace_id,
                    "build_identity": {
                        "source_revision": self.settings.source_revision,
                        "image_digest": self.settings.image_digest,
                    },
                    "members": members,
                }
                manifest = _json_bytes(manifest_object)
                bundle = _archive(manifest, payloads)
                if len(bundle) > self.settings.max_upload_bytes:
                    raise ValueError("portable bundle exceeds configured upload limit")
                final_snapshot = self.metadata.export_workspace_snapshot(workspace_id)
                if _json_bytes(final_snapshot) != payloads["metadata/workspace.json"]:
                    raise RuntimeError("workspace changed during export")
                digest = _sha256(bundle)
                preexisting = self.artifacts.contains_digest(digest)
                receipt = self.artifacts.put_bytes(
                    bundle,
                    kind="workspace_bundle",
                    media_type="application/vnd.bms-stats-workspace",
                )
                try:
                    result = self.metadata.record_workspace_export(
                        workspace_id=workspace_id,
                        artifact=receipt.as_record(workspace_id=workspace_id),
                        bundle_sha256=digest,
                        manifest_sha256=_sha256(manifest),
                    )
                except Exception:
                    if not preexisting:
                        self.artifacts.delete_digest(digest)
                    raise
                result["download_url"] = f"/api/v1/artifacts/{receipt.artifact_id}"
                return result

    @staticmethod
    def _safe_member_path(path: object) -> str:
        if not isinstance(path, str) or not path or "\x00" in path or "\\" in path:
            raise ValueError("portable bundle member path is unsafe")
        if path.startswith("/") or "//" in path:
            raise ValueError("portable bundle member path is unsafe")
        parts = path.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise ValueError("portable bundle member path is unsafe")
        return path

    def _read_bundle(self, bundle: bytes) -> tuple[dict[str, Any], dict[str, bytes]]:
        if len(bundle) > self.settings.max_upload_bytes:
            raise ValueError("portable bundle exceeds configured upload limit")
        if bundle.startswith((b"\x1f\x8b", b"BZh", b"\xfd7zXZ", b"PK\x03\x04")):
            raise ValueError("portable bundle compression is unsupported")
        try:
            archive = tarfile.open(fileobj=BytesIO(bundle), mode="r:")
        except tarfile.TarError as exc:
            raise ValueError(
                "portable bundle is not an uncompressed tar archive"
            ) from exc
        with archive:
            members = archive.getmembers()
            if not 1 <= len(members) <= self.settings.max_archive_members:
                raise ValueError(
                    "portable bundle member count exceeds configured limit"
                )
            names: set[str] = set()
            payloads: dict[str, bytes] = {}
            aggregate = 0
            for member in members:
                name = self._safe_member_path(member.name)
                if name in names:
                    raise ValueError("portable bundle contains duplicate members")
                names.add(name)
                if member.type != tarfile.REGTYPE or not member.isfile():
                    raise ValueError(
                        "portable bundle contains a link or special member"
                    )
                if (
                    member.size < 0
                    or member.size > self.settings.max_decompressed_bytes
                ):
                    raise ValueError("portable bundle member exceeds configured limit")
                aggregate += member.size
                if aggregate > self.settings.max_decompressed_bytes:
                    raise ValueError(
                        "portable bundle aggregate exceeds configured limit"
                    )
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise ValueError("portable bundle member cannot be read")
                data = extracted.read(member.size + 1)
                if len(data) != member.size:
                    raise ValueError("portable bundle member size is inconsistent")
                payloads[name] = data
        if "manifest.json" not in payloads:
            raise ValueError("portable bundle manifest is missing")
        try:
            manifest = json.loads(payloads["manifest.json"])
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("portable bundle manifest is invalid JSON") from exc
        if (
            not isinstance(manifest, dict)
            or _json_bytes(manifest) != payloads["manifest.json"]
        ):
            raise ValueError("portable bundle manifest is not canonical JSON")
        return manifest, payloads

    def _validate_bundle(
        self, bundle: bytes
    ) -> tuple[
        dict[str, Any],
        dict[str, bytes],
        dict[str, Any],
        list[dict[str, Any]],
    ]:
        manifest, payloads = self._read_bundle(bundle)
        if (
            set(manifest) != MANIFEST_KEYS
            or manifest.get("format") != FORMAT
            or manifest.get("schema_version") != SCHEMA_VERSION
            or not isinstance(manifest.get("source_workspace_id"), str)
            or not isinstance(manifest.get("members"), list)
            or set(manifest.get("build_identity", {}))
            != {"source_revision", "image_digest"}
        ):
            raise ValueError("portable bundle manifest schema or version is invalid")
        declared: dict[str, dict[str, Any]] = {}
        paths: list[str] = []
        for item in manifest["members"]:
            if not isinstance(item, dict) or set(item) != MEMBER_KEYS:
                raise ValueError("portable bundle member receipt schema is invalid")
            path = self._safe_member_path(item["path"])
            owners = item["owners"]
            if (
                path == "manifest.json"
                or path in declared
                or not isinstance(item["byte_count"], int)
                or item["byte_count"] < 0
                or not isinstance(item["semantic_role"], str)
                or not item["semantic_role"]
                or not isinstance(owners, list)
                or not owners
                or any(
                    not isinstance(owner, dict) or set(owner) != OWNER_KEYS
                    for owner in owners
                )
            ):
                raise ValueError("portable bundle member receipt is invalid")
            if owners != sorted(owners, key=canonical_json):
                raise ValueError("portable bundle member owners are not canonical")
            declared[path] = item
            paths.append(path)
        if paths != sorted(paths) or set(payloads) != {"manifest.json", *declared}:
            raise ValueError(
                "portable bundle has duplicate, extra, missing, or unordered members"
            )
        for path, item in declared.items():
            data = payloads[path]
            if (
                len(data) != item["byte_count"]
                or not isinstance(item["sha256"], str)
                or _sha256(data) != item["sha256"]
            ):
                raise ValueError("portable bundle member hash or size is invalid")
        for required in ("metadata/workspace.json", "metadata/relations.json"):
            if required not in declared:
                raise ValueError("portable bundle required metadata is missing")
        try:
            snapshot = json.loads(payloads["metadata/workspace.json"])
            relations = json.loads(payloads["metadata/relations.json"])
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("portable bundle metadata is invalid JSON") from exc
        if (
            not isinstance(snapshot, dict)
            or _json_bytes(snapshot) != payloads["metadata/workspace.json"]
            or not isinstance(relations, list)
            or _json_bytes(relations) != payloads["metadata/relations.json"]
        ):
            raise ValueError("portable bundle metadata is not canonical JSON")
        self.metadata.validate_portable_snapshot(snapshot)
        source_workspace = str(snapshot["tables"]["workspaces"][0]["workspace_id"])
        if source_workspace != manifest["source_workspace_id"]:
            raise ValueError(
                "portable bundle workspace provenance contradicts manifest"
            )
        expected_artifact_owners: dict[str, list[dict[str, str]]] = {}
        for artifact in snapshot["tables"]["artifacts"]:
            digest = str(artifact["sha256"])
            path = f"artifacts/{digest}"
            if artifact["relative_path"] != f"sha256/{digest[:2]}/{digest}":
                raise ValueError("portable bundle artifact path receipt is invalid")
            if (
                path not in declared
                or declared[path]["semantic_role"] != "immutable_artifact"
            ):
                raise ValueError("portable bundle artifact member is missing")
            data = payloads[path]
            if (
                artifact["sha256"] != _sha256(data)
                or artifact["size_bytes"] != len(data)
                or declared[path]["sha256"] != artifact["sha256"]
                or declared[path]["byte_count"] != artifact["size_bytes"]
            ):
                raise ValueError(
                    "portable bundle artifact receipt contradicts verified metadata member"
                )
            expected_artifact_owners.setdefault(path, []).append(
                _owner("artifact", str(artifact["artifact_id"]))
            )
        for path, owners in expected_artifact_owners.items():
            if declared[path]["owners"] != sorted(owners, key=canonical_json):
                raise ValueError(
                    "portable bundle artifact ownership contradicts metadata"
                )
        if set(path for path in declared if path.startswith("artifacts/")) != set(
            expected_artifact_owners
        ):
            raise ValueError("portable bundle contains an unreferenced artifact")
        if relations != sorted(relations, key=canonical_json):
            raise ValueError("portable bundle relation receipts are not canonical")
        relation_pairs: list[tuple[Mapping[str, Any], bytes]] = []
        for descriptor in relations:
            if not isinstance(descriptor, dict):
                raise ValueError("portable bundle relation receipt is invalid")
            relation = str(descriptor.get("relation_name", ""))
            path = f"relations/{relation}.parquet"
            if (
                path not in declared
                or declared[path]["semantic_role"] != "duckdb_relation"
            ):
                raise ValueError("portable bundle relation member is missing")
            if declared[path]["owners"] != sorted(
                self._relation_owners(descriptor), key=canonical_json
            ):
                raise ValueError(
                    "portable bundle relation ownership contradicts receipt"
                )
            relation_pairs.append((descriptor, payloads[path]))
        if set(path for path in declared if path.startswith("relations/")) != {
            f"relations/{item['relation_name']}.parquet" for item in relations
        }:
            raise ValueError("portable bundle contains an unreferenced relation")
        self.analytics.import_portable_relations(
            relation_pairs,
            max_relation_bytes=self.settings.max_decompressed_bytes,
            validate_only=True,
        )
        return manifest, payloads, snapshot, relations

    @staticmethod
    def _relation_name(descriptor: Mapping[str, Any]) -> str:
        registry_type = str(descriptor["registry_type"])
        if registry_type == "dataset":
            prefix = "ds"
            identity = (str(descriptor["dataset_version_id"]),)
        elif registry_type == "run_input":
            prefix = "ri"
            identity = (str(descriptor["run_id"]), str(descriptor["logical_role"]))
        elif registry_type == "run_output":
            prefix = "ro"
            identity = (str(descriptor["run_id"]), str(descriptor["output_name"]))
        else:
            raise ValueError("portable bundle relation registry type is invalid")
        digest = hashlib.sha256("\x00".join(identity).encode()).hexdigest()[:24]
        return f"{prefix}_{digest}"

    @staticmethod
    def _collision_id(
        entity_type: str, source_id: str, bundle_sha256: str, counter: int
    ) -> str:
        prefix = source_id.split("_", 1)[0]
        digest = hashlib.sha256(
            f"{bundle_sha256}\x00{entity_type}\x00{source_id}\x00{counter}".encode()
        ).hexdigest()[:24]
        return f"{prefix}_imp_{digest}"

    def _assign_collision_mapping(
        self,
        mappings: dict[str, dict[str, str]],
        allocated: dict[str, set[str]],
        *,
        entity_type: str,
        source_id: str,
        bundle_sha256: str,
        forbidden: set[str] | None = None,
    ) -> None:
        forbidden = forbidden or set()
        counter = 0
        while counter < 1000:
            candidate = self._collision_id(
                entity_type, source_id, bundle_sha256, counter
            )
            if (
                candidate not in forbidden
                and candidate not in allocated[entity_type]
                and not self.metadata.portable_identity_exists(entity_type, candidate)
            ):
                mappings[entity_type][source_id] = candidate
                allocated[entity_type].add(candidate)
                return
            counter += 1
        raise RuntimeError("portable identity collision space is exhausted")

    def _plan_mappings(
        self,
        snapshot: Mapping[str, Any],
        relations: list[dict[str, Any]],
        *,
        source_workspace_id: str,
        target_workspace_id: str,
        bundle_sha256: str,
    ) -> dict[str, dict[str, str]]:
        durable_fields = {
            entity: fields[0]
            for entity, fields in ID_FIELDS.items()
            if len(fields) == 1
        }
        mappings: dict[str, dict[str, str]] = {entity: {} for entity in durable_fields}
        allocated: dict[str, set[str]] = {entity: set() for entity in durable_fields}
        for entity_type, field in durable_fields.items():
            for row in snapshot["tables"][entity_type]:
                source_id = str(row[field])
                target_id = (
                    target_workspace_id if entity_type == "workspaces" else source_id
                )
                mappings[entity_type][source_id] = target_id
                allocated[entity_type].add(target_id)

        for entity_type, field in durable_fields.items():
            if entity_type == "workspaces":
                continue
            for row in snapshot["tables"][entity_type]:
                source_id = str(row[field])
                if self.metadata.portable_identity_exists(entity_type, source_id):
                    allocated[entity_type].discard(source_id)
                    self._assign_collision_mapping(
                        mappings,
                        allocated,
                        entity_type=entity_type,
                        source_id=source_id,
                        bundle_sha256=bundle_sha256,
                    )

        # DuckDB relation names are durable identities too. A relation-only
        # collision deterministically remaps its owning SQLite identity so all
        # generated names and references remain one coherent graph.
        for _ in range(1000):
            changed = False
            for source_descriptor in relations:
                descriptor = self._rewrite_json(source_descriptor, mappings, {})
                assert isinstance(descriptor, dict)
                relation = self._relation_name(descriptor)
                if not self.analytics.relation_registered(relation):
                    continue
                if descriptor["registry_type"] == "dataset":
                    entity_type = "dataset_versions"
                    source_id = str(source_descriptor["dataset_version_id"])
                else:
                    entity_type = "runs"
                    source_id = str(source_descriptor["run_id"])
                current_target = mappings[entity_type][source_id]
                allocated[entity_type].discard(current_target)
                self._assign_collision_mapping(
                    mappings,
                    allocated,
                    entity_type=entity_type,
                    source_id=source_id,
                    bundle_sha256=bundle_sha256,
                    forbidden={current_target},
                )
                changed = True
            if not changed:
                return mappings
        raise RuntimeError(
            "portable relation collision reconciliation did not converge"
        )

    @staticmethod
    def _flat_replacements(
        mappings: Mapping[str, Mapping[str, str]],
    ) -> dict[str, str]:
        replacements: dict[str, str] = {}
        for entity_mappings in mappings.values():
            for source, target in entity_mappings.items():
                prior = replacements.setdefault(source, target)
                if prior != target:
                    raise ValueError(
                        "portable identity classes contain ambiguous values"
                    )
        return replacements

    @classmethod
    def _rewrite_json(
        cls,
        value: object,
        mappings: Mapping[str, Mapping[str, str]],
        relation_mappings: Mapping[str, str],
        key: str | None = None,
    ) -> object:
        if isinstance(value, dict):
            return {
                item_key: cls._rewrite_json(
                    item, mappings, relation_mappings, str(item_key)
                )
                for item_key, item in value.items()
            }
        if isinstance(value, list):
            return [
                cls._rewrite_json(item, mappings, relation_mappings, key)
                for item in value
            ]
        if not isinstance(value, str):
            return value
        entity_type = REFERENCE_ENTITIES.get(key or "")
        if entity_type is not None:
            return mappings.get(entity_type, {}).get(value, value)
        if key in {"relation", "relation_name", "duckdb_relation_key"}:
            return relation_mappings.get(value, value)
        replacements = cls._flat_replacements(mappings)
        if key == "scope":
            for source, target in mappings.get("workspaces", {}).items():
                if value == f"runs:{source}":
                    return f"runs:{target}"
        if key == "entity_id":
            return replacements.get(value, value)
        if key in {"row_locator", "parent_row_locator", "child_row_locator"}:
            for source, target in mappings.get("runs", {}).items():
                if value.startswith(source + ":"):
                    return target + value[len(source) :]
        return value

    def _apply_mappings(
        self,
        snapshot: dict[str, Any],
        relations: list[dict[str, Any]],
        mappings: Mapping[str, Mapping[str, str]],
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        rewritten_relations: list[dict[str, Any]] = []
        relation_mappings: dict[str, str] = {}
        for source in relations:
            rewritten = self._rewrite_json(source, mappings, {})
            assert isinstance(rewritten, dict)
            target_relation = self._relation_name(rewritten)
            relation_mappings[str(source["relation_name"])] = target_relation
            rewritten["relation_name"] = target_relation
            rewritten_relations.append(rewritten)

        for table_rows in snapshot["tables"].values():
            for row in table_rows:
                for field, current in list(row.items()):
                    if current is None:
                        continue
                    if field.endswith("_json"):
                        try:
                            decoded = json.loads(str(current))
                        except json.JSONDecodeError as exc:
                            raise ValueError(
                                "portable metadata contains invalid canonical JSON"
                            ) from exc
                        row[field] = canonical_json(
                            self._rewrite_json(decoded, mappings, relation_mappings)
                        )
                        continue
                    row[field] = self._rewrite_json(
                        current, mappings, relation_mappings, field
                    )
        return sorted(rewritten_relations, key=canonical_json), relation_mappings

    @staticmethod
    def _mappings(
        mappings: Mapping[str, Mapping[str, str]],
        snapshot: Mapping[str, Any],
    ) -> list[dict[str, str]]:
        records = [
            {
                "entity_type": entity_type,
                "source_id": source_id,
                "target_id": target_id,
            }
            for entity_type, entity_mappings in mappings.items()
            for source_id, target_id in entity_mappings.items()
        ]
        for entity_type, fields in ID_FIELDS.items():
            if len(fields) == 1:
                continue
            for row in snapshot["tables"][entity_type]:
                source_parts = [str(row[field]) for field in fields]
                target_parts = []
                for field, source in zip(fields, source_parts, strict=True):
                    reference_type = REFERENCE_ENTITIES.get(field)
                    if reference_type is None:
                        raise ValueError(
                            "portable composite identity has an unknown reference class"
                        )
                    target_parts.append(mappings[reference_type].get(source, source))
                records.append(
                    {
                        "entity_type": entity_type,
                        "source_id": "\x00".join(source_parts),
                        "target_id": "\x00".join(target_parts),
                    }
                )
        return sorted(records, key=canonical_json)

    def _target_workspace_id(self, source: str, bundle_sha256: str) -> str:
        existing = self.metadata.get_workspace(source)
        if existing is None:
            return source
        if source == "ws_default":
            snapshot = self.metadata.export_workspace_snapshot(source)
            if not any(
                snapshot["tables"][table]
                for table in ("sources", "datasets", "runs", "artifacts")
            ):
                return source
        return f"ws_imp_{bundle_sha256[:24]}"

    @staticmethod
    def _rewrite_embedded_receipts(
        value: object, artifacts: Mapping[str, Mapping[str, Any]]
    ) -> object:
        if isinstance(value, list):
            return [
                PortableWorkspaceService._rewrite_embedded_receipts(item, artifacts)
                for item in value
            ]
        if not isinstance(value, dict):
            return value
        rewritten = {
            key: PortableWorkspaceService._rewrite_embedded_receipts(item, artifacts)
            for key, item in value.items()
        }
        artifact_id = rewritten.get("artifact_id")
        receipt = artifacts.get(str(artifact_id)) if artifact_id is not None else None
        if receipt is not None:
            for field in ("sha256", "relative_path", "size_bytes"):
                if field in rewritten:
                    rewritten[field] = receipt[field]
            if "byte_size" in rewritten:
                rewritten["byte_size"] = receipt["size_bytes"]
        return rewritten

    def _rewrite_relation_payloads(
        self,
        snapshot: dict[str, Any],
        source_relations: list[dict[str, Any]],
        relations: list[dict[str, Any]],
        payloads: Mapping[str, bytes],
        replacements: Mapping[str, str],
    ) -> tuple[list[dict[str, Any]], dict[str, bytes]]:
        rewritten: list[dict[str, Any]] = []
        relation_payloads: dict[str, bytes] = {}
        for source, target in zip(source_relations, relations, strict=True):
            source_relation = str(source["relation_name"])
            data, receipt = self.analytics.remap_portable_relation(
                target,
                payloads[f"relations/{source_relation}.parquet"],
                replacements,
            )
            target_relation = str(receipt["relation_name"])
            relation_payloads[target_relation] = data
            rewritten.append(receipt)

        by_relation = {str(item["relation_name"]): item for item in rewritten}
        for table in ("dataset_versions", "run_inputs", "run_outputs"):
            for row in snapshot["tables"][table]:
                relation = row.get("duckdb_relation_key")
                if relation is None:
                    continue
                receipt = by_relation[str(relation)]
                if "schema_fingerprint" in row:
                    row["schema_fingerprint"] = receipt["schema_fingerprint"]
                if "content_fingerprint" in row:
                    row["content_fingerprint"] = receipt["content_fingerprint"]
                if table == "dataset_versions":
                    row["row_count"] = receipt["row_count"]
                    row["column_count"] = receipt["column_count"]
                else:
                    row["item_count"] = receipt["row_count"]
        return sorted(rewritten, key=canonical_json), relation_payloads

    def _rewrite_artifact_payloads(
        self,
        snapshot: dict[str, Any],
        payloads: Mapping[str, bytes],
        mappings: Mapping[str, Mapping[str, str]],
        relation_mappings: Mapping[str, str],
    ) -> dict[str, bytes]:
        replacements = self._flat_replacements(mappings)
        remapped_runs = {
            target
            for source, target in mappings.get("runs", {}).items()
            if source != target
        }
        rows = snapshot["tables"]["artifacts"]
        json_values: dict[str, object] = {}
        artifact_payloads: dict[str, bytes] = {}
        for row in rows:
            old_digest = str(row["sha256"])
            data = payloads[f"artifacts/{old_digest}"]
            artifact_id = str(row["artifact_id"])
            if row["media_type"] == "application/json" and row["kind"] != "source":
                try:
                    decoded = json.loads(data)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValueError("portable JSON artifact is invalid") from exc
                json_values[artifact_id] = self._rewrite_json(
                    decoded, mappings, relation_mappings
                )
            elif (
                row["media_type"] == "application/vnd.apache.parquet"
                and row.get("run_id") in remapped_runs
            ):
                data = self.analytics.remap_portable_parquet(data, replacements)
            digest = _sha256(data)
            row["sha256"] = digest
            row["relative_path"] = f"sha256/{digest[:2]}/{digest}"
            row["size_bytes"] = len(data)
            prior = artifact_payloads.setdefault(digest, data)
            if prior != data:
                raise RuntimeError("portable artifact digest collision detected")

        by_id = {str(row["artifact_id"]): row for row in rows}
        for _ in range(len(json_values) + 2):
            changed = False
            next_payloads: dict[str, bytes] = {}
            for artifact_id, value in json_values.items():
                rewritten = self._rewrite_embedded_receipts(value, by_id)
                data = _json_bytes(rewritten)
                next_payloads[artifact_id] = data
            for artifact_id, data in next_payloads.items():
                row = by_id[artifact_id]
                digest = _sha256(data)
                if row["sha256"] != digest or row["size_bytes"] != len(data):
                    changed = True
                row["sha256"] = digest
                row["relative_path"] = f"sha256/{digest[:2]}/{digest}"
                row["size_bytes"] = len(data)
                json_values[artifact_id] = json.loads(data)
            if not changed:
                for artifact_id, data in next_payloads.items():
                    digest = str(by_id[artifact_id]["sha256"])
                    prior = artifact_payloads.setdefault(digest, data)
                    if prior != data:
                        raise RuntimeError(
                            "portable artifact digest collision detected"
                        )
                break
        else:
            raise ValueError("portable artifact receipt graph is cyclic")

        # Remove superseded intermediate payload keys and prove one digest maps
        # to exactly one immutable byte sequence.
        final_payloads: dict[str, bytes] = {}
        for row in rows:
            artifact_id = str(row["artifact_id"])
            if artifact_id in json_values:
                data = _json_bytes(json_values[artifact_id])
            else:
                data = artifact_payloads[str(row["sha256"])]
            digest = _sha256(data)
            if digest != row["sha256"] or len(data) != row["size_bytes"]:
                raise RuntimeError("portable artifact rewrite receipt mismatch")
            prior = final_payloads.setdefault(digest, data)
            if prior != data:
                raise RuntimeError("portable artifact digest collision detected")
        return final_payloads

    @staticmethod
    def _synchronize_canonical_request_hashes(
        snapshot: dict[str, Any], artifact_payloads: Mapping[str, bytes]
    ) -> None:
        """Rebind canonical request hashes to the remapped request identities."""
        tables = snapshot["tables"]
        artifacts = {str(row["artifact_id"]): row for row in tables["artifacts"]}
        parameters: dict[str, list[Mapping[str, Any]]] = {}
        for row in tables["run_parameters"]:
            parameters.setdefault(str(row["run_id"]), []).append(row)

        def artifact_json(artifact_id: object) -> dict[str, Any]:
            receipt = artifacts.get(str(artifact_id))
            if receipt is None:
                raise ValueError("portable run request artifact receipt is missing")
            payload = artifact_payloads.get(str(receipt["sha256"]))
            if payload is None:
                raise ValueError("portable run request artifact payload is missing")
            try:
                decoded = json.loads(payload)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(
                    "portable run request artifact is invalid JSON"
                ) from exc
            if not isinstance(decoded, dict):
                raise ValueError("portable run request artifact must be a JSON object")
            return decoded

        request_hashes: dict[str, str] = {}
        for run in tables["runs"]:
            run_id = str(run["run_id"])
            original = artifact_json(run["original_request_artifact_id"])
            normalized_id = run["normalized_request_artifact_id"]
            if normalized_id is None:
                # Admission rejection hashes the exact original request bytes.
                canonical_hash = str(run["original_request_hash"])
            else:
                normalized = artifact_json(normalized_id)
                raw_inputs = original.get("inputs")
                if isinstance(raw_inputs, dict):
                    canonical_request = {
                        "schema_version": "1.0",
                        "workspace_id": run["workspace_id"],
                        "dataset_version_id": run["dataset_version_id"],
                        "tool_id": run["tool_id"],
                        "inputs": raw_inputs,
                        "rerun_of_run_id": run["rerun_of_run_id"],
                    }
                elif isinstance(normalized.get("inputs"), dict):
                    normalized_inputs = normalized["inputs"]
                    raw_parameters = original.get("parameters", {})
                    fixed_choices = normalized.get("fixed_choices", {})
                    if not isinstance(raw_parameters, dict) or not isinstance(
                        fixed_choices, dict
                    ):
                        raise ValueError(
                            "portable canonical request inputs cannot be reconstructed"
                        )
                    selected = {
                        str(name)
                        for name in raw_parameters
                        if name not in fixed_choices
                    }
                    selected.update(
                        str(item["name"])
                        for item in parameters.get(run_id, [])
                        if item["source"] == "dataset_bound"
                    )
                    if not selected <= normalized_inputs.keys():
                        raise ValueError(
                            "portable canonical request inputs contradict run parameters"
                        )
                    inputs = {
                        name: normalized_inputs[name] for name in sorted(selected)
                    }
                    canonical_request = {
                        "schema_version": "1.0",
                        "workspace_id": run["workspace_id"],
                        "dataset_version_id": run["dataset_version_id"],
                        "tool_id": run["tool_id"],
                        "inputs": inputs,
                        "rerun_of_run_id": run["rerun_of_run_id"],
                    }
                else:
                    raw_variables = original.get("variables")
                    raw_parameters = original.get("parameters", {})
                    if not isinstance(raw_variables, dict) or not isinstance(
                        raw_parameters, dict
                    ):
                        raise ValueError(
                            "portable canonical request inputs cannot be reconstructed"
                        )
                    canonical_request = {
                        "schema_version": "1.0",
                        "workspace_id": run["workspace_id"],
                        "dataset_version_id": run["dataset_version_id"],
                        "tool_id": run["tool_id"],
                        "rerun_of_run_id": run["rerun_of_run_id"],
                        "variables": dict(raw_variables),
                        "parameters": dict(raw_parameters),
                    }
                canonical_hash = _sha256(_json_bytes(canonical_request))
            run["canonical_request_hash"] = canonical_hash
            request_hashes[run_id] = canonical_hash

        for claim in tables["idempotency_claims"]:
            run_id = str(claim["run_id"])
            if run_id not in request_hashes:
                raise ValueError("portable idempotency claim references an unknown run")
            claim["canonical_request_hash"] = request_hashes[run_id]

    @staticmethod
    def _synchronize_artifact_receipts(
        snapshot: dict[str, Any], relations: list[dict[str, Any]]
    ) -> None:
        artifacts = {
            str(row["artifact_id"]): row for row in snapshot["tables"]["artifacts"]
        }

        def receipt(artifact_id: object) -> Mapping[str, Any] | None:
            return artifacts.get(str(artifact_id)) if artifact_id is not None else None

        for row in snapshot["tables"]["sources"]:
            item = receipt(row["artifact_id"])
            if item is not None:
                row["sha256"] = item["sha256"]
                row["size_bytes"] = item["size_bytes"]
        for row in snapshot["tables"]["dataset_versions"]:
            item = receipt(row["parquet_artifact_id"])
            if item is not None:
                row["parquet_sha256"] = item["sha256"]
        for row in snapshot["tables"]["runs"]:
            for artifact_field, hash_field in (
                ("original_request_artifact_id", "original_request_hash"),
                ("normalized_request_artifact_id", "normalized_request_hash"),
                ("result_artifact_id", "result_hash"),
                ("error_artifact_id", "error_hash"),
            ):
                item = receipt(row[artifact_field])
                if item is not None:
                    row[hash_field] = item["sha256"]
        for row in snapshot["tables"]["run_inputs"]:
            item = receipt(row["row_locator_artifact_id"])
            if item is not None:
                row["row_locator_sha256"] = item["sha256"]
        for row in snapshot["tables"]["run_outputs"]:
            item = receipt(row["artifact_id"])
            if item is not None:
                row["sha256"] = item["sha256"]
                row["media_type"] = item["media_type"]

        versions = {
            str(row["dataset_version_id"]): row
            for row in snapshot["tables"]["dataset_versions"]
        }
        outputs = {
            (str(row["run_id"]), str(row["output_name"])): row
            for row in snapshot["tables"]["run_outputs"]
        }
        for descriptor in relations:
            if descriptor["registry_type"] == "dataset":
                descriptor["parquet_sha256"] = versions[
                    str(descriptor["dataset_version_id"])
                ]["parquet_sha256"]
            elif descriptor["registry_type"] == "run_output":
                output = outputs[
                    (str(descriptor["run_id"]), str(descriptor["output_name"]))
                ]
                descriptor["parquet_sha256"] = output["sha256"]

    def import_workspace(
        self, bundle: bytes, *, idempotency_key: str
    ) -> dict[str, Any]:
        if not isinstance(bundle, bytes):
            raise ValueError("portable import accepts uploaded bytes only")
        if not 1 <= len(idempotency_key) <= 200:
            raise ValueError(
                "portable import idempotency key must contain 1-200 characters"
            )
        with self.coordination.mutation():
            manifest, payloads, source_snapshot, source_relations = (
                self._validate_bundle(bundle)
            )
            bundle_sha256 = _sha256(bundle)
            manifest_sha256 = _sha256(payloads["manifest.json"])
            existing = self.metadata.get_portable_import_by_key(idempotency_key)
            if existing is not None:
                if existing["bundle_sha256"] != bundle_sha256:
                    raise ValueError(
                        "portable import idempotency key conflicts with another bundle"
                    )
                return {
                    "import_id": existing["import_id"],
                    "status": existing["status"],
                    "source_workspace_id": existing["source_workspace_id"],
                    "workspace_id": existing["target_workspace_id"],
                    "bundle_sha256": existing["bundle_sha256"],
                    "manifest_sha256": existing["manifest_sha256"],
                    "bundle_artifact_id": existing["bundle_artifact_id"],
                    "created_at": existing["created_at"],
                    "replayed": True,
                }
            if self.metadata.get_portable_import_by_bundle(bundle_sha256) is not None:
                raise ValueError(
                    "portable bundle was already imported under another idempotency key conflict"
                )
            source_workspace_id = str(manifest["source_workspace_id"])
            target_workspace_id = self._target_workspace_id(
                source_workspace_id, bundle_sha256
            )
            snapshot = copy.deepcopy(source_snapshot)
            identity_mappings = self._plan_mappings(
                source_snapshot,
                source_relations,
                source_workspace_id=source_workspace_id,
                target_workspace_id=target_workspace_id,
                bundle_sha256=bundle_sha256,
            )
            relations, relation_mappings = self._apply_mappings(
                snapshot, copy.deepcopy(source_relations), identity_mappings
            )
            replacements = self._flat_replacements(identity_mappings)
            relations, relation_payloads = self._rewrite_relation_payloads(
                snapshot,
                source_relations,
                relations,
                payloads,
                replacements,
            )
            artifact_payloads = self._rewrite_artifact_payloads(
                snapshot, payloads, identity_mappings, relation_mappings
            )
            self._synchronize_artifact_receipts(snapshot, relations)
            self._synchronize_canonical_request_hashes(snapshot, artifact_payloads)
            self.metadata.validate_portable_snapshot(snapshot)
            relation_pairs = [
                (descriptor, relation_payloads[str(descriptor["relation_name"])])
                for descriptor in relations
            ]
            self.analytics.import_portable_relations(
                relation_pairs,
                max_relation_bytes=self.settings.max_decompressed_bytes,
                validate_only=True,
            )
            mapping_records = self._mappings(identity_mappings, source_snapshot)
            new_digests: set[str] = set()
            imported_relations: list[str] = []
            try:
                for digest, data in sorted(artifact_payloads.items()):
                    if not self.artifacts.contains_digest(digest):
                        new_digests.add(digest)
                    receipt = self.artifacts.put_bytes(
                        data,
                        kind="portable_import_member",
                        media_type="application/octet-stream",
                    )
                    if receipt.sha256 != digest:
                        raise RuntimeError(
                            "portable artifact publication digest mismatch"
                        )
                if not self.artifacts.contains_digest(bundle_sha256):
                    new_digests.add(bundle_sha256)
                bundle_receipt = self.artifacts.put_bytes(
                    bundle,
                    kind="workspace_bundle_source",
                    media_type="application/vnd.bms-stats-workspace",
                )
                artifact_sha256_by_relation: dict[str, str] = {}
                for item in snapshot["tables"]["run_inputs"]:
                    relation_key = item.get("duckdb_relation_key")
                    sha = item.get("row_locator_sha256")
                    if relation_key is not None and sha is not None:
                        artifact_sha256_by_relation[str(relation_key)] = str(sha)
                for item in snapshot["tables"]["run_outputs"]:
                    relation_key = item.get("duckdb_relation_key")
                    sha = item.get("sha256")
                    if relation_key is not None and sha is not None:
                        artifact_sha256_by_relation[str(relation_key)] = str(sha)
                imported_relations = self.analytics.import_portable_relations(
                    relation_pairs,
                    max_relation_bytes=self.settings.max_decompressed_bytes,
                    artifact_sha256_by_relation=artifact_sha256_by_relation,
                )
                result = self.metadata.publish_portable_import(
                    snapshot=snapshot,
                    import_id=new_id("wim"),
                    idempotency_key=idempotency_key,
                    bundle_sha256=bundle_sha256,
                    manifest_sha256=manifest_sha256,
                    source_workspace_id=source_workspace_id,
                    target_workspace_id=target_workspace_id,
                    bundle_artifact=bundle_receipt.as_record(
                        workspace_id=target_workspace_id
                    ),
                    mappings=mapping_records,
                )
                return result
            except Exception:
                if imported_relations:
                    self.analytics.remove_portable_relations(imported_relations)
                for digest in sorted(new_digests):
                    self.artifacts.delete_digest(digest)
                raise
