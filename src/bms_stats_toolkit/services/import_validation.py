"""Content-sniffed, pre-allocation bounded tabular import readers."""

from __future__ import annotations

import csv
from io import BytesIO, TextIOWrapper
import json
from pathlib import Path
from typing import Any, Sequence
import zipfile

from openpyxl import load_workbook
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.persistence.metadata import canonical_json


class BoundedImportReader:
    """Read only after format-specific metadata/allocation guards pass."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def sniff(self, payload: bytes) -> str:
        if payload.startswith(b"PAR1") and payload.endswith(b"PAR1"):
            return "parquet"
        if payload.startswith(b"PK"):
            self._guard_xlsx_archive(payload)
            return "xlsx"
        try:
            text = payload[: min(len(payload), 64 * 1024)].decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("unsupported dataset content") from exc
        nonempty = [line for line in text.splitlines() if line.strip()]
        if nonempty and all(line.lstrip().startswith("{") for line in nonempty):
            return "jsonl"
        if nonempty and "\t" in nonempty[0]:
            return "tsv"
        if nonempty and "," in nonempty[0]:
            return "csv"
        if len(nonempty) >= 2:
            return "csv"
        raise ValueError("unsupported dataset content")

    def parse(self, payload: bytes, kind: str) -> tuple[pd.DataFrame, str]:
        try:
            if kind in {"csv", "tsv"}:
                frame = self._parse_delimited(payload, "\t" if kind == "tsv" else ",")
                media = "text/tab-separated-values" if kind == "tsv" else "text/csv"
                return frame, media
            if kind == "jsonl":
                return self._parse_jsonl(payload), "application/x-ndjson"
            if kind == "parquet":
                return self._parse_parquet(payload), "application/vnd.apache.parquet"
            if kind == "xlsx":
                return (
                    self._parse_xlsx(payload),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
        except (
            UnicodeError,
            json.JSONDecodeError,
            csv.Error,
            zipfile.BadZipFile,
        ) as exc:
            raise ValueError(f"invalid {kind} dataset content") from exc
        raise ValueError("unsupported dataset format")

    def _parse_delimited(self, payload: bytes, delimiter: str) -> pd.DataFrame:
        wrapper = TextIOWrapper(BytesIO(payload), encoding="utf-8-sig", newline="")
        try:
            reader = csv.reader(wrapper, delimiter=delimiter, strict=True)
            headers = next(reader, None)
            if not headers:
                raise ValueError("delimited dataset is empty")
            self._guard_width(headers)
            records: list[list[Any]] = []
            for row_number, row in enumerate(reader, start=1):
                if row_number > self.settings.max_import_rows:
                    raise ValueError("dataset exceeds configured row limit")
                if len(row) != len(headers):
                    raise ValueError("delimited row width does not match header")
                self._guard_cells(row)
                if (len(records) + 1) * len(headers) > self.settings.max_import_cells:
                    raise ValueError("dataset exceeds configured cell allocation limit")
                records.append([None if item == "" else item for item in row])
            frame = pd.DataFrame(records, columns=headers)
            for column in frame.columns:
                try:
                    frame[column] = pd.to_numeric(frame[column], errors="raise")
                except (TypeError, ValueError):
                    pass
            return frame
        finally:
            wrapper.detach()

    def _parse_jsonl(self, payload: bytes) -> pd.DataFrame:
        wrapper = TextIOWrapper(BytesIO(payload), encoding="utf-8-sig", newline="")
        records: list[dict[str, Any]] = []
        columns: set[str] = set()
        try:
            for line in wrapper:
                if not line.strip():
                    continue
                if len(records) >= self.settings.max_import_rows:
                    raise ValueError("dataset exceeds configured row limit")
                if len(line) > self.settings.max_decompressed_bytes:
                    raise ValueError("JSONL row exceeds allocation limit")
                item = json.loads(line)
                if not isinstance(item, dict):
                    raise ValueError("JSONL rows must be objects")
                if self._json_depth(item) > self.settings.max_json_nesting:
                    raise ValueError("JSONL nesting exceeds configured nesting limit")
                self._guard_width(list(item))
                self._guard_cells(
                    [
                        value if isinstance(value, str) else canonical_json(value)
                        for value in item.values()
                    ]
                )
                columns.update(str(key) for key in item)
                if len(columns) > self.settings.max_import_columns:
                    raise ValueError("dataset column count is outside supported bounds")
                if (len(records) + 1) * max(
                    1, len(columns)
                ) > self.settings.max_import_cells:
                    raise ValueError("dataset exceeds configured cell allocation limit")
                records.append({str(key): value for key, value in item.items()})
            if not records:
                raise ValueError("JSONL dataset is empty")
            return pd.DataFrame.from_records(records)
        finally:
            wrapper.detach()

    @staticmethod
    def _json_depth(value: Any) -> int:
        if isinstance(value, dict):
            return 1 + max(
                (BoundedImportReader._json_depth(item) for item in value.values()),
                default=0,
            )
        if isinstance(value, list):
            return 1 + max(
                (BoundedImportReader._json_depth(item) for item in value), default=0
            )
        return 0

    def _guard_width(self, values: Sequence[Any]) -> None:
        if not values or len(values) > self.settings.max_import_columns:
            raise ValueError("dataset column count is outside supported bounds")
        self._guard_cells(values)

    def _guard_cells(self, values: Sequence[Any]) -> None:
        for value in values:
            if (
                value is not None
                and len(str(value)) > self.settings.max_cell_characters
            ):
                raise ValueError("dataset cell exceeds configured cell limit")

    def _guard_xlsx_archive(self, payload: bytes) -> None:
        with zipfile.ZipFile(BytesIO(payload)) as archive:
            members = archive.infolist()
            if len(members) > self.settings.max_archive_members:
                raise ValueError("XLSX archive member count exceeds limit")
            total_size = 0
            names: set[str] = set()
            for member in members:
                name = member.filename.replace("\\", "/")
                if name.startswith("/") or ".." in Path(name).parts:
                    raise ValueError("XLSX archive contains an unsafe path")
                if member.flag_bits & 0x1:
                    raise ValueError("encrypted XLSX content is unsupported")
                total_size += member.file_size
                if total_size > self.settings.max_decompressed_bytes:
                    raise ValueError("XLSX decompressed bytes exceed configured limit")
                ratio = member.file_size / max(1, member.compress_size)
                if ratio > self.settings.max_archive_compression_ratio:
                    raise ValueError("XLSX compression ratio exceeds configured limit")
                names.add(name)
            if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
                raise ValueError("ZIP content is not an XLSX workbook")
            if any(
                name.startswith("xl/externalLinks/") or name.endswith("vbaProject.bin")
                for name in names
            ):
                raise ValueError("XLSX external links or macros are unsupported")
            for name in names:
                if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                    if b"<f" in archive.read(name):
                        raise ValueError("XLSX formulas are unsupported")

    def _parse_xlsx(self, payload: bytes) -> pd.DataFrame:
        self._guard_xlsx_archive(payload)
        workbook = load_workbook(
            BytesIO(payload), read_only=True, data_only=False, keep_links=False
        )
        try:
            worksheet = workbook.active
            if worksheet is None:
                raise ValueError("XLSX workbook contains no active sheet")
            rows = worksheet.iter_rows(values_only=False)
            header_cells = next(rows, None)
            if not header_cells:
                raise ValueError("XLSX sheet is empty")
            headers = [cell.value for cell in header_cells]
            if any(value is None for value in headers):
                raise ValueError("XLSX headers must all be present")
            self._guard_width(headers)
            records: list[list[Any]] = []
            for row_number, cells in enumerate(rows, start=1):
                if row_number > self.settings.max_import_rows:
                    raise ValueError("dataset exceeds configured row limit")
                if len(cells) > self.settings.max_import_columns:
                    raise ValueError("dataset column count is outside supported bounds")
                if any(cell.data_type == "f" for cell in cells):
                    raise ValueError("XLSX formulas are unsupported")
                values = [cell.value for cell in cells]
                self._guard_cells(values)
                if (len(records) + 1) * len(headers) > self.settings.max_import_cells:
                    raise ValueError("dataset exceeds configured cell allocation limit")
                records.append(values)
            return pd.DataFrame(records, columns=[str(item) for item in headers])
        finally:
            workbook.close()

    def validate_parquet_file(
        self, parquet: pq.ParquetFile, *, check_decompressed_bytes: bool = True
    ) -> pq.FileMetaData:
        metadata = parquet.metadata
        if metadata.num_rows > self.settings.max_import_rows:
            raise ValueError("dataset exceeds configured row limit")
        if not 1 <= metadata.num_columns <= self.settings.max_import_columns:
            raise ValueError("dataset column count is outside supported bounds")
        if metadata.num_row_groups > self.settings.max_parquet_row_groups:
            raise ValueError("Parquet row-group count exceeds configured limit")
        if metadata.num_rows * metadata.num_columns > self.settings.max_import_cells:
            raise ValueError("dataset exceeds configured cell allocation limit")
        if check_decompressed_bytes:
            uncompressed = sum(
                metadata.row_group(index).total_byte_size
                for index in range(metadata.num_row_groups)
            )
            if uncompressed > self.settings.max_decompressed_bytes:
                raise ValueError("Parquet decompressed bytes exceed configured limit")
        if self._arrow_nesting(parquet.schema_arrow) > self.settings.max_json_nesting:
            raise ValueError("Parquet schema nesting exceeds configured nesting limit")
        return metadata

    def read_parquet_file(self, payload: bytes) -> pq.ParquetFile:
        if not (payload.startswith(b"PAR1") and payload.endswith(b"PAR1")):
            raise ValueError("invalid Parquet content signature")
        try:
            parquet = pq.ParquetFile(pa.BufferReader(payload))
        except Exception as exc:
            raise ValueError(
                "invalid, encrypted, or unsupported Parquet content"
            ) from exc
        self.validate_parquet_file(parquet, check_decompressed_bytes=True)
        return parquet

    def _parse_parquet(self, payload: bytes) -> pd.DataFrame:
        parquet = self.read_parquet_file(payload)
        return parquet.read().to_pandas()

    @staticmethod
    def _arrow_nesting(schema: pa.Schema) -> int:
        def depth(data_type: pa.DataType) -> int:
            if pa.types.is_struct(data_type):
                return 1 + max((depth(field.type) for field in data_type), default=0)
            if pa.types.is_list(data_type) or pa.types.is_large_list(data_type):
                return 1 + depth(data_type.value_type)
            if pa.types.is_map(data_type):
                return 1 + max(depth(data_type.key_type), depth(data_type.item_type))
            return 0

        return max((depth(field.type) for field in schema), default=0)
