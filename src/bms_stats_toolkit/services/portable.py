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
    "run_events": ("event_id",),
    "audit_records": ("audit_id",),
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
            with self.analytics.completion_guard(), self.artifacts.completion_guard():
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
            if artifact["size_bytes"] != declared[path]["byte_count"]:
                raise ValueError("portable bundle artifact size contradicts metadata")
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
    def _map_workspace(
        snapshot: dict[str, Any],
        relations: list[dict[str, Any]],
        target_workspace_id: str,
    ) -> None:
        source_workspace_id = snapshot["tables"]["workspaces"][0]["workspace_id"]
        if source_workspace_id == target_workspace_id:
            return
        for table_rows in snapshot["tables"].values():
            for row in table_rows:
                if row.get("workspace_id") == source_workspace_id:
                    row["workspace_id"] = target_workspace_id
                if row.get("scope") == f"runs:{source_workspace_id}":
                    row["scope"] = f"runs:{target_workspace_id}"
        for relation in relations:
            if relation.get("workspace_id") == source_workspace_id:
                relation["workspace_id"] = target_workspace_id

    @staticmethod
    def _mappings(
        snapshot: Mapping[str, Any], source_workspace_id: str
    ) -> list[dict[str, str]]:
        mappings: list[dict[str, str]] = []
        for table, fields in ID_FIELDS.items():
            for row in snapshot["tables"][table]:
                durable_id = "\x00".join(str(row[field]) for field in fields)
                source_id = source_workspace_id if table == "workspaces" else durable_id
                mappings.append(
                    {
                        "entity_type": table,
                        "source_id": source_id,
                        "target_id": durable_id,
                    }
                )
        return sorted(mappings, key=canonical_json)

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
            source_workspace_id = str(manifest["source_workspace_id"])
            target_workspace_id = self._target_workspace_id(
                source_workspace_id, bundle_sha256
            )
            snapshot = copy.deepcopy(source_snapshot)
            relations = copy.deepcopy(source_relations)
            self._map_workspace(snapshot, relations, target_workspace_id)
            self.metadata.validate_portable_snapshot(snapshot)
            relation_pairs = [
                (
                    descriptor,
                    payloads[f"relations/{descriptor['relation_name']}.parquet"],
                )
                for descriptor in relations
            ]
            self.analytics.import_portable_relations(
                relation_pairs,
                max_relation_bytes=self.settings.max_decompressed_bytes,
                validate_only=True,
            )
            mappings = self._mappings(snapshot, source_workspace_id)
            new_digests: set[str] = set()
            imported_relations: list[str] = []
            try:
                for digest in sorted(
                    {str(row["sha256"]) for row in snapshot["tables"]["artifacts"]}
                ):
                    if not self.artifacts.contains_digest(digest):
                        new_digests.add(digest)
                    receipt = self.artifacts.put_bytes(
                        payloads[f"artifacts/{digest}"],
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
                imported_relations = self.analytics.import_portable_relations(
                    relation_pairs,
                    max_relation_bytes=self.settings.max_decompressed_bytes,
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
                    mappings=mappings,
                )
                return result
            except Exception:
                if imported_relations:
                    self.analytics.remove_portable_relations(imported_relations)
                for digest in sorted(new_digests):
                    self.artifacts.delete_digest(digest)
                raise
