"""Immutable dataset import, inspection, profiling, and transform services."""

from __future__ import annotations

from io import BytesIO
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from openpyxl import load_workbook
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.persistence.analytics import AnalyticsStore
from bms_stats_toolkit.persistence.artifacts import ArtifactReceipt, ArtifactStore
from bms_stats_toolkit.persistence.metadata import MetadataStore, canonical_json, new_id

MAX_IMPORT_ROWS = 250_000
MAX_IMPORT_COLUMNS = 1_024
MAX_CELL_CHARACTERS = 1_000_000


class DatasetService:
    def __init__(
        self,
        metadata: MetadataStore,
        artifacts: ArtifactStore,
        analytics: AnalyticsStore,
        *,
        settings: Settings,
    ) -> None:
        self.metadata = metadata
        self.artifacts = artifacts
        self.analytics = analytics
        self.settings = settings

    def import_bytes(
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
        extension = Path(filename).suffix.lower()
        parsers = {
            ".csv": "csv",
            ".tsv": "tsv",
            ".jsonl": "jsonl",
            ".ndjson": "jsonl",
            ".parquet": "parquet",
            ".xlsx": "xlsx",
        }
        kind = parsers.get(extension)
        if kind is None:
            raise ValueError("unsupported dataset format")
        frame, media_type = self._parse(payload, kind)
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
        )

    def import_inline(
        self,
        *,
        workspace_id: str,
        name: str,
        records: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        source_bytes = canonical_json(list(records)).encode()
        if len(source_bytes) > self.settings.max_execution_body_bytes:
            raise ValueError("inline dataset exceeds execution body limit")
        frame = pd.DataFrame.from_records(records)
        return self._import_frame(
            workspace_id=workspace_id,
            name=name,
            filename="inline.json",
            kind="inline",
            media_type="application/json",
            source_bytes=source_bytes,
            frame=frame,
            parent_version_id=None,
            operation={"type": "import", "parameters": {"source": "inline"}},
        )

    def _parse(self, payload: bytes, kind: str) -> tuple[pd.DataFrame, str]:
        stream = BytesIO(payload)
        try:
            if kind == "csv":
                return pd.read_csv(stream, encoding="utf-8"), "text/csv"
            if kind == "tsv":
                return pd.read_csv(
                    stream, sep="\t", encoding="utf-8"
                ), "text/tab-separated-values"
            if kind == "jsonl":
                return pd.read_json(stream, lines=True), "application/x-ndjson"
            if kind == "parquet":
                if not (payload.startswith(b"PAR1") and payload.endswith(b"PAR1")):
                    raise ValueError("invalid Parquet content signature")
                return pq.read_table(
                    stream
                ).to_pandas(), "application/vnd.apache.parquet"
            if kind == "xlsx":
                if not payload.startswith(b"PK"):
                    raise ValueError("invalid XLSX content signature")
                workbook = load_workbook(
                    stream, read_only=True, data_only=True, keep_links=False
                )
                try:
                    worksheet = workbook.active
                    if worksheet is None:
                        raise ValueError("XLSX workbook contains no active sheet")
                    rows = worksheet.iter_rows(values_only=True)
                    headers = next(rows, None)
                    if not headers:
                        raise ValueError("XLSX sheet is empty")
                    if any(value is None for value in headers):
                        raise ValueError("XLSX headers must all be present")
                    return (
                        pd.DataFrame(rows, columns=[str(item) for item in headers]),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                finally:
                    workbook.close()
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid {kind} dataset content") from exc
        raise ValueError("unsupported dataset format")

    def _validate_frame(
        self, frame: pd.DataFrame, *, allow_internal_row_locator: bool = False
    ) -> None:
        if len(frame) > MAX_IMPORT_ROWS:
            raise ValueError(f"dataset exceeds {MAX_IMPORT_ROWS} row limit")
        if len(frame.columns) == 0 or len(frame.columns) > MAX_IMPORT_COLUMNS:
            raise ValueError("dataset column count is outside supported bounds")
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
            if not lengths.empty and int(lengths.max()) > MAX_CELL_CHARACTERS:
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
    ) -> dict[str, Any]:
        if self.metadata.get_workspace(workspace_id) is None:
            raise KeyError("workspace does not exist")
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
        source: ArtifactReceipt | None = None
        source_record: dict[str, Any] | None = None
        if source_bytes is not None:
            source = self.artifacts.put_bytes(
                source_bytes, kind="source", media_type=media_type
            )
            self.metadata.register_artifact(source.as_record(workspace_id=workspace_id))
            source_record = self.metadata.register_source(
                {
                    "workspace_id": workspace_id,
                    "kind": kind,
                    "original_filename": filename,
                    "media_type": media_type,
                    "detected_format": kind,
                    "size_bytes": len(source_bytes),
                    "sha256": source.sha256,
                    "artifact_id": source.artifact_id,
                }
            )
        column_records: list[dict[str, Any]] = []
        for ordinal, column_name in enumerate(frame.columns):
            series = frame[column_name]
            fingerprint = hashlib.sha256(
                f"{source_sha}\x00{ordinal}\x00{column_name}\x00{series.dtype}".encode()
            ).hexdigest()
            column_records.append(
                {
                    "column_id": new_id("col"),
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
        self.metadata.register_artifact(
            schema_artifact.as_record(workspace_id=workspace_id)
        )
        self.metadata.register_artifact(parquet.as_record(workspace_id=workspace_id))
        dataset_version_id = new_id("dsv")
        relation = self.analytics.register_dataset(
            dataset_version_id=dataset_version_id,
            workspace_id=workspace_id,
            artifact_store=self.artifacts,
            artifact=parquet,
        )
        version = self.metadata.register_dataset_version(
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
            },
            columns=column_records,
        )
        manifest = self._manifest(version)
        manifest["source"] = (
            {
                "source_id": source_record["source_id"],
                "kind": kind,
                "filename": filename,
                "size_bytes": len(source_bytes),
                "sha256": source.sha256,
            }
            if source and source_record
            else None
        )
        manifest["source_artifact"] = source
        manifest["parquet_artifact"] = parquet
        manifest["schema_artifact"] = schema_artifact
        self.metadata.record_audit(
            "dataset.import" if parent_version_id is None else "dataset.transform",
            workspace_id=workspace_id,
            entity_id=dataset_version_id,
            status="completed",
            detail={"rows": len(frame), "columns": len(frame.columns), "kind": kind},
        )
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
            names = [self._column_name(version, str(item)) for item in raw_ids]
            if "row_locator" in names:
                raise ValueError("row locator cannot be used as an analysis variable")
            if len(names) == 1:
                resolved[role] = [
                    self._json_row({"v": value})["v"]
                    for value in frame[names[0]].tolist()
                ]
            else:
                resolved[role] = [
                    self._json_row(row)
                    for row in frame[names].to_dict(orient="records")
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
        version, frame = self._frame(version_id)
        columns: list[dict[str, Any]] = []
        for column in version["columns"]:
            name = column["source_name"]
            series = frame[name]
            item: dict[str, Any] = {
                "column_id": column["column_id"],
                "name": name,
                "physical_type": column["physical_type"],
                "missing_count": int(series.isna().sum()),
                "distinct_count": int(series.nunique(dropna=True)),
            }
            if pd.api.types.is_numeric_dtype(series):
                clean = series.dropna()
                item["summary"] = (
                    {
                        "min": float(clean.min()),
                        "max": float(clean.max()),
                        "mean": float(clean.mean()),
                        "stddev": float(clean.std(ddof=1)) if len(clean) > 1 else None,
                    }
                    if len(clean)
                    else {}
                )
            else:
                counts = series.dropna().astype(str).value_counts().head(20)
                item["top_values"] = [
                    {"value": key, "count": int(value)} for key, value in counts.items()
                ]
            columns.append(item)
        return {
            "dataset_version_id": version_id,
            "row_count": len(frame),
            "columns": columns,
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
        version, frame = self._frame(version_id)
        transformed = self._apply_transform(frame, version, operation)
        if len(transformed) > MAX_IMPORT_ROWS:
            raise ValueError("transform result exceeds row limit")
        if "row_locator" not in transformed:
            transformed.insert(
                0,
                "row_locator",
                [
                    "row_derived_"
                    + hashlib.sha256(
                        f"{version_id}\x00{canonical_json(operation)}\x00{index}".encode()
                    ).hexdigest()[:32]
                    for index in range(len(transformed))
                ],
            )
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
        )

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
            result[column()] = result[column()].astype(allowed[target])
            return result
        if kind == "filter":
            series = frame[column()]
            value = operation.get("value")
            operators = {
                "eq": series == value,
                "ne": series != value,
                "gt": series > value,
                "gte": series >= value,
                "lt": series < value,
                "lte": series <= value,
                "is_null": series.isna(),
                "not_null": series.notna(),
                "in": series.isin(value if isinstance(value, list) else [value]),
            }
            operator = str(operation.get("operator"))
            if operator not in operators:
                raise ValueError("unsupported filter operator")
            return frame.loc[operators[operator]].copy()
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
        if kind == "aggregate":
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
            return frame.melt(
                id_vars=ids,
                value_vars=values,
                var_name=str(operation.get("variable_name", "variable")),
                value_name=str(operation.get("value_name", "value")),
            )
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
