"""Two-level stratified hierarchical summary over an expected (outer, inner) grid."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from typing import Any, Final

import numpy as np

MAX_OUTER_STRATA: Final = 500
MAX_INNER_COORDINATES: Final = 500
MAX_SERIES: Final = 5_000
MAX_TOTAL_CELLS: Final = 500_000


@dataclass(frozen=True, slots=True)
class HierarchicalSummaryResult:
    outer_keys: tuple[str, ...]
    value_mode: str
    has_valid_data: bool | None
    mean: float | None
    outer_support_fraction: float | None
    coordinate_support_fraction: float | None
    valid_outer_count: int | None
    expected_outer_count: int | None
    valid_coordinate_count: int | None
    expected_coordinate_count: int | None
    between_variance: float | None
    between_range: list[float] | None
    stratum_mean_median: float | None
    stratum_mean_iqr: float | None
    strata: dict[str, dict[str, Any]] | None
    series_keys: tuple[str, ...] | None
    series_results: dict[str, dict[str, Any]] | None
    sd_convention: str = "sample_ddof_1"
    quantile_method: str = "type_7_linear"
    backend_package: str = "numpy"
    backend_version: str = np.__version__
    method_version: str = "1.0.0"


def _validate_expected(
    expected: Mapping[str, Sequence[str]],
) -> dict[str, list[str]]:
    if not isinstance(expected, Mapping) or len(expected) < 1:
        raise ValueError("expected must contain at least 1 outer stratum")
    if len(expected) > MAX_OUTER_STRATA:
        raise ValueError(
            f"expected must contain at most {MAX_OUTER_STRATA} outer strata"
        )
    normalized: dict[str, list[str]] = {}
    for outer_key, inner_seq in expected.items():
        outer = str(outer_key)
        if not outer:
            raise ValueError("expected outer keys must be non-empty strings")
        if isinstance(inner_seq, (str, bytes)) or not isinstance(inner_seq, Sequence):
            raise ValueError(
                f"expected.{outer} must be a list of inner coordinate identifiers"
            )
        inner_list = [str(item) for item in inner_seq]
        if not inner_list:
            raise ValueError(
                f"expected.{outer} must contain at least 1 inner coordinate"
            )
        if len(inner_list) > MAX_INNER_COORDINATES:
            raise ValueError(
                f"expected.{outer} must contain at most {MAX_INNER_COORDINATES} inner coordinates"
            )
        if any(not item for item in inner_list):
            raise ValueError(
                f"expected.{outer} inner identifiers must be non-empty strings"
            )
        if len(set(inner_list)) != len(inner_list):
            raise ValueError(
                f"expected.{outer} must not contain duplicate inner coordinates"
            )
        normalized[outer] = inner_list
    return normalized


def _coerce_cell(raw: Any, *, value_mode: str, path: str) -> float | None:
    if raw is None:
        return None
    if value_mode == "boolean_fraction":
        if isinstance(raw, (bool, np.bool_)):
            return 1.0 if bool(raw) else 0.0
        if isinstance(raw, (int, float, np.integer, np.floating)):
            val = float(raw)
            if val in (0.0, 1.0):
                return val
        raise ValueError(
            f"{path} must be a boolean or 0/1 value in boolean_fraction mode"
        )
    if isinstance(raw, (bool, np.bool_)) or not isinstance(
        raw, (int, float, np.integer, np.floating)
    ):
        raise ValueError(f"{path} must be a finite number or null")
    val = float(raw)
    if not math.isfinite(val):
        raise ValueError(f"{path} must be a finite number or null")
    return val


def _summarize_single_grid(
    grid: Mapping[str, Mapping[str, Any]],
    expected_map: Mapping[str, list[str]],
    *,
    value_mode: str,
    prefix: str,
) -> dict[str, Any]:
    if not isinstance(grid, Mapping):
        raise ValueError(
            f"{prefix} must be an object mapping outer keys to inner value maps"
        )
    strata: dict[str, dict[str, Any]] = {}
    stratum_means: list[float] = []
    valid_count = 0
    expected_count = sum(len(inners) for inners in expected_map.values())

    for outer, expected_inner in expected_map.items():
        inner_map = grid.get(outer)
        if inner_map is None:
            inner_map = {}
        elif not isinstance(inner_map, Mapping):
            raise ValueError(f"{prefix}.{outer} must be an object")

        valid_values: list[float] = []
        valid_inner: list[str] = []
        for inner in expected_inner:
            if inner not in inner_map:
                continue
            coerced = _coerce_cell(
                inner_map[inner],
                value_mode=value_mode,
                path=f"{prefix}.{outer}.{inner}",
            )
            if coerced is None:
                continue
            valid_values.append(coerced)
            valid_inner.append(inner)

        valid_count += len(valid_values)
        if valid_values:
            arr = np.asarray(valid_values, dtype=np.float64)
            mean_val = float(np.mean(arr))
            stratum_means.append(mean_val)
            strata[outer] = {
                "expected_inner": list(expected_inner),
                "valid_inner": valid_inner,
                "valid_count": len(valid_values),
                "expected_count": len(expected_inner),
                "mean": mean_val,
                "variance": float(np.var(arr, ddof=1))
                if len(valid_values) >= 2
                else None,
                "range": [float(np.min(arr)), float(np.max(arr))],
                "median": float(np.median(arr)),
            }
        else:
            strata[outer] = {
                "expected_inner": list(expected_inner),
                "valid_inner": [],
                "valid_count": 0,
                "expected_count": len(expected_inner),
                "mean": None,
                "variance": None,
                "range": None,
                "median": None,
            }

    expected_outer_count = len(expected_map)
    valid_outer_count = len(stratum_means)
    outer_support_fraction = (
        valid_outer_count / expected_outer_count if expected_outer_count else 0.0
    )
    coordinate_support_fraction = (
        valid_count / expected_count if expected_count else 0.0
    )

    if not stratum_means:
        return {
            "has_valid_data": False,
            "mean": None,
            "outer_support_fraction": outer_support_fraction,
            "coordinate_support_fraction": coordinate_support_fraction,
            "valid_outer_count": 0,
            "expected_outer_count": expected_outer_count,
            "valid_coordinate_count": 0,
            "expected_coordinate_count": expected_count,
            "between_variance": None,
            "between_range": None,
            "stratum_mean_median": None,
            "stratum_mean_iqr": None,
            "strata": strata,
        }

    means_arr = np.asarray(stratum_means, dtype=np.float64)
    q1_val, median_val, q3_val = np.quantile(
        means_arr, [0.25, 0.5, 0.75], method="linear"
    )
    return {
        "has_valid_data": True,
        "mean": float(np.mean(means_arr)),
        "outer_support_fraction": outer_support_fraction,
        "coordinate_support_fraction": coordinate_support_fraction,
        "valid_outer_count": valid_outer_count,
        "expected_outer_count": expected_outer_count,
        "valid_coordinate_count": valid_count,
        "expected_coordinate_count": expected_count,
        "between_variance": (
            float(np.var(means_arr, ddof=1)) if valid_outer_count >= 2 else None
        ),
        "between_range": [float(np.min(means_arr)), float(np.max(means_arr))],
        "stratum_mean_median": float(median_val),
        "stratum_mean_iqr": float(q3_val - q1_val),
        "strata": strata,
    }


def hierarchical_summary(
    expected: Mapping[str, Sequence[str]],
    *,
    values: Mapping[str, Mapping[str, Any]] | None = None,
    series: Mapping[str, Mapping[str, Mapping[str, Any]]] | None = None,
    value_mode: str = "numeric",
) -> HierarchicalSummaryResult:
    """Compute deterministic two-level stratified summaries over an expected (outer, inner) grid."""
    if value_mode not in {"numeric", "boolean_fraction"}:
        raise ValueError("value_mode must be numeric or boolean_fraction")
    if (values is None) == (series is None):
        raise ValueError("exactly one of values or series must be provided")
    expected_map = _validate_expected(expected)
    outer_keys = tuple(expected_map.keys())
    expected_cells = sum(len(inners) for inners in expected_map.values())

    if values is not None:
        if expected_cells > MAX_TOTAL_CELLS:
            raise ValueError(f"expected grid exceeds {MAX_TOTAL_CELLS} total cells")
        summary = _summarize_single_grid(
            values, expected_map, value_mode=value_mode, prefix="values"
        )
        return HierarchicalSummaryResult(
            outer_keys=outer_keys,
            value_mode=value_mode,
            has_valid_data=summary["has_valid_data"],
            mean=summary["mean"],
            outer_support_fraction=summary["outer_support_fraction"],
            coordinate_support_fraction=summary["coordinate_support_fraction"],
            valid_outer_count=summary["valid_outer_count"],
            expected_outer_count=summary["expected_outer_count"],
            valid_coordinate_count=summary["valid_coordinate_count"],
            expected_coordinate_count=summary["expected_coordinate_count"],
            between_variance=summary["between_variance"],
            between_range=summary["between_range"],
            stratum_mean_median=summary["stratum_mean_median"],
            stratum_mean_iqr=summary["stratum_mean_iqr"],
            strata=summary["strata"],
            series_keys=None,
            series_results=None,
        )

    assert series is not None
    if not isinstance(series, Mapping) or len(series) < 1:
        raise ValueError("series must contain at least 1 named grid")
    if len(series) > MAX_SERIES:
        raise ValueError(f"series must contain at most {MAX_SERIES} items")
    if len(series) * expected_cells > MAX_TOTAL_CELLS:
        raise ValueError(f"series total cell count must not exceed {MAX_TOTAL_CELLS}")
    series_keys = tuple(str(key) for key in series.keys())
    series_results = {
        key: _summarize_single_grid(
            series[key], expected_map, value_mode=value_mode, prefix=f"series.{key}"
        )
        for key in series_keys
    }
    return HierarchicalSummaryResult(
        outer_keys=outer_keys,
        value_mode=value_mode,
        has_valid_data=None,
        mean=None,
        outer_support_fraction=None,
        coordinate_support_fraction=None,
        valid_outer_count=None,
        expected_outer_count=len(expected_map),
        valid_coordinate_count=None,
        expected_coordinate_count=expected_cells,
        between_variance=None,
        between_range=None,
        stratum_mean_median=None,
        stratum_mean_iqr=None,
        strata=None,
        series_keys=series_keys,
        series_results=series_results,
    )


__all__ = [
    "HierarchicalSummaryResult",
    "MAX_INNER_COORDINATES",
    "MAX_OUTER_STRATA",
    "MAX_SERIES",
    "MAX_TOTAL_CELLS",
    "hierarchical_summary",
]
