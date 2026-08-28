"""Immutable dataset import, inspection, profiling, and transform services."""

from __future__ import annotations

import hashlib
from io import BytesIO
import json
from numbers import Number
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.contracts import validate_transform_operation
from bms_stats_toolkit.persistence.analytics import AnalyticsStore
from bms_stats_toolkit.persistence.artifacts import ArtifactReceipt, ArtifactStore
from bms_stats_toolkit.persistence.metadata import (
    MetadataStore,
    canonical_json,
    new_id,
    utc_now,
)
from bms_stats_toolkit.services.import_validation import BoundedImportReader
from bms_stats_toolkit.services.coordination import MutationGate

MAX_IMPORT_ROWS = 250_000
MAX_IMPORT_COLUMNS = 1_024
MAX_CELL_CHARACTERS = 1_000_000
RECORD_VARIABLE_ROLES = frozenset({"numeric_predictors", "categorical_predictors"})


class DatasetService:
    def __init__(
        self,
        metadata: MetadataStore,
        artifacts: ArtifactStore,
        analytics: AnalyticsStore,
        *,
        settings: Settings,
        coordination: MutationGate | None = None,
    ) -> None:
        self.metadata = metadata
        self.artifacts = artifacts
        self.analytics = analytics
        self.settings = settings
        self.coordination = coordination or MutationGate(
            timeout_seconds=settings.write_barrier_timeout_seconds
        )

    def import_bytes(self, **kwargs: Any) -> dict[str, Any]:
        with self.coordination.mutation():
            return self._import_bytes(**kwargs)

    def _import_bytes(
        self,
        *,
        workspace_id: str,
        name: str,
        filename: str,
        payload: bytes,
    ) -> dict[str, Any]:
        if not filename or Path(filename).name != filename or "\x00" in filename:
            raise ValueError("source filename must be a plain basename")
        if len(payload) > self.settings.max_upload_bytes:
            raise ValueError("upload exceeds configured maximum")
        dataset_id = new_id("ds")
        operation = self.metadata.create_import_operation(
            workspace_id=workspace_id,
            operation_type="import",
            dataset_id=dataset_id,
            expected_dataset_revision=1,
        )
        operation_id = str(operation["import_operation_id"])
        try:
            source = self.artifacts.put_bytes(
                payload, kind="source", media_type="application/octet-stream"
            )
            self.metadata.register_import_artifact(
                operation_id,
                source.as_record(workspace_id=workspace_id),
                stage="source",
            )
            kind = self._sniff_kind(payload)
            frame, media_type = self._parse(payload, kind)
            source_record = self.metadata.register_source(
                {
                    "workspace_id": workspace_id,
                    "kind": kind,
                    "original_filename": filename,
                    "media_type": media_type,
                    "detected_format": kind,
                    "size_bytes": len(payload),
                    "sha256": source.sha256,
                    "artifact_id": source.artifact_id,
                    "import_operation_id": operation_id,
                }
            )
            source_manifest = self.artifacts.put_json(
                {
                    "schema_version": "1.0",
                    "manifest_type": "source",
                    "workspace_id": workspace_id,
                    "source_id": source_record["source_id"],
                    "kind": kind,
                    "filename": filename,
                    "media_type": media_type,
                    "size_bytes": len(payload),
                    "sha256": source.sha256,
                    "artifact_id": source.artifact_id,
                },
                kind="manifest",
            )
            self.metadata.register_import_artifact(
                operation_id,
                source_manifest.as_record(workspace_id=workspace_id),
                stage="source_manifest",
            )
            self.metadata.set_source_manifest(
                str(source_record["source_id"]), source_manifest.artifact_id
            )
            self.metadata.transition_import_operation(
                operation_id, expected_status="accepted", new_status="validating"
            )
            return self._import_frame(
                workspace_id=workspace_id,
                name=name,
                filename=filename,
                kind=kind,
                media_type=media_type,
                source_bytes=payload,
                frame=frame,
                parent_version_id=None,
                operation={"type": "import", "parameters": {}},
                dataset_id=dataset_id,
                import_operation=operation,
                source=source,
                source_record=source_record,
                source_manifest=source_manifest,
            )
        except Exception as exc:
            current = self.metadata.get_import_operation(operation_id)
            if current is not None and current["status"] not in {
                "completed",
                "failed",
                "recovery_required",
            }:
                self.metadata.fail_import_operation(
                    operation_id,
                    error_code="dataset_import_failed",
                    detail={"exception_type": type(exc).__name__},
                )
            raise

    def _sniff_kind(self, payload: bytes) -> str:
        return BoundedImportReader(self.settings).sniff(payload)

    def import_inline(self, **kwargs: Any) -> dict[str, Any]:
        with self.coordination.mutation():
            return self._import_inline(**kwargs)

    def _import_inline(
        self,
        *,
        workspace_id: str,
        name: str,
        records: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        if len(records) > self.settings.max_import_rows:
            raise ValueError("dataset exceeds configured row limit")
        if records:
            width = max(len(record) for record in records)
            if width > self.settings.max_import_columns:
                raise ValueError("dataset column count is outside supported bounds")
            if len(records) * width > self.settings.max_import_cells:
                raise ValueError("dataset exceeds configured cell allocation limit")
        source_bytes = canonical_json(list(records)).encode()
        if len(source_bytes) > self.settings.max_execution_body_bytes:
            raise ValueError("inline dataset exceeds execution body limit")
        dataset_id = new_id("ds")
        operation = self.metadata.create_import_operation(
            workspace_id=workspace_id,
            operation_type="import",
            dataset_id=dataset_id,
            expected_dataset_revision=1,
        )
        operation_id = str(operation["import_operation_id"])
        try:
            source = self.artifacts.put_bytes(
                source_bytes, kind="source", media_type="application/json"
            )
            self.metadata.register_import_artifact(
                operation_id,
                source.as_record(workspace_id=workspace_id),
                stage="source",
            )
            source_record = self.metadata.register_source(
                {
                    "workspace_id": workspace_id,
                    "kind": "inline",
                    "original_filename": "inline.json",
                    "media_type": "application/json",
                    "detected_format": "inline",
                    "size_bytes": len(source_bytes),
                    "sha256": source.sha256,
                    "artifact_id": source.artifact_id,
                    "import_operation_id": operation_id,
                }
            )
            source_manifest = self.artifacts.put_json(
                {
                    "schema_version": "1.0",
                    "manifest_type": "source",
                    "workspace_id": workspace_id,
                    "source_id": source_record["source_id"],
                    "kind": "inline",
                    "filename": "inline.json",
                    "media_type": "application/json",
                    "size_bytes": len(source_bytes),
                    "sha256": source.sha256,
                    "artifact_id": source.artifact_id,
                },
                kind="manifest",
            )
            self.metadata.register_import_artifact(
                operation_id,
                source_manifest.as_record(workspace_id=workspace_id),
                stage="source_manifest",
            )
            self.metadata.set_source_manifest(
                str(source_record["source_id"]), source_manifest.artifact_id
            )
            self.metadata.transition_import_operation(
                operation_id, expected_status="accepted", new_status="validating"
            )
            return self._import_frame(
                workspace_id=workspace_id,
                name=name,
                filename="inline.json",
                kind="inline",
                media_type="application/json",
                source_bytes=source_bytes,
                frame=pd.DataFrame.from_records(records),
                parent_version_id=None,
                operation={"type": "import", "parameters": {"source": "inline"}},
                dataset_id=dataset_id,
                import_operation=operation,
                source=source,
                source_record=source_record,
                source_manifest=source_manifest,
            )
        except Exception as exc:
            current = self.metadata.get_import_operation(operation_id)
            if current is not None and current["status"] not in {
                "completed",
                "failed",
                "recovery_required",
            }:
                self.metadata.fail_import_operation(
                    operation_id,
                    error_code="dataset_import_failed",
                    detail={"exception_type": type(exc).__name__},
                )
            raise

    def _parse(self, payload: bytes, kind: str) -> tuple[pd.DataFrame, str]:
        return BoundedImportReader(self.settings).parse(payload, kind)

    def _validate_frame(
        self, frame: pd.DataFrame, *, allow_internal_row_locator: bool = False
    ) -> None:
        if len(frame) > self.settings.max_import_rows:
            raise ValueError("dataset exceeds configured row limit")
        if (
            len(frame.columns) == 0
            or len(frame.columns) > self.settings.max_import_columns
        ):
            raise ValueError("dataset column count is outside supported bounds")
        if len(frame) * len(frame.columns) > self.settings.max_import_cells:
            raise ValueError("dataset exceeds configured cell allocation limit")
        names = [str(item) for item in frame.columns]
        if len(set(names)) != len(names):
            raise ValueError("dataset column names must be unique")
        if "row_locator" in names and not allow_internal_row_locator:
            raise ValueError("row_locator is a reserved column name")
        if allow_internal_row_locator and "row_locator" in names:
            locators = frame["row_locator"]
            if locators.isna().any() or not locators.is_unique:
                raise ValueError("internal row locators must be present and unique")
        for name in names:
            if not name or len(name) > 500 or "\x00" in name:
                raise ValueError("dataset column name is invalid")
        object_columns = frame.select_dtypes(include=["object", "string"])
        for column in object_columns:
            lengths = object_columns[column].dropna().astype(str).str.len()
            if (
                not lengths.empty
                and int(lengths.max()) > self.settings.max_cell_characters
            ):
                raise ValueError("dataset cell exceeds character limit")

    @staticmethod
    def _parquet_bytes(frame: pd.DataFrame) -> bytes:
        table = pa.Table.from_pandas(frame, preserve_index=False)
        sink = pa.BufferOutputStream()
        pq.write_table(table, sink, compression="zstd")
        return sink.getvalue().to_pybytes()

    def _import_frame(
        self,
        *,
        workspace_id: str,
        name: str,
        filename: str,
        kind: str,
        media_type: str,
        source_bytes: bytes | None,
        frame: pd.DataFrame,
        parent_version_id: str | None,
        operation: Mapping[str, Any],
        dataset_id: str | None = None,
        allow_internal_row_locator: bool = False,
        import_operation: Mapping[str, Any] | None = None,
        source: ArtifactReceipt | None = None,
        source_record: Mapping[str, Any] | None = None,
        source_manifest: ArtifactReceipt | None = None,
        column_identities: Mapping[str, str] | None = None,
        column_lineage: Sequence[Mapping[str, Any]] = (),
        row_lineage: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        workspace = self.metadata.get_workspace(workspace_id)
        if workspace is None:
            raise KeyError("workspace does not exist")
        dataset_id = dataset_id or new_id("ds")
        if import_operation is None:
            dataset = self.metadata.get_dataset(dataset_id)
            expected_revision = int(dataset["revision"]) if dataset else 1
            import_operation = self.metadata.create_import_operation(
                workspace_id=workspace_id,
                operation_type="transform" if parent_version_id else "import",
                dataset_id=dataset_id,
                expected_dataset_revision=expected_revision,
            )
            self.metadata.transition_import_operation(
                str(import_operation["import_operation_id"]),
                expected_status="accepted",
                new_status="validating",
            )
        operation_id = str(import_operation["import_operation_id"])
        self._validate_frame(
            frame, allow_internal_row_locator=allow_internal_row_locator
        )
        frame = frame.copy()
        frame.columns = [str(item) for item in frame.columns]
        source_sha = hashlib.sha256(
            source_bytes if source_bytes is not None else self._parquet_bytes(frame)
        ).hexdigest()
        if "row_locator" not in frame:
            frame.insert(
                0,
                "row_locator",
                [f"row_{source_sha[:20]}_{index:012d}" for index in range(len(frame))],
            )
        parquet_bytes = self._parquet_bytes(frame)
        parquet = self.artifacts.put_bytes(
            parquet_bytes,
            kind="dataset_parquet",
            media_type="application/vnd.apache.parquet",
        )
        self.metadata.register_import_artifact(
            operation_id,
            parquet.as_record(workspace_id=workspace_id),
            stage="normalized",
        )
        column_records: list[dict[str, Any]] = []
        identities = dict(column_identities or {})
        for ordinal, column_name in enumerate(frame.columns):
            series = frame[column_name]
            fingerprint = hashlib.sha256(
                f"{source_sha}\x00{ordinal}\x00{column_name}\x00{series.dtype}".encode()
            ).hexdigest()
            deterministic_id = (
                "col_"
                + hashlib.sha256(
                    f"{source_sha}\x00{ordinal}\x00{column_name}".encode()
                ).hexdigest()[:32]
            )
            column_records.append(
                {
                    "column_id": identities.get(column_name, deterministic_id),
                    "source_ordinal": ordinal,
                    "source_name": column_name,
                    "display_name": column_name,
                    "physical_type": str(series.dtype),
                    "semantic_type": self._semantic_type(series),
                    "nullable": bool(series.isna().any()),
                    "missing_count": int(series.isna().sum()),
                    "column_fingerprint": fingerprint,
                }
            )
        schema_payload = {
            "schema_version": "1.0",
            "columns": column_records,
        }
        schema_artifact = self.artifacts.put_json(schema_payload, kind="manifest")
        self.metadata.register_import_artifact(
            operation_id,
            schema_artifact.as_record(workspace_id=workspace_id),
            stage="schema",
        )
        self.metadata.transition_import_operation(
            operation_id, expected_status="validating", new_status="prepared"
        )
        dataset_version_id = new_id("dsv")
        created_at = utc_now()
        source_payload = (
            {
                "source_id": source_record["source_id"],
                "kind": kind,
                "filename": filename,
                "size_bytes": len(source_bytes or b""),
                "sha256": source.sha256,
            }
            if source is not None and source_record is not None
            else None
        )
        dataset_manifest_payload = {
            "schema_version": "1.0",
            "manifest_type": "dataset_version",
            "workspace_id": workspace_id,
            "dataset_id": dataset_id,
            "dataset_version_id": dataset_version_id,
            "name": name.strip() or "Dataset",
            "source": source_payload,
            "shape": {"rows": len(frame), "columns": len(frame.columns)},
            "columns": column_records,
            "parent_version_id": parent_version_id,
            "operation": dict(operation),
            "parquet": {
                "artifact_id": parquet.artifact_id,
                "sha256": parquet.sha256,
                "size_bytes": parquet.byte_size,
            },
            "schema": {
                "artifact_id": schema_artifact.artifact_id,
                "sha256": schema_artifact.sha256,
            },
            "created_at": created_at,
        }
        dataset_manifest = self.artifacts.put_json(
            dataset_manifest_payload, kind="manifest"
        )
        self.metadata.register_import_artifact(
            operation_id,
            dataset_manifest.as_record(workspace_id=workspace_id),
            stage="dataset_manifest",
        )
        workspace_manifest = self.artifacts.put_json(
            {
                "schema_version": "1.0",
                "manifest_type": "workspace",
                "workspace_id": workspace_id,
                "workspace_revision": int(workspace["revision"]) + 1,
                "dataset_id": dataset_id,
                "current_dataset_version_id": dataset_version_id,
                "dataset_manifest_artifact_id": dataset_manifest.artifact_id,
                "import_operation_id": operation_id,
                "created_at": created_at,
            },
            kind="manifest",
        )
        self.metadata.register_import_artifact(
            operation_id,
            workspace_manifest.as_record(workspace_id=workspace_id),
            stage="workspace_manifest",
        )
        self.metadata.transition_import_operation(
            operation_id, expected_status="prepared", new_status="materializing"
        )
        persisted_column_lineage = [
            {
                **dict(edge),
                "child_dataset_version_id": dataset_version_id,
            }
            for edge in column_lineage
        ]
        persisted_row_lineage = [
            {
                **dict(edge),
                "child_dataset_version_id": dataset_version_id,
            }
            for edge in row_lineage
        ]
        relation: str | None = None
        try:
            relation = self.analytics.register_dataset(
                dataset_version_id=dataset_version_id,
                workspace_id=workspace_id,
                artifact_store=self.artifacts,
                artifact=parquet,
            )
            version = self.metadata.publish_dataset_version(
                dataset={
                    "dataset_id": dataset_id,
                    "workspace_id": workspace_id,
                    "name": name.strip() or "Dataset",
                },
                version={
                    "dataset_version_id": dataset_version_id,
                    "parent_version_id": parent_version_id,
                    "source_id": source_record["source_id"] if source_record else None,
                    "operation_type": str(operation["type"]),
                    "operation": dict(operation),
                    "row_count": len(frame),
                    "schema_artifact_id": schema_artifact.artifact_id,
                    "parquet_artifact_id": parquet.artifact_id,
                    "parquet_sha256": parquet.sha256,
                    "duckdb_relation_key": relation,
                    "dataset_fingerprint": hashlib.sha256(
                        (parquet.sha256 + canonical_json(schema_payload)).encode()
                    ).hexdigest(),
                    "manifest_artifact_id": dataset_manifest.artifact_id,
                    "workspace_manifest_artifact_id": workspace_manifest.artifact_id,
                    "created_at": created_at,
                },
                columns=column_records,
                column_lineage=persisted_column_lineage,
                row_lineage=persisted_row_lineage,
                artifacts=[],
                import_operation_id=operation_id,
                expected_dataset_revision=int(
                    import_operation.get("expected_dataset_revision") or 1
                ),
                expected_workspace_revision=int(
                    import_operation["expected_workspace_revision"]
                ),
            )
        except Exception as exc:
            # Registration may have committed and then raised. The deterministic
            # version identity lets us compensate without trusting a returned key.
            if self.metadata.get_dataset_version(dataset_version_id) is None:
                try:
                    self.analytics.quarantine_dataset(
                        dataset_version_id, relation=relation
                    )
                except Exception as cleanup_exc:
                    self.metadata.fail_import_operation(
                        operation_id,
                        error_code="dataset_publication_recovery_required",
                        detail={
                            "exception_type": type(exc).__name__,
                            "cleanup_exception_type": type(cleanup_exc).__name__,
                            "dataset_version_id": dataset_version_id,
                            "duckdb_relation_key": relation,
                        },
                        recovery_required=True,
                    )
                else:
                    current = self.metadata.get_import_operation(operation_id)
                    if current is not None and current["status"] not in {
                        "failed",
                        "recovery_required",
                    }:
                        self.metadata.fail_import_operation(
                            operation_id,
                            error_code="dataset_publication_failed",
                            detail={
                                "exception_type": type(exc).__name__,
                                "dataset_version_id": dataset_version_id,
                                "duckdb_compensated": True,
                            },
                        )
            raise
        manifest = self._manifest(version)
        manifest["source"] = source_payload
        manifest["source_artifact"] = source
        manifest["source_manifest_artifact"] = source_manifest
        manifest["parquet_artifact"] = parquet
        manifest["schema_artifact"] = schema_artifact
        manifest["dataset_manifest_artifact"] = dataset_manifest
        manifest["workspace_manifest_artifact"] = workspace_manifest
        return manifest

    @staticmethod
    def _semantic_type(series: pd.Series) -> str:
        if pd.api.types.is_numeric_dtype(series):
            return "continuous"
        if pd.api.types.is_datetime64_any_dtype(series):
            return "datetime"
        if pd.api.types.is_bool_dtype(series):
            return "boolean"
        return "categorical"

    def _manifest(self, version: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "workspace_id": version["workspace_id"],
            "dataset_id": version["dataset_id"],
            "dataset_version_id": version["dataset_version_id"],
            "name": version["name"],
            "shape": {
                "rows": version["row_count"],
                "columns": version["column_count"],
            },
            "columns": version["columns"],
            "parent_version_id": version["parent_version_id"],
            "operation": json.loads(version["operation_json"]),
            "parquet": {
                "artifact_id": version["parquet_artifact_id"],
                "sha256": version["parquet_sha256"],
            },
            "created_at": version["created_at"],
        }

    def get(self, version_id: str) -> dict[str, Any] | None:
        version = self.metadata.get_dataset_version(version_id)
        return self._manifest(version) if version else None

    def list(
        self, *, workspace_id: str | None = None, offset: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        manifests: list[dict[str, Any]] = []
        summaries = self.metadata.list_dataset_versions(
            workspace_id=workspace_id, offset=offset, limit=limit
        )
        for summary in summaries:
            detail = self.metadata.get_dataset_version(summary["dataset_version_id"])
            if detail is None:
                raise RuntimeError(
                    "dataset version disappeared during observational read"
                )
            manifests.append(self._manifest(detail))
        return manifests

    def _frame(self, version_id: str) -> tuple[dict[str, Any], pd.DataFrame]:
        version = self.metadata.get_dataset_version(version_id)
        if version is None:
            raise KeyError("dataset version does not exist")
        parquet_bytes = self.analytics.export_relation_parquet(
            version["duckdb_relation_key"]
        )
        return version, pq.read_table(BytesIO(parquet_bytes)).to_pandas()

    def resolve_variables(
        self,
        version_id: str,
        variables: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Resolve allowlisted role-to-column bindings without dynamic SQL."""
        version, frame = self._frame(version_id)
        resolved: dict[str, Any] = {}
        for role, raw_ids in variables.items():
            if not isinstance(role, str) or not role:
                raise ValueError("variable role names must be non-empty strings")
            if not isinstance(raw_ids, list) or not raw_ids:
                raise ValueError("each variable binding must contain column IDs")
            column_ids = [str(item) for item in raw_ids]
            if any(not item for item in column_ids) or len(set(column_ids)) != len(
                column_ids
            ):
                raise ValueError("column IDs in each variable binding must be unique")
            names = [self._column_name(version, item) for item in column_ids]
            if "row_locator" in names:
                raise ValueError("row locator cannot be used as an analysis variable")
            if len(names) == 1 and role not in RECORD_VARIABLE_ROLES:
                resolved[role] = [
                    self._json_row({"v": value})["v"]
                    for value in frame[names[0]].tolist()
                ]
            else:
                resolved[role] = [
                    self._json_row(dict(zip(column_ids, row, strict=True)))
                    for row in frame[names].itertuples(index=False, name=None)
                ]
        return resolved

    def preview(
        self,
        version_id: str,
        *,
        offset: int = 0,
        limit: int = 100,
        sort_column_id: str | None = None,
        descending: bool = False,
    ) -> dict[str, Any]:
        if offset < 0 or not 1 <= limit <= 500:
            raise ValueError("preview pagination is outside supported bounds")
        version = self.metadata.get_dataset_version(version_id)
        if version is None:
            raise KeyError("dataset version does not exist")
        sort_name = None
        if sort_column_id:
            sort_name = self._column_name(version, sort_column_id)
        rows = self.analytics.query_relation(
            version["duckdb_relation_key"],
            offset=offset,
            limit=limit,
            sort_column=sort_name,
            descending=descending,
        )
        return {
            "dataset_version_id": version_id,
            "offset": offset,
            "limit": limit,
            "total": version["row_count"],
            "rows": [self._json_row(row) for row in rows],
        }

    def profile(self, version_id: str) -> dict[str, Any]:
        version = self.metadata.get_dataset_version(version_id)
        if version is None:
            raise KeyError("dataset version does not exist")
        bounded = self.analytics.profile_relation(
            str(version["duckdb_relation_key"]),
            columns=list(version["columns"]),
            max_rows=self.settings.max_import_rows,
            max_columns=min(
                self.settings.max_import_columns, self.settings.max_profile_columns
            ),
            max_top_values=min(
                self.settings.max_response_surface_rows,
                self.settings.max_profile_top_values,
            ),
            max_output_cells=self.settings.max_profile_output_cells,
            timeout_seconds=self.settings.max_operation_seconds,
            memory_bytes=self.settings.max_memory_bytes,
        )
        return {
            "dataset_version_id": version_id,
            "row_count": bounded["row_count"],
            "columns": bounded["columns"],
        }

    @staticmethod
    def _json_row(row: Mapping[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in row.items():
            if pd.isna(value):
                result[key] = None
            elif hasattr(value, "isoformat"):
                result[key] = value.isoformat()
            elif hasattr(value, "item"):
                result[key] = value.item()
            else:
                result[key] = value
        return result

    @staticmethod
    def _column_name(version: Mapping[str, Any], column_id: str) -> str:
        for column in version["columns"]:
            if column["column_id"] == column_id:
                return str(column["source_name"])
        raise ValueError("unknown column ID")

    def transform(
        self, version_id: str, operation: Mapping[str, Any]
    ) -> dict[str, Any]:
        validate_transform_operation(self.settings, operation)
        with self.coordination.mutation():
            return self._transform(version_id, operation)

    def _transform(
        self, version_id: str, operation: Mapping[str, Any]
    ) -> dict[str, Any]:
        import time

        version, frame = self._frame(version_id)
        dataset = self.metadata.get_dataset(str(version["dataset_id"]))
        if dataset is None:
            raise KeyError("dataset does not exist")
        saga = self.metadata.create_import_operation(
            workspace_id=str(version["workspace_id"]),
            operation_type="transform",
            dataset_id=str(version["dataset_id"]),
            expected_dataset_revision=int(dataset["revision"]),
        )
        saga_id = str(saga["import_operation_id"])
        self.metadata.transition_import_operation(
            saga_id, expected_status="accepted", new_status="validating"
        )
        started = time.monotonic()
        try:
            kind = str(operation.get("type"))
            right_version: dict[str, Any] | None = None
            right_frame: pd.DataFrame | None = None
            if kind in {"join", "append"}:
                right_id = str(operation.get("right_version_id") or "")
                right_version, right_frame = self._frame(right_id)
                if right_version["workspace_id"] != version["workspace_id"]:
                    raise ValueError("cross-workspace transforms are not allowed")
                transformed = self._apply_cross_transform(
                    frame, version, right_frame, right_version, operation
                )
            else:
                if kind == "melt":
                    value_vars = list(operation.get("value_vars", []))
                    if not value_vars or len(set(map(str, value_vars))) != len(
                        value_vars
                    ):
                        raise ValueError(
                            "melt value columns must be non-empty and unique"
                        )
                    id_vars = list(operation.get("id_vars", []))
                    estimated_rows = len(frame) * len(value_vars)
                    output_columns = len(set(map(str, id_vars))) + 3
                    if estimated_rows > self.settings.max_import_rows:
                        raise ValueError("melt result exceeds row limit")
                    if output_columns > self.settings.max_import_columns:
                        raise ValueError("melt result exceeds column limit")
                    if estimated_rows * output_columns > self.settings.max_import_cells:
                        raise ValueError("melt result exceeds cell allocation limit")
                if kind == "pivot":
                    index_names = [
                        self._column_name(version, str(item))
                        for item in operation.get("index", [])
                    ]
                    column_name = self._column_name(version, str(operation["columns"]))
                    groups = max(1, frame[index_names].drop_duplicates().shape[0])
                    width = (
                        int(frame[column_name].nunique(dropna=False))
                        + len(index_names)
                        + 1
                    )
                    if groups > self.settings.max_import_rows:
                        raise ValueError("pivot result exceeds row limit")
                    if width > self.settings.max_import_columns:
                        raise ValueError("pivot result exceeds column limit")
                    if groups * width > self.settings.max_import_cells:
                        raise ValueError("pivot result exceeds cell allocation limit")
                if kind in {"aggregate", "group_aggregate"}:
                    metrics = list(operation.get("metrics", []))
                    if not metrics:
                        raise ValueError("aggregate requires at least one metric")
                    metric_names = [str(item.get("name", "")) for item in metrics]
                    if not all(metric_names) or len(set(metric_names)) != len(
                        metric_names
                    ):
                        raise ValueError(
                            "aggregate metric names must be non-empty and unique"
                        )
                    group_names = [
                        self._column_name(version, str(item))
                        for item in operation.get("group_by", [])
                    ]
                    groups = (
                        max(1, frame[group_names].drop_duplicates().shape[0])
                        if group_names
                        else 1
                    )
                    output_columns = 1 + len(group_names) + len(metrics)
                    if groups > self.settings.max_import_rows:
                        raise ValueError("aggregate result exceeds row limit")
                    if output_columns > self.settings.max_import_columns:
                        raise ValueError("aggregate result exceeds column limit")
                    if groups * output_columns > self.settings.max_import_cells:
                        raise ValueError(
                            "aggregate result exceeds cell allocation limit"
                        )
                transformed = self._apply_transform(frame, version, operation)
            transformed.columns = [str(item) for item in transformed.columns]
            if len(transformed.columns) > self.settings.max_import_columns:
                raise ValueError("transform result exceeds column limit")
            transformed, row_edges = self._stabilize_row_lineage(
                frame,
                version,
                transformed,
                operation,
                right_frame=right_frame,
                right_version=right_version,
            )
            identities, column_edges = self._transform_column_lineage(
                version,
                transformed,
                operation,
                right_version=right_version,
            )
            if len(transformed) > self.settings.max_import_rows:
                raise ValueError("transform result exceeds row limit")
            if (
                len(transformed) * len(transformed.columns)
                > self.settings.max_import_cells
            ):
                raise ValueError("transform result exceeds cell allocation limit")
            if (
                int(transformed.memory_usage(index=True, deep=True).sum())
                > self.settings.max_memory_bytes
            ):
                raise ValueError("transform result exceeds memory limit")
            if time.monotonic() - started > self.settings.max_operation_seconds:
                raise TimeoutError("transform exceeded configured time limit")
            return self._import_frame(
                workspace_id=version["workspace_id"],
                name=version["name"],
                filename="derived.parquet",
                kind="parquet",
                media_type="application/vnd.apache.parquet",
                source_bytes=None,
                frame=transformed.reset_index(drop=True),
                parent_version_id=version_id,
                operation=dict(operation),
                dataset_id=version["dataset_id"],
                allow_internal_row_locator=True,
                import_operation=saga,
                column_identities=identities,
                column_lineage=column_edges,
                row_lineage=row_edges,
            )
        except Exception as exc:
            current = self.metadata.get_import_operation(saga_id)
            if current is not None and current["status"] not in {
                "completed",
                "failed",
                "recovery_required",
            }:
                self.metadata.fail_import_operation(
                    saga_id,
                    error_code="dataset_transform_failed",
                    detail={"exception_type": type(exc).__name__},
                )
            raise

    def _apply_cross_transform(
        self,
        left: pd.DataFrame,
        left_version: Mapping[str, Any],
        right: pd.DataFrame,
        right_version: Mapping[str, Any],
        operation: Mapping[str, Any],
    ) -> pd.DataFrame:
        kind = str(operation["type"])
        if kind == "append":
            left_names = [item for item in left.columns if item != "row_locator"]
            right_names = [item for item in right.columns if item != "row_locator"]
            if left_names != right_names:
                raise ValueError("append requires identical ordered schemas")
            if any(
                str(left[name].dtype) != str(right[name].dtype) for name in left_names
            ):
                raise ValueError("append requires identical physical types")
            estimated_rows = len(left) + len(right)
            if estimated_rows > self.settings.max_import_rows:
                raise ValueError("append result exceeds row limit")
            if len(left.columns) > self.settings.max_import_columns:
                raise ValueError("append result exceeds column limit")
            if estimated_rows * len(left.columns) > self.settings.max_import_cells:
                raise ValueError("append result exceeds cell allocation limit")
            left_part = left.copy()
            right_part = right.copy()
            left_part["__lineage_role"] = "left"
            right_part["__lineage_role"] = "right"
            left_part["__parent_row_locator"] = left_part.pop("row_locator")
            right_part["__parent_row_locator"] = right_part.pop("row_locator")
            return pd.concat([left_part, right_part], ignore_index=True)
        if kind != "join":
            raise ValueError("unsupported cross-dataset transform")
        how = str(operation.get("how", "inner"))
        if how not in {"inner", "left", "right", "outer"}:
            raise ValueError("unsupported join type")
        left_on = [
            self._column_name(left_version, str(item))
            for item in operation.get("left_on", [])
        ]
        right_on = [
            self._column_name(right_version, str(item))
            for item in operation.get("right_on", [])
        ]
        if (
            not left_on
            or len(left_on) != len(right_on)
            or "row_locator" in left_on + right_on
        ):
            raise ValueError("join keys are invalid")

        def counts(frame: pd.DataFrame, names: list[str]) -> dict[tuple[Any, ...], int]:
            result: dict[tuple[Any, ...], int] = {}
            for values in frame[names].itertuples(index=False, name=None):
                key = tuple("__NULL__" if pd.isna(value) else value for value in values)
                result[key] = result.get(key, 0) + 1
            return result

        left_counts = counts(left, left_on)
        right_counts = counts(right, right_on)
        common = set(left_counts) & set(right_counts)
        estimate = sum(left_counts[key] * right_counts[key] for key in common)
        if how in {"left", "outer"}:
            estimate += sum(left_counts[key] for key in set(left_counts) - common)
        if how in {"right", "outer"}:
            estimate += sum(right_counts[key] for key in set(right_counts) - common)
        output_columns = (
            len(left.columns)
            + len(right.columns)
            - len(
                {
                    pair
                    for pair in zip(left_on, right_on, strict=True)
                    if pair[0] == pair[1]
                }
            )
        )
        if estimate > self.settings.max_import_rows:
            raise ValueError("join result exceeds row limit")
        if output_columns > self.settings.max_import_columns:
            raise ValueError("join result exceeds column limit")
        if estimate * output_columns > self.settings.max_import_cells:
            raise ValueError("join result exceeds cell allocation limit")
        left_part = left.rename(columns={"row_locator": "__left_row_locator"})
        right_part = right.rename(columns={"row_locator": "__right_row_locator"})
        return left_part.merge(
            right_part,
            how=how,
            left_on=left_on,
            right_on=right_on,
            suffixes=("_left", "_right"),
            sort=False,
            validate=operation.get("validate"),
        )

    def _stabilize_row_lineage(
        self,
        parent: pd.DataFrame,
        version: Mapping[str, Any],
        transformed: pd.DataFrame,
        operation: Mapping[str, Any],
        *,
        right_frame: pd.DataFrame | None,
        right_version: Mapping[str, Any] | None,
    ) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
        kind = str(operation["type"])
        result = transformed.copy()
        edges: list[dict[str, Any]] = []

        def locator(parts: Sequence[Any]) -> str:
            material = canonical_json(
                {"operation": dict(operation), "parents": [str(item) for item in parts]}
            )
            return "row_derived_" + hashlib.sha256(material.encode()).hexdigest()[:32]

        if kind == "join":
            new_locators: list[str] = []
            for _, row in result.iterrows():
                left_locator = row.get("__left_row_locator")
                right_locator = row.get("__right_row_locator")
                left_value = None if pd.isna(left_locator) else str(left_locator)
                right_value = None if pd.isna(right_locator) else str(right_locator)
                child = locator([left_value, right_value])
                new_locators.append(child)
                if left_value is not None:
                    edges.append(
                        {
                            "child_row_locator": child,
                            "parent_dataset_version_id": version["dataset_version_id"],
                            "parent_row_locator": left_value,
                            "relationship": "join_left",
                        }
                    )
                if right_value is not None and right_version is not None:
                    edges.append(
                        {
                            "child_row_locator": child,
                            "parent_dataset_version_id": right_version[
                                "dataset_version_id"
                            ],
                            "parent_row_locator": right_value,
                            "relationship": "join_right",
                        }
                    )
            result = result.drop(columns=["__left_row_locator", "__right_row_locator"])
            result.insert(0, "row_locator", new_locators)
            return result, edges
        if kind == "append":
            new_locators = []
            for _, row in result.iterrows():
                role = str(row["__lineage_role"])
                parent_locator = str(row["__parent_row_locator"])
                child = locator([role, parent_locator])
                new_locators.append(child)
                edge_version = version if role == "left" else right_version
                assert edge_version is not None
                edges.append(
                    {
                        "child_row_locator": child,
                        "parent_dataset_version_id": edge_version["dataset_version_id"],
                        "parent_row_locator": parent_locator,
                        "relationship": f"append_{role}",
                    }
                )
            result = result.drop(columns=["__lineage_role", "__parent_row_locator"])
            result.insert(0, "row_locator", new_locators)
            return result, edges
        if kind == "melt":
            variable_name = str(operation.get("variable_name", "variable"))
            parent_locators = result["row_locator"].astype(str).tolist()
            variables = result[variable_name].astype(str).tolist()
            new_locators = [
                locator([parent_locator, variable])
                for parent_locator, variable in zip(
                    parent_locators, variables, strict=True
                )
            ]
            result["row_locator"] = new_locators
            edges.extend(
                {
                    "child_row_locator": child,
                    "parent_dataset_version_id": version["dataset_version_id"],
                    "parent_row_locator": parent_locator,
                    "relationship": "melt_source",
                }
                for child, parent_locator in zip(
                    new_locators, parent_locators, strict=True
                )
            )
            return result, edges
        if kind in {"aggregate", "group_aggregate", "pivot"}:
            raw_groups = (
                operation.get("group_by", [])
                if kind != "pivot"
                else operation.get("index", [])
            )
            groups = [self._column_name(version, str(item)) for item in raw_groups]
            locators: list[str] = []
            for index, row in result.iterrows():
                mask = pd.Series(True, index=parent.index)
                for group in groups:
                    value = row[group]
                    mask &= (
                        parent[group].isna()
                        if pd.isna(value)
                        else parent[group] == value
                    )
                parents = sorted(parent.loc[mask, "row_locator"].astype(str).tolist())
                child = locator([index, *parents])
                locators.append(child)
                edges.extend(
                    {
                        "child_row_locator": child,
                        "parent_dataset_version_id": version["dataset_version_id"],
                        "parent_row_locator": parent_locator,
                        "relationship": "aggregate_member"
                        if kind != "pivot"
                        else "pivot_member",
                    }
                    for parent_locator in parents
                )
            result.insert(0, "row_locator", locators)
            return result, edges
        if "row_locator" not in result or not result["row_locator"].is_unique:
            raise ValueError("transform did not preserve stable row identity")
        parent_set = set(parent["row_locator"].astype(str))
        for child in result["row_locator"].astype(str):
            if child not in parent_set:
                raise ValueError("transform produced an unattributed row locator")
            edges.append(
                {
                    "child_row_locator": child,
                    "parent_dataset_version_id": version["dataset_version_id"],
                    "parent_row_locator": child,
                    "relationship": "preserved",
                }
            )
        return result, edges

    def _transform_column_lineage(
        self,
        version: Mapping[str, Any],
        transformed: pd.DataFrame,
        operation: Mapping[str, Any],
        *,
        right_version: Mapping[str, Any] | None,
    ) -> tuple[dict[str, str], list[dict[str, Any]]]:
        kind = str(operation["type"])
        left_by_name = {str(item["source_name"]): item for item in version["columns"]}
        right_by_name = (
            {str(item["source_name"]): item for item in right_version["columns"]}
            if right_version is not None
            else {}
        )
        rename_inverse: dict[str, str] = {}
        if kind == "rename":
            for column_id, new_name in dict(operation["mapping"]).items():
                rename_inverse[str(new_name)] = self._column_name(
                    version, str(column_id)
                )
        derived_names: set[str] = set()
        explicit_parents: dict[
            str, list[tuple[Mapping[str, Any], Mapping[str, Any]]]
        ] = {}
        if kind == "derive":
            name = str(operation["name"])
            derived_names.add(name)
            ids = [str(operation["left_column_id"])]
            if operation.get("right_column_id"):
                ids.append(str(operation["right_column_id"]))
            explicit_parents[name] = [
                (
                    version,
                    next(
                        item
                        for item in version["columns"]
                        if item["column_id"] == column_id
                    ),
                )
                for column_id in ids
            ]
        elif kind in {"bin", "date_part"}:
            source = next(
                item
                for item in version["columns"]
                if item["column_id"] == str(operation["column_id"])
            )
            default = f"{source['source_name']}_{'bin' if kind == 'bin' else operation['part']}"
            name = str(operation.get("name", default))
            derived_names.add(name)
            explicit_parents[name] = [(version, source)]
        elif kind in {"aggregate", "group_aggregate"}:
            for metric in operation["metrics"]:
                name = str(metric["name"])
                derived_names.add(name)
                source = next(
                    item
                    for item in version["columns"]
                    if item["column_id"] == str(metric["column_id"])
                )
                explicit_parents[name] = [(version, source)]
        elif kind == "melt":
            names = {
                str(operation.get("variable_name", "variable")),
                str(operation.get("value_name", "value")),
            }
            parents = [
                (
                    version,
                    next(
                        item
                        for item in version["columns"]
                        if item["column_id"] == str(column_id)
                    ),
                )
                for column_id in operation["value_vars"]
            ]
            for name in names:
                derived_names.add(name)
                explicit_parents[name] = parents
        elif kind == "pivot":
            parents = [
                (
                    version,
                    next(
                        item
                        for item in version["columns"]
                        if item["column_id"]
                        in {str(operation["columns"]), str(operation["values"])}
                    ),
                )
            ]
            index_names = {
                self._column_name(version, str(item))
                for item in operation.get("index", [])
            }
            for name in transformed.columns:
                if name not in index_names and name != "row_locator":
                    derived_names.add(name)
                    explicit_parents[name] = parents

        identities: dict[str, str] = {}
        edges: list[dict[str, Any]] = []
        for output_name in transformed.columns:
            parents: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
            preserve = False
            source_name = rename_inverse.get(output_name, output_name)
            if output_name in explicit_parents:
                parents = explicit_parents[output_name]
            elif kind == "join":
                if output_name.endswith("_left") and output_name[:-5] in left_by_name:
                    parents = [(version, left_by_name[output_name[:-5]])]
                elif (
                    output_name.endswith("_right")
                    and output_name[:-6] in right_by_name
                    and right_version is not None
                ):
                    parents = [(right_version, right_by_name[output_name[:-6]])]
                else:
                    if output_name in left_by_name:
                        parents.append((version, left_by_name[output_name]))
                    if output_name in right_by_name and right_version is not None:
                        parents.append((right_version, right_by_name[output_name]))
                preserve = len(parents) == 1
            elif kind == "append":
                if output_name in left_by_name:
                    parents.append((version, left_by_name[output_name]))
                if output_name in right_by_name and right_version is not None:
                    parents.append((right_version, right_by_name[output_name]))
                unique_ids = {str(item[1]["column_id"]) for item in parents}
                preserve = len(unique_ids) == 1
            elif source_name in left_by_name and output_name not in derived_names:
                parents = [(version, left_by_name[source_name])]
                preserve = True
            if preserve and parents:
                column_id = str(parents[0][1]["column_id"])
            else:
                parent_keys = sorted(
                    f"{parent_version['dataset_version_id']}:{column['column_id']}"
                    for parent_version, column in parents
                )
                material = canonical_json(
                    {
                        "operation": dict(operation),
                        "output": output_name,
                        "parents": parent_keys,
                    }
                )
                column_id = (
                    "col_derived_" + hashlib.sha256(material.encode()).hexdigest()[:32]
                )
            identities[output_name] = column_id
            seen: set[tuple[str, str]] = set()
            for parent_version, parent_column in parents:
                key = (
                    str(parent_version["dataset_version_id"]),
                    str(parent_column["column_id"]),
                )
                if key in seen:
                    continue
                seen.add(key)
                edges.append(
                    {
                        "child_column_id": column_id,
                        "parent_dataset_version_id": key[0],
                        "parent_column_id": key[1],
                        "edge_type": "preserved" if preserve else "derived",
                        "operation": dict(operation),
                    }
                )
        return identities, edges

    def _apply_transform(
        self,
        frame: pd.DataFrame,
        version: Mapping[str, Any],
        operation: Mapping[str, Any],
    ) -> pd.DataFrame:
        kind = operation.get("type")

        def column(key: str = "column_id") -> str:
            return self._column_name(version, str(operation[key]))

        if kind == "select":
            names = [
                self._column_name(version, str(item))
                for item in operation["column_ids"]
            ]
            return frame[
                ["row_locator", *[item for item in names if item != "row_locator"]]
            ].copy()
        if kind == "rename":
            mapping = {
                self._column_name(version, str(key)): str(value)
                for key, value in dict(operation["mapping"]).items()
            }
            if "row_locator" in mapping or len(set(mapping.values())) != len(mapping):
                raise ValueError("invalid rename mapping")
            return frame.rename(columns=mapping)
        if kind == "cast":
            allowed = {
                "string": "string",
                "float": "float64",
                "integer": "Int64",
                "boolean": "boolean",
                "datetime": "datetime64[ns]",
            }
            target = str(operation["target_type"])
            if target not in allowed:
                raise ValueError("unsupported cast type")
            result = frame.copy()
            try:
                result[column()] = result[column()].astype(allowed[target])
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "cast values are incompatible with target type"
                ) from exc
            return result
        if kind == "filter":
            series = frame[column()]
            value = operation.get("value")
            operator = str(operation.get("operator"))
            try:
                if operator == "eq":
                    mask = series == value
                elif operator == "ne":
                    mask = series != value
                elif operator == "gt":
                    mask = series > value
                elif operator == "gte":
                    mask = series >= value
                elif operator == "lt":
                    mask = series < value
                elif operator == "lte":
                    mask = series <= value
                elif operator == "is_null":
                    mask = series.isna()
                elif operator == "not_null":
                    mask = series.notna()
                elif operator == "in":
                    if not isinstance(value, list) or not value:
                        raise ValueError(
                            "in filter requires a non-empty bounded value list"
                        )
                    if len(value) > self.settings.max_vector_items:
                        raise ValueError(
                            "filter value list exceeds configured vector limit"
                        )
                    mask = series.isin(value)
                else:
                    raise ValueError("unsupported filter operator")
            except TypeError as exc:
                raise ValueError(
                    "filter value is incompatible with column type"
                ) from exc
            return frame.loc[mask].copy()
        if kind == "sort":
            names = [
                self._column_name(version, str(item))
                for item in operation["column_ids"]
            ]
            return frame.sort_values(
                names,
                ascending=not bool(operation.get("descending", False)),
                kind="mergesort",
            )
        if kind == "derive":
            result = frame.copy()
            left = result[column("left_column_id")]
            right = operation.get("value")
            if operation.get("right_column_id"):
                right = result[
                    self._column_name(version, str(operation["right_column_id"]))
                ]
            if (
                not pd.api.types.is_numeric_dtype(left)
                or (
                    isinstance(right, pd.Series)
                    and not pd.api.types.is_numeric_dtype(right)
                )
                or (not isinstance(right, pd.Series) and not isinstance(right, Number))
            ):
                raise ValueError("derive operands must be numeric")
            operators = {
                "add": lambda: left + right,
                "subtract": lambda: left - right,
                "multiply": lambda: left * right,
                "divide": lambda: left / right,
            }
            operator = str(operation.get("operator"))
            if operator not in operators:
                raise ValueError("unsupported derive operator")
            result[str(operation["name"])] = operators[operator]()
            return result
        if kind == "recode":
            result = frame.copy()
            result[column()] = result[column()].replace(dict(operation["mapping"]))
            return result
        if kind == "bin":
            result = frame.copy()
            result[str(operation.get("name", f"{column()}_bin"))] = pd.cut(
                result[column()],
                bins=list(operation["boundaries"]),
                labels=operation.get("labels"),
            ).astype("string")
            return result
        if kind == "impute":
            result = frame.copy()
            series = result[column()]
            method = operation.get("method")
            if method == "value":
                value = operation.get("value")
            elif method == "mean":
                value = series.mean()
            elif method == "median":
                value = series.median()
            elif method == "mode":
                modes = series.mode()
                if modes.empty:
                    raise ValueError("cannot impute mode for empty column")
                value = modes.iloc[0]
            else:
                raise ValueError("unsupported imputation method")
            result[column()] = series.fillna(value)
            return result
        if kind == "sample":
            seed = operation.get("seed")
            if not isinstance(seed, int):
                raise ValueError("sample requires integer seed")
            return frame.sample(
                n=operation.get("n"), frac=operation.get("fraction"), random_state=seed
            )
        if kind == "date_part":
            result = frame.copy()
            values = pd.to_datetime(result[column()], errors="raise")
            part = str(operation["part"])
            if part not in {"year", "month", "day", "dayofweek", "hour"}:
                raise ValueError("unsupported date part")
            result[str(operation.get("name", f"{column()}_{part}"))] = getattr(
                values.dt, part
            )
            return result
        if kind in {"aggregate", "group_aggregate"}:
            groups = [
                self._column_name(version, str(item))
                for item in operation.get("group_by", [])
            ]
            functions = {"sum", "mean", "median", "min", "max", "count", "std"}
            named: dict[str, tuple[str, str]] = {}
            for metric in operation["metrics"]:
                function = str(metric["function"])
                if function not in functions:
                    raise ValueError("unsupported aggregate function")
                named[str(metric["name"])] = (
                    self._column_name(version, str(metric["column_id"])),
                    function,
                )
            if groups:
                return frame.groupby(groups, dropna=False).agg(**named).reset_index()
            return frame.agg(**named).to_frame().T
        if kind == "melt":
            ids = [
                self._column_name(version, str(item))
                for item in operation.get("id_vars", [])
            ]
            values = [
                self._column_name(version, str(item))
                for item in operation["value_vars"]
            ]
            if "row_locator" not in ids:
                ids.insert(0, "row_locator")
            variable_name = str(operation.get("variable_name", "variable"))
            value_name = str(operation.get("value_name", "value"))
            melt_frame = frame
            renamed_value: str | None = None
            if value_name in frame.columns:
                renamed_value = "__melt_source_value"
                while renamed_value in frame.columns:
                    renamed_value += "_"
                melt_frame = frame.rename(columns={value_name: renamed_value})
                values = [
                    renamed_value if item == value_name else item for item in values
                ]
                ids = [renamed_value if item == value_name else item for item in ids]
            result = melt_frame.melt(
                id_vars=ids,
                value_vars=values,
                var_name=variable_name,
                value_name=value_name,
            )
            if renamed_value is not None:
                result[variable_name] = result[variable_name].replace(
                    {renamed_value: value_name}
                )
            return result
        if kind == "pivot":
            index = [
                self._column_name(version, str(item))
                for item in operation.get("index", [])
            ]
            columns = self._column_name(version, str(operation["columns"]))
            values = self._column_name(version, str(operation["values"]))
            function = str(operation.get("function", "first"))
            if function not in {"first", "sum", "mean", "min", "max", "count"}:
                raise ValueError("unsupported pivot function")
            return frame.pivot_table(
                index=index, columns=columns, values=values, aggfunc=function
            ).reset_index()
        raise ValueError("unsupported transform type")
