"""Immutable dataset import, inspection, profiling, and transform services."""

from __future__ import annotations

import csv
import hashlib
from io import BytesIO, StringIO
import json
from numbers import Number
import os
from pathlib import Path
import re
import stat
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pa_csv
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

MAX_IMPORT_ROWS = 5_000_000
MAX_IMPORT_COLUMNS = 1_024
MAX_CELL_CHARACTERS = 1_000_000
RECORD_VARIABLE_ROLES = frozenset({"numeric_predictors", "categorical_predictors"})
_LOCAL_PARQUET_PREFIX = "local_parquet:"
_SHA256_HEX = re.compile(r"^[0-9a-fA-F]{64}$")
_MULTI_COLUMN_DICT_ROLES = frozenset(
    {
        "columns",
        "objectives",
        "numeric_predictors",
        "categorical_predictors",
        "random_slope_predictors",
    }
)
_TOOL_DICT_ROLES = frozenset(
    {
        ("descriptive.summary", "columns"),
        ("descriptive.state_occupancy", "columns"),
        ("descriptive.state_occupancy", "event_indicators"),
        ("inference.correlation_matrix", "columns"),
        ("ranking.classification_metrics", "comparison_series"),
        ("ranking.pareto_front", "rows"),
        ("ranking.pareto_front", "objectives"),
    }
)
_STATE_OCCUPANCY_STRING_ROLES = frozenset(
    {
        "states",
        "groups",
        "observation_ids",
        "unit_ids",
        "pair_ids",
        "replica_ids",
        "segment_ids",
        "exclusion_reasons",
    }
)
_STATE_OCCUPANCY_FLOAT_ROLES = frozenset(
    {
        "times",
        "durations",
        "interval_starts",
        "interval_ends",
        "weights",
        "values",
    }
)
_STATE_OCCUPANCY_LIST_ROLES = frozenset({"additional_flags"})
_STATE_OCCUPANCY_SINGLE_ROLES = (
    _STATE_OCCUPANCY_STRING_ROLES
    | _STATE_OCCUPANCY_FLOAT_ROLES
    | _STATE_OCCUPANCY_LIST_ROLES
)
_TOOL_MATRIX_2D_ROLES = frozenset(
    {
        ("multivariate.pca", "matrix"),
        ("models.logistic_regression", "x"),
        ("models.logistic_regression", "X"),
        ("multivariate.distance_clustering", "distance_matrix"),
        ("multivariate.distance_clustering", "matrix"),
        ("doe.fit_quadratic_response_surface", "design_rows"),
    }
)
_STRING_VECTOR_ROLES = frozenset(
    {
        "groups",
        "subject_ids",
        "within_levels",
        "factor_a",
        "factor_b",
        "group_ids",
        "sample_labels",
        "group_labels",
        "pair_labels",
    }
)
_TOOL_STRING_VECTOR_ROLES = frozenset({("inference.adjust_p_values", "labels")})
_TOOL_INT_VECTOR_ROLES = frozenset(
    {
        ("ranking.classification_metrics", "labels"),
        ("ranking.classification_metrics", "y_true"),
        ("models.logistic_regression", "y"),
    }
)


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
            if kind == "parquet":
                return self._import_parquet_bytes(
                    workspace_id=workspace_id,
                    name=name,
                    filename=filename,
                    payload=payload,
                    dataset_id=dataset_id,
                    import_operation=operation,
                    source=source,
                )
            if kind in {"csv", "tsv"}:
                return self._import_delimited_bytes(
                    workspace_id=workspace_id,
                    name=name,
                    filename=filename,
                    payload=payload,
                    kind=kind,
                    dataset_id=dataset_id,
                    import_operation=operation,
                    source=source,
                )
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

    @staticmethod
    def _validate_column_names(
        names: Sequence[str], *, allow_internal_row_locator: bool = False
    ) -> None:
        if len(set(names)) != len(names):
            raise ValueError("dataset column names must be unique")
        if "row_locator" in names and not allow_internal_row_locator:
            raise ValueError("row_locator is a reserved column name")
        for col_name in names:
            if not col_name or len(col_name) > 500 or "\x00" in col_name:
                raise ValueError("dataset column name is invalid")

    @staticmethod
    def _semantic_type_arrow(data_type: pa.DataType) -> str:
        if pa.types.is_boolean(data_type):
            return "boolean"
        if (
            pa.types.is_integer(data_type)
            or pa.types.is_floating(data_type)
            or pa.types.is_decimal(data_type)
        ):
            return "continuous"
        if (
            pa.types.is_timestamp(data_type)
            or pa.types.is_date(data_type)
            or pa.types.is_time(data_type)
        ):
            return "datetime"
        return "categorical"

    def _guard_arrow_string_lengths(self, batch: pa.RecordBatch) -> None:
        max_chars = self.settings.max_cell_characters
        for col_idx in range(batch.num_columns):
            col = batch.column(col_idx)
            col_type = col.type
            if pa.types.is_dictionary(col_type):
                val_type = col_type.value_type
                if pa.types.is_string(val_type) or pa.types.is_large_string(val_type):
                    lengths = pc.utf8_length(col.dictionary)
                    max_len = pc.max(lengths).as_py()
                    if max_len is not None and int(max_len) > max_chars:
                        raise ValueError("dataset cell exceeds character limit")
            elif pa.types.is_string(col_type) or pa.types.is_large_string(col_type):
                lengths = pc.utf8_length(col)
                max_len = pc.max(lengths).as_py()
                if max_len is not None and int(max_len) > max_chars:
                    raise ValueError("dataset cell exceeds character limit")
            elif (pa.types.is_list(col_type) or pa.types.is_large_list(col_type)) and (
                pa.types.is_string(col_type.value_type)
                or pa.types.is_large_string(col_type.value_type)
            ):
                flattened = pc.list_flatten(pc.drop_null(col))
                if len(flattened) > 0:
                    lengths = pc.utf8_length(pc.drop_null(flattened))
                    max_len = pc.max(lengths).as_py()
                    if max_len is not None and int(max_len) > max_chars:
                        raise ValueError("dataset cell exceeds character limit")
            elif max_chars < 64 and col.null_count < len(col):
                lengths = pc.utf8_length(pc.cast(col, pa.string()))
                max_len = pc.max(lengths).as_py()
                if max_len is not None and int(max_len) > max_chars:
                    raise ValueError("dataset cell exceeds character limit")

    def _import_delimited_bytes(
        self,
        *,
        workspace_id: str,
        name: str,
        filename: str,
        payload: bytes,
        kind: str,
        dataset_id: str,
        import_operation: Mapping[str, Any],
        source: ArtifactReceipt,
    ) -> dict[str, Any]:
        workspace = self.metadata.get_workspace(workspace_id)
        if workspace is None:
            raise KeyError("workspace does not exist")
        operation_id = str(import_operation["import_operation_id"])
        delimiter = chr(9) if kind == "tsv" else ","
        media_type = "text/tab-separated-values" if kind == "tsv" else "text/csv"
        clean_payload = (
            payload[3:] if payload.startswith(bytes([0xEF, 0xBB, 0xBF])) else payload
        )
        if not clean_payload.strip():
            raise ValueError("delimited dataset is empty")
        # Parse and validate header row before Arrow allocates column buffers
        nl_pos = clean_payload.find(b"\n")
        header_bytes = clean_payload if nl_pos == -1 else clean_payload[:nl_pos]
        header_bytes = header_bytes.rstrip(b"\r")
        try:
            header_text = header_bytes.decode("utf-8")
            headers = next(
                csv.reader(StringIO(header_text), delimiter=delimiter, strict=True),
                None,
            )
        except (UnicodeError, csv.Error) as exc:
            raise ValueError(f"invalid {kind} dataset content") from exc
        if not headers:
            raise ValueError("delimited dataset is empty")
        if len(headers) > self.settings.max_import_columns:
            raise ValueError("dataset column count is outside supported bounds")
        for header in headers:
            if len(header) > self.settings.max_cell_characters:
                raise ValueError("dataset cell exceeds character limit")
        self._validate_column_names(headers, allow_internal_row_locator=False)

        def _open_csv_stream(
            column_types: dict[str, pa.DataType] | None = None,
        ) -> pa_csv.CSVStreamingReader:
            return pa_csv.open_csv(
                pa.BufferReader(clean_payload),
                read_options=pa_csv.ReadOptions(block_size=4 * 1024 * 1024),
                parse_options=pa_csv.ParseOptions(delimiter=delimiter),
                convert_options=pa_csv.ConvertOptions(
                    column_types=column_types,
                    null_values=[""],
                    strings_can_be_null=True,
                    quoted_strings_can_be_null=False,
                    include_missing_columns=False,
                    timestamp_parsers=[],
                    true_values=[],
                    false_values=[],
                ),
            )

        column_types_override: dict[str, pa.DataType] = {}
        max_retries = len(headers) + 2
        for _attempt in range(max_retries):
            try:
                reader = _open_csv_stream(column_types_override or None)
            except pa.ArrowInvalid as exc:
                msg = str(exc)
                if "Expected" in msg and "columns" in msg:
                    raise ValueError(
                        "delimited row width does not match header"
                    ) from exc
                raise ValueError(f"invalid {kind} dataset content") from exc
            input_schema = reader.schema
            if len(input_schema) != len(headers):
                raise ValueError("delimited row width does not match header")
            promoted_null = False
            for field in input_schema:
                if (
                    pa.types.is_null(field.type)
                    and field.name not in column_types_override
                ):
                    column_types_override[str(field.name)] = pa.string()
                    promoted_null = True
            if promoted_null:
                continue
            out_fields = [
                pa.field("row_locator", pa.string(), nullable=False),
                *list(input_schema),
            ]
            out_schema = pa.schema(out_fields)
            null_counts = [0] * len(out_fields)
            row_count = 0
            prefix = f"row_{source.sha256[:20]}_"
            sink = pa.BufferOutputStream()
            retry_promoted = False
            try:
                with pq.ParquetWriter(sink, out_schema, compression="zstd") as writer:
                    wrote_any = False
                    while True:
                        try:
                            batch = reader.read_next_batch()
                        except StopIteration:
                            break
                        batch_rows = batch.num_rows
                        if batch_rows == 0:
                            continue
                        if row_count + batch_rows > self.settings.max_import_rows:
                            raise ValueError("dataset exceeds configured row limit")
                        if (row_count + batch_rows) * len(
                            headers
                        ) > self.settings.max_import_cells:
                            raise ValueError(
                                "dataset exceeds configured cell allocation limit"
                            )
                        self._guard_arrow_string_lengths(batch)
                        indices = pa.array(
                            np.arange(row_count, row_count + batch_rows, dtype=np.int64)
                        )
                        padded = pc.utf8_lpad(
                            pc.cast(indices, pa.string()), 12, padding="0"
                        )
                        locators = pc.binary_join_element_wise(prefix, padded, "")
                        arrays = [
                            locators,
                            *[batch.column(i) for i in range(batch.num_columns)],
                        ]
                        for idx, arr in enumerate(arrays):
                            null_counts[idx] += int(arr.null_count)
                        writer.write_batch(
                            pa.RecordBatch.from_arrays(arrays, schema=out_schema)
                        )
                        row_count += batch_rows
                        wrote_any = True
                    if not wrote_any:
                        empty_arrays = [
                            pa.array([], type=field.type) for field in out_schema
                        ]
                        writer.write_table(
                            pa.Table.from_arrays(empty_arrays, schema=out_schema)
                        )
            except pa.ArrowInvalid as exc:
                msg = str(exc)
                if "Expected" in msg and "columns" in msg:
                    raise ValueError(
                        "delimited row width does not match header"
                    ) from exc
                m = re.search(r"In CSV column #([0-9]+):", msg)
                if m is not None:
                    col_idx = int(m.group(1))
                    if 0 <= col_idx < len(headers):
                        cname = headers[col_idx]
                        cur_type = column_types_override.get(
                            cname, input_schema.field(col_idx).type
                        )
                        if pa.types.is_integer(cur_type):
                            column_types_override[cname] = pa.float64()
                            retry_promoted = True
                        elif not pa.types.is_string(cur_type):
                            column_types_override[cname] = pa.string()
                            retry_promoted = True
                if retry_promoted:
                    continue
                raise ValueError(f"invalid {kind} dataset content") from exc
            break
        else:
            raise ValueError(f"invalid {kind} dataset content")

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
        parquet_bytes = sink.getvalue().to_pybytes()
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
        for ordinal, field in enumerate(out_schema):
            col_name = str(field.name)
            physical = str(field.type)
            fingerprint = hashlib.sha256(
                f"{source.sha256}\x00{ordinal}\x00{col_name}\x00{physical}".encode()
            ).hexdigest()
            deterministic_id = (
                "col_"
                + hashlib.sha256(
                    f"{source.sha256}\x00{ordinal}\x00{col_name}".encode()
                ).hexdigest()[:32]
            )
            column_records.append(
                {
                    "column_id": deterministic_id,
                    "source_ordinal": ordinal,
                    "source_name": col_name,
                    "display_name": col_name,
                    "physical_type": physical,
                    "semantic_type": self._semantic_type_arrow(field.type),
                    "nullable": bool(null_counts[ordinal] > 0),
                    "missing_count": int(null_counts[ordinal]),
                    "column_fingerprint": fingerprint,
                }
            )
        schema_payload = {"schema_version": "1.0", "columns": column_records}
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
        source_payload = {
            "source_id": source_record["source_id"],
            "kind": kind,
            "filename": filename,
            "size_bytes": len(payload),
            "sha256": source.sha256,
        }
        operation = {"type": "import", "parameters": {}}
        dataset_manifest = self.artifacts.put_json(
            {
                "schema_version": "1.0",
                "manifest_type": "dataset_version",
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "dataset_version_id": dataset_version_id,
                "name": name.strip() or "Dataset",
                "source": source_payload,
                "shape": {"rows": row_count, "columns": len(out_schema)},
                "columns": column_records,
                "parent_version_id": None,
                "operation": operation,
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
            },
            kind="manifest",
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
                    "parent_version_id": None,
                    "source_id": source_record["source_id"],
                    "operation_type": "import",
                    "operation": operation,
                    "row_count": row_count,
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
                column_lineage=[],
                row_lineage=[],
                artifacts=[],
                import_operation_id=operation_id,
                expected_dataset_revision=1,
                expected_workspace_revision=int(
                    import_operation["expected_workspace_revision"]
                ),
            )
        except Exception as exc:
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

    def _import_parquet_bytes(
        self,
        *,
        workspace_id: str,
        name: str,
        filename: str,
        payload: bytes,
        dataset_id: str,
        import_operation: Mapping[str, Any],
        source: ArtifactReceipt,
    ) -> dict[str, Any]:
        workspace = self.metadata.get_workspace(workspace_id)
        if workspace is None:
            raise KeyError("workspace does not exist")
        operation_id = str(import_operation["import_operation_id"])
        media_type = "application/vnd.apache.parquet"
        parquet_file = BoundedImportReader(self.settings).read_parquet_file(payload)
        input_schema = parquet_file.schema_arrow
        col_names = [str(field.name) for field in input_schema]
        self._validate_column_names(col_names, allow_internal_row_locator=False)
        source_record = self.metadata.register_source(
            {
                "workspace_id": workspace_id,
                "kind": "parquet",
                "original_filename": filename,
                "media_type": media_type,
                "detected_format": "parquet",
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
                "kind": "parquet",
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
        out_fields = [
            pa.field("row_locator", pa.string(), nullable=False),
            *list(input_schema),
        ]
        out_schema = pa.schema(out_fields)
        null_counts = [0] * len(out_fields)
        row_count = 0
        prefix = f"row_{source.sha256[:20]}_"
        sink = pa.BufferOutputStream()
        with pq.ParquetWriter(sink, out_schema, compression="zstd") as writer:
            wrote_any = False
            for batch in parquet_file.iter_batches(batch_size=65_536):
                self._guard_arrow_string_lengths(batch)
                batch_rows = batch.num_rows
                if batch_rows == 0:
                    continue
                indices = pa.array(
                    np.arange(row_count, row_count + batch_rows, dtype=np.int64)
                )
                padded = pc.utf8_lpad(pc.cast(indices, pa.string()), 12, padding="0")
                locators = pc.binary_join_element_wise(prefix, padded, "")
                arrays = [
                    locators,
                    *[batch.column(i) for i in range(batch.num_columns)],
                ]
                for idx, arr in enumerate(arrays):
                    null_counts[idx] += int(arr.null_count)
                writer.write_batch(
                    pa.RecordBatch.from_arrays(arrays, schema=out_schema)
                )
                row_count += batch_rows
                wrote_any = True
            if not wrote_any:
                empty_arrays = [pa.array([], type=field.type) for field in out_schema]
                writer.write_table(
                    pa.Table.from_arrays(empty_arrays, schema=out_schema)
                )
        parquet_bytes = sink.getvalue().to_pybytes()
        parquet = self.artifacts.put_bytes(
            parquet_bytes,
            kind="dataset_parquet",
            media_type=media_type,
        )
        self.metadata.register_import_artifact(
            operation_id,
            parquet.as_record(workspace_id=workspace_id),
            stage="normalized",
        )
        column_records: list[dict[str, Any]] = []
        for ordinal, field in enumerate(out_schema):
            col_name = str(field.name)
            physical = str(field.type)
            fingerprint = hashlib.sha256(
                f"{source.sha256}\x00{ordinal}\x00{col_name}\x00{physical}".encode()
            ).hexdigest()
            deterministic_id = (
                "col_"
                + hashlib.sha256(
                    f"{source.sha256}\x00{ordinal}\x00{col_name}".encode()
                ).hexdigest()[:32]
            )
            column_records.append(
                {
                    "column_id": deterministic_id,
                    "source_ordinal": ordinal,
                    "source_name": col_name,
                    "display_name": col_name,
                    "physical_type": physical,
                    "semantic_type": self._semantic_type_arrow(field.type),
                    "nullable": bool(null_counts[ordinal] > 0),
                    "missing_count": int(null_counts[ordinal]),
                    "column_fingerprint": fingerprint,
                }
            )
        schema_payload = {"schema_version": "1.0", "columns": column_records}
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
        source_payload = {
            "source_id": source_record["source_id"],
            "kind": "parquet",
            "filename": filename,
            "size_bytes": len(payload),
            "sha256": source.sha256,
        }
        operation = {"type": "import", "parameters": {}}
        dataset_manifest = self.artifacts.put_json(
            {
                "schema_version": "1.0",
                "manifest_type": "dataset_version",
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "dataset_version_id": dataset_version_id,
                "name": name.strip() or "Dataset",
                "source": source_payload,
                "shape": {"rows": row_count, "columns": len(out_schema)},
                "columns": column_records,
                "parent_version_id": None,
                "operation": operation,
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
            },
            kind="manifest",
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
                    "parent_version_id": None,
                    "source_id": source_record["source_id"],
                    "operation_type": "import",
                    "operation": operation,
                    "row_count": row_count,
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
                column_lineage=[],
                row_lineage=[],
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

    def _resolve_allowed_local_parquet(self, local_path: str) -> Path:
        if not self.settings.allowed_local_parquet_roots:
            raise ValueError(
                "local parquet registration is disabled; BMS_STATS_ALLOWED_PARQUET_ROOTS is empty"
            )
        if not isinstance(local_path, str) or not local_path or "\x00" in local_path:
            raise ValueError("local_path must be a non-empty file path")
        raw_path = Path(local_path)
        if not raw_path.is_absolute():
            raise ValueError("local_path must be an absolute path")
        allowed_roots: list[Path] = []
        for raw_root in self.settings.allowed_local_parquet_roots:
            if not raw_root or "\x00" in raw_root:
                continue
            root_real = Path(os.path.realpath(raw_root))
            if root_real.is_dir():
                allowed_roots.append(root_real)
        if not allowed_roots:
            raise ValueError("no configured allowed local parquet roots exist")
        resolved = Path(os.path.realpath(raw_path))
        if not any(
            resolved != root and resolved.is_relative_to(root) for root in allowed_roots
        ):
            raise ValueError("local_path resolves outside allowed parquet roots")
        if resolved.suffix.lower() != ".parquet":
            raise ValueError("local_path must reference a .parquet file")
        if not resolved.exists() or not resolved.is_file():
            raise ValueError("local_path does not reference a readable file")
        return resolved

    @staticmethod
    def _hash_and_verify_parquet_file(resolved: Path) -> tuple[str, int]:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(resolved, flags)
        except OSError as exc:
            raise ValueError("local_path is not a readable regular file") from exc
        try:
            meta = os.fstat(fd)
            if not stat.S_ISREG(meta.st_mode):
                raise ValueError("local_path must reference a regular file")
            file_size = int(meta.st_size)
            if file_size < 8:
                raise ValueError("invalid Parquet content signature")
            hasher = hashlib.sha256()
            head = b""
            tail = b""
            while True:
                chunk = os.read(fd, 1024 * 1024)
                if not chunk:
                    break
                if len(head) < 4:
                    head += chunk[: 4 - len(head)]
                tail = (tail + chunk)[-4:]
                hasher.update(chunk)
        finally:
            os.close(fd)
        if head != b"PAR1" or tail != b"PAR1":
            raise ValueError("invalid Parquet content signature")
        return hasher.hexdigest(), file_size

    def register_local_parquet(self, **kwargs: Any) -> dict[str, Any]:
        with self.coordination.mutation():
            return self._register_local_parquet(**kwargs)

    def _register_local_parquet(
        self,
        *,
        workspace_id: str,
        name: str,
        local_path: str,
        expected_sha256: str,
    ) -> dict[str, Any]:
        workspace = self.metadata.get_workspace(workspace_id)
        if workspace is None:
            raise KeyError("workspace does not exist")
        if (
            not isinstance(expected_sha256, str)
            or _SHA256_HEX.fullmatch(expected_sha256) is None
        ):
            raise ValueError("expected_sha256 must be a 64-character hex string")
        resolved = self._resolve_allowed_local_parquet(local_path)
        actual_sha256, file_size = self._hash_and_verify_parquet_file(resolved)
        if actual_sha256 != expected_sha256.lower():
            raise ValueError("local parquet SHA-256 checksum mismatch")
        try:
            pf = pq.ParquetFile(resolved)
        except Exception as exc:
            raise ValueError("local_path is not a readable Parquet file") from exc
        metadata = BoundedImportReader(self.settings).validate_parquet_file(
            pf, check_decompressed_bytes=False
        )
        schema_arrow = pf.schema_arrow
        col_names = [str(field.name) for field in schema_arrow]
        self._validate_column_names(col_names, allow_internal_row_locator=False)
        row_count = int(metadata.num_rows)

        dataset_id = new_id("ds")
        operation = self.metadata.create_import_operation(
            workspace_id=workspace_id,
            operation_type="import",
            dataset_id=dataset_id,
            expected_dataset_revision=1,
        )
        operation_id = str(operation["import_operation_id"])
        try:
            source_receipt_payload = {
                "schema_version": "1.0",
                "kind": "local_parquet",
                "local_path": str(resolved),
                "sha256": actual_sha256,
                "size_bytes": file_size,
            }
            source = self.artifacts.put_json(source_receipt_payload, kind="source")
            self.metadata.register_import_artifact(
                operation_id,
                source.as_record(workspace_id=workspace_id),
                stage="source",
            )
            media_type = "application/vnd.apache.parquet"
            source_record = self.metadata.register_source(
                {
                    "workspace_id": workspace_id,
                    "kind": "parquet",
                    "original_filename": resolved.name,
                    "media_type": media_type,
                    "detected_format": "local_parquet",
                    "size_bytes": file_size,
                    "sha256": actual_sha256,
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
                    "kind": "local_parquet",
                    "filename": resolved.name,
                    "local_path": str(resolved),
                    "media_type": media_type,
                    "size_bytes": file_size,
                    "sha256": actual_sha256,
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
            column_records: list[dict[str, Any]] = []
            for ordinal, field in enumerate(schema_arrow):
                col_name = str(field.name)
                physical = str(field.type)
                missing_count = 0
                stats_seen = False
                for rg_idx in range(metadata.num_row_groups):
                    rg_col = metadata.row_group(rg_idx).column(ordinal)
                    if rg_col.is_stats_set and rg_col.statistics is not None:
                        if rg_col.statistics.has_null_count:
                            missing_count += int(rg_col.statistics.null_count)
                            stats_seen = True
                nullable = (
                    bool(missing_count > 0) if stats_seen else bool(field.nullable)
                )
                fingerprint = hashlib.sha256(
                    f"{actual_sha256}\x00{ordinal}\x00{col_name}\x00{physical}".encode()
                ).hexdigest()
                deterministic_id = (
                    "col_"
                    + hashlib.sha256(
                        f"{actual_sha256}\x00{ordinal}\x00{col_name}".encode()
                    ).hexdigest()[:32]
                )
                column_records.append(
                    {
                        "column_id": deterministic_id,
                        "source_ordinal": ordinal,
                        "source_name": col_name,
                        "display_name": col_name,
                        "physical_type": physical,
                        "semantic_type": self._semantic_type_arrow(field.type),
                        "nullable": nullable,
                        "missing_count": missing_count,
                        "column_fingerprint": fingerprint,
                    }
                )
            parquet_ref = self.artifacts.put_json(
                {
                    "schema_version": "1.0",
                    "kind": "local_parquet",
                    "local_path": str(resolved),
                    "sha256": actual_sha256,
                    "size_bytes": file_size,
                    "row_count": row_count,
                    "column_count": len(column_records),
                },
                kind="dataset_parquet_ref",
            )
            self.metadata.register_import_artifact(
                operation_id,
                parquet_ref.as_record(workspace_id=workspace_id),
                stage="normalized",
            )
            schema_payload = {"schema_version": "1.0", "columns": column_records}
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
            dataset_operation = {
                "type": "import",
                "parameters": {
                    "source": "local_parquet",
                    "local_path": str(resolved),
                    "sha256": actual_sha256,
                },
            }
            source_payload = {
                "source_id": source_record["source_id"],
                "kind": "local_parquet",
                "filename": resolved.name,
                "size_bytes": file_size,
                "sha256": actual_sha256,
            }
            dataset_manifest = self.artifacts.put_json(
                {
                    "schema_version": "1.0",
                    "manifest_type": "dataset_version",
                    "workspace_id": workspace_id,
                    "dataset_id": dataset_id,
                    "dataset_version_id": dataset_version_id,
                    "name": name.strip() or resolved.stem or "Dataset",
                    "source": source_payload,
                    "shape": {"rows": row_count, "columns": len(column_records)},
                    "columns": column_records,
                    "parent_version_id": None,
                    "operation": dataset_operation,
                    "parquet": {
                        "artifact_id": parquet_ref.artifact_id,
                        "sha256": actual_sha256,
                        "size_bytes": file_size,
                    },
                    "schema": {
                        "artifact_id": schema_artifact.artifact_id,
                        "sha256": schema_artifact.sha256,
                    },
                    "created_at": created_at,
                },
                kind="manifest",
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
            relation_key = f"{_LOCAL_PARQUET_PREFIX}{dataset_version_id}"
            version = self.metadata.publish_dataset_version(
                dataset={
                    "dataset_id": dataset_id,
                    "workspace_id": workspace_id,
                    "name": name.strip() or resolved.stem or "Dataset",
                },
                version={
                    "dataset_version_id": dataset_version_id,
                    "parent_version_id": None,
                    "source_id": source_record["source_id"],
                    "operation_type": "import",
                    "operation": dataset_operation,
                    "row_count": row_count,
                    "schema_artifact_id": schema_artifact.artifact_id,
                    "parquet_artifact_id": parquet_ref.artifact_id,
                    "parquet_sha256": actual_sha256,
                    "duckdb_relation_key": relation_key,
                    "dataset_fingerprint": hashlib.sha256(
                        (actual_sha256 + canonical_json(schema_payload)).encode()
                    ).hexdigest(),
                    "manifest_artifact_id": dataset_manifest.artifact_id,
                    "workspace_manifest_artifact_id": workspace_manifest.artifact_id,
                    "created_at": created_at,
                },
                columns=column_records,
                column_lineage=[],
                row_lineage=[],
                artifacts=[],
                import_operation_id=operation_id,
                expected_dataset_revision=1,
                expected_workspace_revision=int(
                    operation["expected_workspace_revision"]
                ),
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
        manifest = self._manifest(version)
        manifest["source"] = source_payload
        manifest["source_artifact"] = source
        manifest["source_manifest_artifact"] = source_manifest
        manifest["parquet_artifact"] = parquet_ref
        manifest["schema_artifact"] = schema_artifact
        manifest["dataset_manifest_artifact"] = dataset_manifest
        manifest["workspace_manifest_artifact"] = workspace_manifest
        return manifest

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

    def _local_parquet_path(self, version: Mapping[str, Any]) -> Path | None:
        relation_key = str(version.get("duckdb_relation_key") or "")
        if not relation_key.startswith(_LOCAL_PARQUET_PREFIX):
            return None
        operation = json.loads(str(version["operation_json"]))
        parameters = operation.get("parameters", {})
        raw_path = (
            parameters.get("local_path") if isinstance(parameters, Mapping) else None
        )
        if not isinstance(raw_path, str) or not raw_path:
            raise ValueError("local parquet metadata is incomplete")
        return self._resolve_allowed_local_parquet(raw_path)

    def _read_columns_arrow(
        self, version: Mapping[str, Any], source_names: Sequence[str]
    ) -> pa.Table:
        unique_names = list(dict.fromkeys(source_names))
        local_path = self._local_parquet_path(version)
        if local_path is not None:
            return pq.read_table(local_path, columns=unique_names)
        return self.analytics.read_columns_arrow(
            str(version["duckdb_relation_key"]), unique_names
        )

    def _frame(self, version_id: str) -> tuple[dict[str, Any], pd.DataFrame]:
        version = self.metadata.get_dataset_version(version_id)
        if version is None:
            raise KeyError("dataset version does not exist")
        local_path = self._local_parquet_path(version)
        if local_path is not None:
            frame = pq.read_table(local_path).to_pandas()
            if "row_locator" not in frame:
                sha_prefix = str(version["parquet_sha256"])[:20]
                frame.insert(
                    0,
                    "row_locator",
                    [f"row_{sha_prefix}_{index:012d}" for index in range(len(frame))],
                )
            return version, frame
        parquet_bytes = self.analytics.export_relation_parquet(
            version["duckdb_relation_key"]
        )
        return version, pq.read_table(BytesIO(parquet_bytes)).to_pandas()

    @staticmethod
    def _column_output_keys(
        version: Mapping[str, Any], column_ids: Sequence[str]
    ) -> list[str]:
        by_id = {str(col["column_id"]): col for col in version["columns"]}
        raw_names: list[str] = []
        for cid in column_ids:
            col = by_id.get(cid)
            if col is None:
                raise ValueError("unknown column ID")
            raw_names.append(str(col.get("display_name") or col["source_name"]))
        counts: dict[str, int] = {}
        for display in raw_names:
            counts[display] = counts.get(display, 0) + 1
        return [
            display if display and counts[display] == 1 else cid
            for cid, display in zip(column_ids, raw_names, strict=True)
        ]

    def column_display_names(
        self, version_id: str, column_ids: Sequence[str]
    ) -> list[str]:
        version = self.metadata.get_dataset_version(version_id)
        if version is None:
            raise KeyError("dataset version does not exist")
        return self._column_output_keys(version, column_ids)

    @staticmethod
    def _arrow_col_to_float64(column: pa.ChunkedArray, *, name: str) -> np.ndarray:
        if pa.types.is_boolean(column.type):
            raise ValueError(f"{name} must contain numeric values, not booleans")
        if not (
            pa.types.is_integer(column.type)
            or pa.types.is_floating(column.type)
            or pa.types.is_decimal(column.type)
        ):
            raise ValueError(f"{name} must contain numeric values")
        casted = (
            pc.cast(column, pa.float64()) if column.type != pa.float64() else column
        )
        return np.ascontiguousarray(
            casted.to_numpy(zero_copy_only=False), dtype=np.float64
        )

    @staticmethod
    def _arrow_col_to_int64(column: pa.ChunkedArray, *, name: str) -> np.ndarray:
        if pa.types.is_boolean(column.type):
            raise ValueError(f"{name} must contain integer values, not booleans")
        if column.null_count > 0:
            raise ValueError(f"{name} must not contain null values")
        if pa.types.is_integer(column.type):
            casted = (
                pc.cast(column, pa.int64()) if column.type != pa.int64() else column
            )
            return np.ascontiguousarray(
                casted.to_numpy(zero_copy_only=False), dtype=np.int64
            )
        if pa.types.is_floating(column.type):
            arr = np.asarray(column.to_numpy(zero_copy_only=False), dtype=np.float64)
            if not np.all(np.isfinite(arr)) or not np.all(arr == np.floor(arr)):
                raise ValueError(f"{name} must contain integer values")
            return np.ascontiguousarray(arr, dtype=np.int64)
        raise ValueError(f"{name} must contain integer values")

    @staticmethod
    def _arrow_col_is_string(data_type: pa.DataType) -> bool:
        if pa.types.is_string(data_type) or pa.types.is_large_string(data_type):
            return True
        if pa.types.is_dictionary(data_type):
            vt = data_type.value_type
            return pa.types.is_string(vt) or pa.types.is_large_string(vt)
        return False

    @staticmethod
    def _arrow_col_nullable_string(column: pa.ChunkedArray) -> pa.ChunkedArray:
        if pa.types.is_null(column.type):
            return pc.cast(column, pa.string())
        if pa.types.is_dictionary(column.type):
            vt = column.type.value_type
            if pa.types.is_string(vt) or pa.types.is_large_string(vt):
                return pc.cast(column, pa.string())
        return column

    @staticmethod
    def _arrow_col_nullable_float(column: pa.ChunkedArray) -> pa.ChunkedArray:
        if pa.types.is_null(column.type) or pa.types.is_decimal(column.type):
            return pc.cast(column, pa.float64())
        return column

    @staticmethod
    def _arrow_col_nullable_binary_int(column: pa.ChunkedArray) -> pa.ChunkedArray:
        if pa.types.is_null(column.type):
            return pc.cast(column, pa.int64())
        if pa.types.is_boolean(column.type):
            return pc.cast(column, pa.int8())
        return column

    @staticmethod
    def _arrow_col_nullable_string_list(column: pa.ChunkedArray) -> pa.ChunkedArray:
        if pa.types.is_null(column.type):
            return pc.cast(column, pa.list_(pa.string()))
        return column

    @classmethod
    def _arrow_col_state_occupancy_field(
        cls, column: pa.ChunkedArray, *, field_name: str
    ) -> pa.ChunkedArray:
        if field_name in _STATE_OCCUPANCY_STRING_ROLES:
            return cls._arrow_col_nullable_string(column)
        if field_name in _STATE_OCCUPANCY_FLOAT_ROLES:
            return cls._arrow_col_nullable_float(column)
        if field_name in _STATE_OCCUPANCY_LIST_ROLES:
            return cls._arrow_col_nullable_string_list(column)
        if field_name.startswith("event_indicators."):
            return cls._arrow_col_nullable_binary_int(column)
        return column

    def resolve_variables_columnar(
        self,
        version_id: str,
        variables: Mapping[str, Any],
        tool_id: str | None = None,
    ) -> dict[str, Any]:
        """Resolve role-to-column bindings directly from Arrow/Parquet into contiguous NumPy arrays."""
        version = self.metadata.get_dataset_version(version_id)
        if version is None:
            raise KeyError("dataset version does not exist")
        role_bindings: list[tuple[str, list[str], list[str]]] = []
        needed_names: list[str] = []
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
            role_bindings.append((role, column_ids, names))
            needed_names.extend(names)
        table = self._read_columns_arrow(version, needed_names)
        resolved: dict[str, Any] = {}
        for role, column_ids, names in role_bindings:
            pair = (tool_id, role) if tool_id is not None else (None, role)
            if tool_id == "descriptive.state_occupancy":
                if role == "columns":
                    keys = self._column_output_keys(version, column_ids)
                    resolved["columns"] = {
                        key: self._arrow_col_state_occupancy_field(
                            table[src], field_name=key
                        )
                        for key, src in zip(keys, names, strict=True)
                    }
                    continue
                if role == "event_indicators":
                    keys = self._column_output_keys(version, column_ids)
                    resolved["event_indicators"] = {
                        key: self._arrow_col_nullable_binary_int(table[src])
                        for key, src in zip(keys, names, strict=True)
                    }
                    continue
                if role in _STATE_OCCUPANCY_SINGLE_ROLES:
                    if len(names) != 1:
                        raise ValueError(
                            f"variable role '{role}' requires exactly one column"
                        )
                    resolved[role] = self._arrow_col_state_occupancy_field(
                        table[names[0]], field_name=role
                    )
                    continue
            if pair in _TOOL_MATRIX_2D_ROLES or (
                tool_id is None
                and role in {"matrix", "X", "design_rows"}
                and len(names) >= 1
            ):
                cols = [
                    self._arrow_col_to_float64(table[src], name=f"{role}.{cid}")
                    for cid, src in zip(column_ids, names, strict=True)
                ]
                resolved[role] = np.ascontiguousarray(
                    np.column_stack(cols), dtype=np.float64
                )
            elif pair in _TOOL_DICT_ROLES or role in _MULTI_COLUMN_DICT_ROLES:
                keys = self._column_output_keys(version, column_ids)
                if role == "categorical_predictors":
                    resolved[role] = {
                        key: table[src].to_pylist()
                        for key, src in zip(keys, names, strict=True)
                    }
                else:
                    resolved[role] = {
                        key: self._arrow_col_to_float64(
                            table[src], name=f"{role}.{key}"
                        )
                        for key, src in zip(keys, names, strict=True)
                    }
            elif len(names) == 1:
                col = table[names[0]]
                if pair in _TOOL_STRING_VECTOR_ROLES or role in _STRING_VECTOR_ROLES:
                    resolved[role] = col.to_pylist()
                elif pair in _TOOL_INT_VECTOR_ROLES or role == "y_true":
                    resolved[role] = self._arrow_col_to_int64(col, name=role)
                elif self._arrow_col_is_string(col.type):
                    resolved[role] = col.to_pylist()
                else:
                    resolved[role] = self._arrow_col_to_float64(col, name=role)
            else:
                keys = self._column_output_keys(version, column_ids)
                resolved[role] = {
                    key: (
                        table[src].to_pylist()
                        if self._arrow_col_is_string(table[src].type)
                        else self._arrow_col_to_float64(
                            table[src], name=f"{role}.{key}"
                        )
                    )
                    for key, src in zip(keys, names, strict=True)
                }
        return resolved

    def resolve_variables(
        self,
        version_id: str,
        variables: Mapping[str, Any],
        *,
        tool_id: str | None = None,
    ) -> dict[str, Any]:
        """Resolve allowlisted role-to-column bindings without dynamic SQL."""
        if tool_id is not None:
            return self.resolve_variables_columnar(
                version_id, variables, tool_id=tool_id
            )
        version = self.metadata.get_dataset_version(version_id)
        if version is None:
            raise KeyError("dataset version does not exist")
        role_bindings: list[tuple[str, list[str], list[str]]] = []
        needed_names: list[str] = []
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
            role_bindings.append((role, column_ids, names))
            needed_names.extend(names)
        table = self._read_columns_arrow(version, needed_names)
        resolved: dict[str, Any] = {}
        for role, column_ids, names in role_bindings:
            if len(names) == 1 and role not in RECORD_VARIABLE_ROLES:
                resolved[role] = [
                    self._json_row({"v": value})["v"]
                    for value in table[names[0]].to_pylist()
                ]
            else:
                col_lists = [table[src].to_pylist() for src in names]
                n_rows = table.num_rows
                resolved[role] = [
                    self._json_row(
                        {
                            cid: col_lists[col_idx][row_idx]
                            for col_idx, cid in enumerate(column_ids)
                        }
                    )
                    for row_idx in range(n_rows)
                ]
        return resolved

    def _preview_local_parquet(
        self,
        local_path: Path,
        *,
        offset: int,
        limit: int,
        sort_column: str | None,
        descending: bool,
    ) -> list[dict[str, Any]]:
        pf = pq.ParquetFile(local_path)
        total_rows = int(pf.metadata.num_rows)
        if offset >= total_rows or total_rows == 0:
            return []
        if sort_column is None:
            end = min(total_rows, offset + limit)
            cursor = 0
            tables: list[pa.Table] = []
            for rg_idx in range(pf.metadata.num_row_groups):
                rg_rows = int(pf.metadata.row_group(rg_idx).num_rows)
                rg_end = cursor + rg_rows
                if rg_end > offset and cursor < end:
                    rg_table = pf.read_row_group(rg_idx)
                    sl_start = max(0, offset - cursor)
                    sl_len = min(rg_end, end) - max(cursor, offset)
                    tables.append(rg_table.slice(sl_start, sl_len))
                cursor = rg_end
                if cursor >= end:
                    break
            if not tables:
                return []
            sliced = pa.concat_tables(tables) if len(tables) > 1 else tables[0]
            return [self._json_row(row) for row in sliced.to_pylist()]
        sort_table = pq.read_table(local_path, columns=[sort_column])
        order = pc.sort_indices(
            sort_table,
            sort_keys=[(sort_column, "descending" if descending else "ascending")],
        )
        take_indices = order.slice(offset, limit)
        sliced = pq.read_table(local_path).take(take_indices)
        return [self._json_row(row) for row in sliced.to_pylist()]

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
        local_path = self._local_parquet_path(version)
        if local_path is not None:
            rows = self._preview_local_parquet(
                local_path,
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
                "rows": rows,
            }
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

    def _profile_local_parquet(
        self, local_path: Path, version: Mapping[str, Any]
    ) -> dict[str, Any]:
        pf = pq.ParquetFile(local_path)
        row_count = int(pf.metadata.num_rows)
        columns = list(version["columns"])
        max_columns = min(
            self.settings.max_import_columns, self.settings.max_profile_columns
        )
        max_top_values = min(
            self.settings.max_response_surface_rows,
            self.settings.max_profile_top_values,
        )
        if len(columns) > max_columns:
            raise ValueError("profile exceeds configured column limit")
        if row_count > self.settings.max_import_rows:
            raise ValueError("profile exceeds configured row limit")
        if (
            len(columns) * (7 + 2 * max_top_values)
            > self.settings.max_profile_output_cells
        ):
            raise ValueError("profile exceeds configured output limit")
        profile_columns: list[dict[str, Any]] = []
        for column in columns:
            name = str(column["source_name"])
            col_table = pq.read_table(local_path, columns=[name])
            arr = col_table.column(0).combine_chunks()
            missing = int(arr.null_count)
            is_nested = (
                pa.types.is_list(arr.type)
                or pa.types.is_large_list(arr.type)
                or pa.types.is_struct(arr.type)
                or pa.types.is_map(arr.type)
            )
            if is_nested:
                serialized_non_null = [
                    canonical_json(entry) for entry in pc.drop_null(arr).to_pylist()
                ]
                distinct = len(set(serialized_non_null))
            else:
                serialized_non_null = []
                distinct = int(pc.count_distinct(arr).as_py() or 0)
            item: dict[str, Any] = {
                "column_id": str(column["column_id"]),
                "name": name,
                "physical_type": str(column["physical_type"]),
                "missing_count": missing,
                "distinct_count": distinct,
            }
            if (
                pa.types.is_integer(arr.type)
                or pa.types.is_floating(arr.type)
                or pa.types.is_decimal(arr.type)
            ):
                non_null = pc.drop_null(arr)
                if len(non_null) == 0:
                    item["summary"] = {}
                else:
                    f_arr = pc.cast(non_null, pa.float64()).to_numpy(
                        zero_copy_only=False
                    )
                    finite = f_arr[np.isfinite(f_arr)]
                    if finite.size == 0:
                        item["summary"] = {}
                    else:
                        item["summary"] = {
                            "min": float(np.min(finite)),
                            "max": float(np.max(finite)),
                            "mean": float(np.mean(finite)),
                            "stddev": (
                                float(np.std(finite, ddof=1))
                                if finite.size >= 2
                                else None
                            ),
                        }
            elif is_nested:
                counts_map: dict[str, int] = {}
                for entry in serialized_non_null:
                    counts_map[entry] = counts_map.get(entry, 0) + 1
                pairs = sorted(counts_map.items(), key=lambda pair: (-pair[1], pair[0]))
                item["top_values"] = [
                    {"value": value, "count": count}
                    for value, count in pairs[:max_top_values]
                ]
            else:
                non_null = pc.drop_null(arr)
                if len(non_null) == 0:
                    item["top_values"] = []
                else:
                    as_str = pc.cast(non_null, pa.string())
                    vc = pc.value_counts(as_str)
                    pairs = [
                        (str(entry["values"]), int(entry["counts"]))
                        for entry in vc.to_pylist()
                    ]
                    pairs.sort(key=lambda pair: (-pair[1], pair[0]))
                    item["top_values"] = [
                        {"value": value, "count": count}
                        for value, count in pairs[:max_top_values]
                    ]
            profile_columns.append(item)
        return {"row_count": row_count, "columns": profile_columns}

    def profile(self, version_id: str) -> dict[str, Any]:
        version = self.metadata.get_dataset_version(version_id)
        if version is None:
            raise KeyError("dataset version does not exist")
        local_path = self._local_parquet_path(version)
        if local_path is not None:
            bounded = self._profile_local_parquet(local_path, version)
            return {
                "dataset_version_id": version_id,
                "row_count": bounded["row_count"],
                "columns": bounded["columns"],
            }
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
            if isinstance(value, np.ndarray):
                result[key] = value.tolist()
            elif isinstance(value, (list, tuple, dict)):
                result[key] = value
            elif pd.isna(value):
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
