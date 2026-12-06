"""Batched descriptive summaries with sample SD, type-7 quartiles, and optional histograms."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import math
from typing import Any, Final

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from bms_stats_toolkit.tools._validation import effective_max_rows

MAX_DESCRIPTIVE_VECTOR_ITEMS: Final = 100_000
MAX_DESCRIPTIVE_COLUMNS: Final = 5_000
MAX_DESCRIPTIVE_TOTAL_ITEMS: Final = 500_000
MIN_HISTOGRAM_BINS: Final = 2
MAX_HISTOGRAM_BINS: Final = 200


@dataclass(frozen=True, slots=True)
class DescriptiveSummaryResult:
    keys: tuple[str, ...]
    columns: dict[str, dict[str, Any]]
    histogram_bins: int | None
    shared_bins: bool
    shared_edges: list[float] | None
    sd_convention: str = "sample_ddof_1"
    quantile_method: str = "type_7_linear"
    backend_package: str = "numpy"
    backend_version: str = np.__version__
    method_version: str = "1.0.0"


def _validate_histogram_bins(histogram_bins: int | None) -> int | None:
    if histogram_bins is None:
        return None
    if isinstance(histogram_bins, (bool, np.bool_)) or not isinstance(
        histogram_bins, int
    ):
        raise ValueError("histogram_bins must be an integer between 2 and 200")
    if not (MIN_HISTOGRAM_BINS <= histogram_bins <= MAX_HISTOGRAM_BINS):
        raise ValueError("histogram_bins must be an integer between 2 and 200")
    return int(histogram_bins)


def _validate_histogram_range(
    histogram_range: Sequence[float] | None,
) -> tuple[float, float] | None:
    if histogram_range is None:
        return None
    raw = list(histogram_range)
    if len(raw) != 2:
        raise ValueError(
            "histogram_range must contain exactly two finite numbers [min, max]"
        )
    bounds: list[float] = []
    for idx, item in enumerate(raw):
        if isinstance(item, (bool, np.bool_)) or not isinstance(item, (int, float)):
            raise ValueError(f"histogram_range[{idx}] must be a finite number")
        val = float(item)
        if not math.isfinite(val):
            raise ValueError(f"histogram_range[{idx}] must be a finite number")
        bounds.append(val)
    if bounds[0] >= bounds[1]:
        raise ValueError(
            "histogram_range[0] must be strictly less than histogram_range[1]"
        )
    return bounds[0], bounds[1]


def descriptive_summary(
    columns: Mapping[str, Iterable[float | None]],
    *,
    histogram_bins: int | None = None,
    shared_bins: bool = False,
    histogram_range: Sequence[float] | None = None,
) -> DescriptiveSummaryResult:
    """Compute per-column summary statistics (sample SD, type-7 quartiles) and optional histograms."""
    if not isinstance(columns, Mapping) or len(columns) < 1:
        raise ValueError("columns must contain at least 1 named column")
    if len(columns) > MAX_DESCRIPTIVE_COLUMNS:
        raise ValueError(
            f"columns must contain at most {MAX_DESCRIPTIVE_COLUMNS} columns"
        )
    if not isinstance(shared_bins, bool):
        raise ValueError("shared_bins must be a boolean")
    bins = _validate_histogram_bins(histogram_bins)
    explicit_range = _validate_histogram_range(histogram_range)
    if explicit_range is not None and bins is None:
        raise ValueError("histogram_range requires histogram_bins to be set")

    keys = tuple(str(key) for key in columns.keys())
    max_vec_items = effective_max_rows(MAX_DESCRIPTIVE_VECTOR_ITEMS)
    max_total_items = (
        max(MAX_DESCRIPTIVE_TOTAL_ITEMS, max_vec_items * max(1, len(keys)))
        if max_vec_items > MAX_DESCRIPTIVE_VECTOR_ITEMS
        else MAX_DESCRIPTIVE_TOTAL_ITEMS
    )
    parsed: dict[str, tuple[np.ndarray, int, int, int]] = {}
    total_items = 0

    for key in keys:
        raw_iterable = columns[key]
        if isinstance(raw_iterable, (pa.Array, pa.ChunkedArray)):
            n_col = len(raw_iterable)
            if n_col > max_vec_items:
                raise ValueError(
                    f"columns.{key} must contain at most {max_vec_items} items"
                )
            total_items += n_col
            if total_items > max_total_items:
                raise ValueError(
                    f"columns total item count must not exceed {max_total_items}"
                )
            if pa.types.is_boolean(raw_iterable.type) or not (
                pa.types.is_integer(raw_iterable.type)
                or pa.types.is_floating(raw_iterable.type)
                or pa.types.is_decimal(raw_iterable.type)
            ):
                raise ValueError(f"columns.{key} must contain numeric values or null")
            missing_count = int(raw_iterable.null_count)
            non_null = pc.drop_null(raw_iterable)
            if len(non_null) == 0:
                parsed[key] = (np.empty(0, dtype=np.float64), n_col, missing_count, 0)
            else:
                f_arr = pc.cast(non_null, pa.float64()).to_numpy(zero_copy_only=False)
                finite_mask = np.isfinite(f_arr)
                non_finite_count = int(f_arr.size - int(np.sum(finite_mask)))
                parsed[key] = (
                    np.ascontiguousarray(f_arr[finite_mask], dtype=np.float64),
                    n_col,
                    missing_count,
                    non_finite_count,
                )
            continue
        if isinstance(raw_iterable, np.ndarray):
            if raw_iterable.ndim != 1:
                raise ValueError(
                    f"columns.{key} must be a 1D array of numbers or nulls"
                )
            n_col = int(raw_iterable.shape[0])
            if n_col > max_vec_items:
                raise ValueError(
                    f"columns.{key} must contain at most {max_vec_items} items"
                )
            total_items += n_col
            if total_items > max_total_items:
                raise ValueError(
                    f"columns total item count must not exceed {max_total_items}"
                )
            if raw_iterable.dtype == np.bool_ or np.issubdtype(
                raw_iterable.dtype, np.bool_
            ):
                raise ValueError(f"columns.{key} must contain numeric values or null")
            if np.issubdtype(raw_iterable.dtype, np.integer):
                parsed[key] = (
                    np.ascontiguousarray(raw_iterable, dtype=np.float64),
                    n_col,
                    0,
                    0,
                )
                continue
            if np.issubdtype(raw_iterable.dtype, np.floating):
                f_arr = np.asarray(raw_iterable, dtype=np.float64)
                nan_mask = np.isnan(f_arr)
                inf_mask = np.isinf(f_arr)
                finite_mask = ~(nan_mask | inf_mask)
                parsed[key] = (
                    np.ascontiguousarray(f_arr[finite_mask], dtype=np.float64),
                    n_col,
                    int(np.sum(nan_mask)),
                    int(np.sum(inf_mask)),
                )
                continue
            if raw_iterable.dtype != object:
                raise ValueError(f"columns.{key} must contain numeric values or null")
        if isinstance(raw_iterable, (str, bytes)) or not isinstance(
            raw_iterable, Iterable
        ):
            raise ValueError(f"columns.{key} must be a list of numbers or nulls")
        raw_values = list(raw_iterable)
        if len(raw_values) > max_vec_items:
            raise ValueError(
                f"columns.{key} must contain at most {max_vec_items} items"
            )
        total_items += len(raw_values)
        if total_items > max_total_items:
            raise ValueError(
                f"columns total item count must not exceed {max_total_items}"
            )
        finite_vals: list[float] = []
        missing_count = 0
        non_finite_count = 0
        for item in raw_values:
            if item is None:
                missing_count += 1
                continue
            if isinstance(item, (bool, np.bool_)) or not isinstance(
                item, (int, float, np.integer, np.floating)
            ):
                raise ValueError(f"columns.{key} must contain numeric values or null")
            val = float(item)
            if not math.isfinite(val):
                non_finite_count += 1
                continue
            finite_vals.append(val)
        parsed[key] = (
            np.asarray(finite_vals, dtype=np.float64),
            len(raw_values),
            missing_count,
            non_finite_count,
        )

    shared_edges_arr: np.ndarray | None = None
    shared_edges_list: list[float] | None = None
    if bins is not None and (shared_bins or explicit_range is not None):
        if explicit_range is not None:
            shared_edges_arr = np.linspace(
                explicit_range[0], explicit_range[1], bins + 1, dtype=np.float64
            )
        else:
            non_empty = [arr for arr, _, _, _ in parsed.values() if arr.size > 0]
            if non_empty:
                pooled = np.concatenate(non_empty)
                shared_edges_arr = np.histogram_bin_edges(pooled, bins=bins)
        if shared_edges_arr is not None:
            shared_edges_list = [float(edge) for edge in shared_edges_arr]

    column_summaries: dict[str, dict[str, Any]] = {}
    for key in keys:
        arr, total_count, missing_count, non_finite_count = parsed[key]
        count = int(arr.size)
        if count == 0:
            column_summaries[key] = {
                "count": 0,
                "total_count": total_count,
                "missing_count": missing_count,
                "non_finite_count": non_finite_count,
                "mean": None,
                "median": None,
                "std": None,
                "variance": None,
                "min": None,
                "max": None,
                "q1": None,
                "q3": None,
                "iqr": None,
                "histogram": None,
            }
            continue

        q1_val, median_val, q3_val = np.quantile(
            arr, [0.25, 0.5, 0.75], method="linear"
        )
        mean_val = float(np.mean(arr))
        min_val = float(np.min(arr))
        max_val = float(np.max(arr))
        if count >= 2:
            variance_val: float | None = float(np.var(arr, ddof=1))
            std_val: float | None = float(np.std(arr, ddof=1))
        else:
            variance_val = None
            std_val = None

        histogram_payload: dict[str, Any] | None = None
        if bins is not None:
            if shared_edges_arr is not None:
                counts, edges = np.histogram(arr, bins=shared_edges_arr)
            else:
                counts, edges = np.histogram(arr, bins=bins)
            histogram_payload = {
                "bins": bins,
                "counts": [int(c) for c in counts],
                "edges": [float(e) for e in edges],
            }

        column_summaries[key] = {
            "count": count,
            "total_count": total_count,
            "missing_count": missing_count,
            "non_finite_count": non_finite_count,
            "mean": mean_val,
            "median": float(median_val),
            "std": std_val,
            "variance": variance_val,
            "min": min_val,
            "max": max_val,
            "q1": float(q1_val),
            "q3": float(q3_val),
            "iqr": float(q3_val - q1_val),
            "histogram": histogram_payload,
        }

    return DescriptiveSummaryResult(
        keys=keys,
        columns=column_summaries,
        histogram_bins=bins,
        shared_bins=shared_bins,
        shared_edges=shared_edges_list,
    )


__all__ = [
    "DescriptiveSummaryResult",
    "MAX_DESCRIPTIVE_COLUMNS",
    "MAX_DESCRIPTIVE_TOTAL_ITEMS",
    "MAX_DESCRIPTIVE_VECTOR_ITEMS",
    "descriptive_summary",
]
