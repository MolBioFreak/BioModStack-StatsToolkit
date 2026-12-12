"""Agent-facing contracts and allowlisted execution for retained statistical tools."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, is_dataclass
import math
from typing import Any, Final

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from bms_stats_toolkit.expanded_contracts import EXPANDED_TOOL_CONTRACTS
from bms_stats_toolkit.tools._validation import columnar_row_limit
from bms_stats_toolkit.scientific_contracts import SCIENTIFIC_TOOL_CONTRACTS
from bms_stats_toolkit.tools.descriptive.hierarchical import hierarchical_summary
from bms_stats_toolkit.tools.descriptive.state_occupancy import state_occupancy
from bms_stats_toolkit.tools.descriptive.summary import descriptive_summary
from bms_stats_toolkit.tools.doe.designs import generate_design
from bms_stats_toolkit.tools.doe.response_surface import fit_quadratic_response_surface
from bms_stats_toolkit.tools.inference.anova import (
    factorial_anova,
    one_way_anova,
    repeated_measures_anova,
)
from bms_stats_toolkit.tools.inference.categorical import (
    binomial_exact,
    hypergeometric_enrichment,
    two_proportion_test,
)
from bms_stats_toolkit.tools.inference.correlation import correlation_matrix
from bms_stats_toolkit.tools.inference.distributions import distribution_comparison
from bms_stats_toolkit.tools.inference.multiplicity import adjust_p_values
from bms_stats_toolkit.tools.inference.nonparametric import (
    kruskal_wallis,
    mann_whitney_u,
    wilcoxon_signed_rank,
)
from bms_stats_toolkit.tools.inference.resampling import (
    bootstrap_interval,
    permutation_test,
)
from bms_stats_toolkit.tools.inference.t_tests import one_sample_t, paired_t, welch_t
from bms_stats_toolkit.tools.models.linear import simple_ols
from bms_stats_toolkit.tools.models.logistic import logistic_regression
from bms_stats_toolkit.tools.models.mixed_linear import linear_mixed_effects
from bms_stats_toolkit.tools.models.multiple_linear import multiple_ols
from bms_stats_toolkit.tools.models.robust_linear import robust_linear
from bms_stats_toolkit.tools.quality.capability import (
    individuals_capability,
    process_capability,
)
from bms_stats_toolkit.tools.multivariate.ordination import distance_clustering, pca
from bms_stats_toolkit.tools.quality.individuals_limits import individuals_limits
from bms_stats_toolkit.tools.ranking.screening import (
    classification_metrics,
    pareto_front,
)
from bms_stats_toolkit.tools.timeseries.convergence import convergence_diagnostics


MAX_VECTOR_ITEMS: Final = 10_000
MAX_DESIGN_ROWS: Final = 5_000
MAX_DESIGN_FACTORS: Final = 8

_NUMBER = {"type": "number"}


def _number_array(
    *, minimum: int = 2, maximum: int = MAX_VECTOR_ITEMS
) -> dict[str, Any]:
    return {
        "type": "array",
        "items": _NUMBER,
        "minItems": minimum,
        "maxItems": maximum,
    }


def _object_schema(
    properties: Mapping[str, Mapping[str, Any]], required: tuple[str, ...]
) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": dict(properties),
        "required": list(required),
    }


TOOL_HANDLERS: Final[Mapping[str, Callable[..., Any]]] = {
    "descriptive.hierarchical_summary": hierarchical_summary,
    "descriptive.state_occupancy": state_occupancy,
    "descriptive.summary": descriptive_summary,
    "doe.fit_quadratic_response_surface": fit_quadratic_response_surface,
    "doe.generate_design": generate_design,
    "inference.adjust_p_values": adjust_p_values,
    "inference.binomial_exact": binomial_exact,
    "inference.bootstrap_interval": bootstrap_interval,
    "inference.correlation_matrix": correlation_matrix,
    "inference.distribution_comparison": distribution_comparison,
    "inference.factorial_anova": factorial_anova,
    "inference.hypergeometric_enrichment": hypergeometric_enrichment,
    "inference.kruskal_wallis": kruskal_wallis,
    "inference.mann_whitney_u": mann_whitney_u,
    "inference.one_sample_t": one_sample_t,
    "inference.one_way_anova": one_way_anova,
    "inference.paired_t": paired_t,
    "inference.permutation_test": permutation_test,
    "inference.repeated_measures_anova": repeated_measures_anova,
    "inference.two_proportion_test": two_proportion_test,
    "inference.welch_t": welch_t,
    "inference.wilcoxon_signed_rank": wilcoxon_signed_rank,
    "models.linear_mixed_effects": linear_mixed_effects,
    "models.logistic_regression": logistic_regression,
    "models.multiple_ols": multiple_ols,
    "models.robust_linear": robust_linear,
    "models.simple_ols": simple_ols,
    "multivariate.distance_clustering": distance_clustering,
    "multivariate.pca": pca,
    "quality.individuals_capability": individuals_capability,
    "quality.individuals_limits": individuals_limits,
    "quality.process_capability": process_capability,
    "ranking.classification_metrics": classification_metrics,
    "ranking.pareto_front": pareto_front,
    "timeseries.convergence_diagnostics": convergence_diagnostics,
}

TOOL_CONTRACTS: Final[Mapping[str, Mapping[str, Any]]] = {
    "doe.fit_quadratic_response_surface": {
        "request_schema": _object_schema(
            {
                "design_rows": {
                    "type": "array",
                    "minItems": 2,
                    "maxItems": MAX_DESIGN_ROWS,
                    "items": {
                        "type": "object",
                        "minProperties": 1,
                        "maxProperties": MAX_DESIGN_FACTORS,
                        "additionalProperties": _NUMBER,
                    },
                },
                "response": _number_array(maximum=MAX_DESIGN_ROWS),
            },
            ("design_rows", "response"),
        ),
        "example_request": {
            "design_rows": [
                {"A": -1, "B": -1},
                {"A": -1, "B": 1},
                {"A": 1, "B": -1},
                {"A": 1, "B": 1},
                {"A": 0, "B": 0},
                {"A": 1, "B": 0},
                {"A": 0, "B": 1},
            ],
            "response": [3.5, 0.0, 5.5, 5.5, 3.0, 5.5, 2.25],
        },
    },
    "doe.generate_design": {
        "request_schema": _object_schema(
            {
                "design_type": {
                    "type": "string",
                    "enum": [
                        "full_factorial",
                        "fractional_factorial",
                        "central_composite",
                        "box_behnken",
                        "plackett_burman",
                    ],
                },
                "n_factors": {"type": "integer", "minimum": 1, "maximum": 8},
                "center_points": {"type": "integer", "minimum": 0, "maximum": 100},
            },
            ("design_type", "n_factors"),
        ),
        "example_request": {
            "design_type": "full_factorial",
            "n_factors": 2,
            "center_points": 1,
        },
    },
    "inference.one_sample_t": {
        "request_schema": _object_schema(
            {
                "values": _number_array(),
                "population_mean": _NUMBER,
                "alpha": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "exclusiveMaximum": 1,
                },
            },
            ("values", "population_mean"),
        ),
        "example_request": {
            "values": [9, 10, 11, 12],
            "population_mean": 10,
            "alpha": 0.05,
        },
    },
    "inference.paired_t": {
        "request_schema": _object_schema(
            {
                "before_label": {"type": "string", "minLength": 1, "maxLength": 255},
                "after_label": {"type": "string", "minLength": 1, "maxLength": 255},
                "before": _number_array(),
                "after": _number_array(),
                "alpha": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "exclusiveMaximum": 1,
                },
            },
            ("before", "after"),
        ),
        "example_request": {
            "before": [10, 12, 14, 16],
            "after": [9, 11, 13, 14],
            "alpha": 0.05,
        },
    },
    "inference.welch_t": {
        "request_schema": _object_schema(
            {
                "group1": _number_array(),
                "group2": _number_array(),
                "alpha": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "exclusiveMaximum": 1,
                },
            },
            ("group1", "group2"),
        ),
        "example_request": {
            "group1": [1, 2, 3, 4],
            "group2": [4, 6, 8, 10],
            "alpha": 0.05,
        },
    },
    "models.simple_ols": {
        "request_schema": _object_schema(
            {
                "x_values": _number_array(minimum=3),
                "y_values": _number_array(minimum=3),
            },
            ("x_values", "y_values"),
        ),
        "example_request": {
            "x_values": [1, 2, 3, 4],
            "y_values": [3, 5, 7, 9.2],
        },
    },
    "quality.individuals_capability": {
        "request_schema": _object_schema(
            {
                "values": _number_array(),
                "lower_specification": _NUMBER,
                "upper_specification": _NUMBER,
                "target": _NUMBER,
            },
            ("values", "lower_specification", "upper_specification"),
        ),
        "example_request": {
            "values": [9.8, 10.1, 10.0, 10.2, 9.9],
            "lower_specification": 9.0,
            "upper_specification": 11.0,
            "target": 10.0,
        },
    },
    "quality.individuals_limits": {
        "request_schema": _object_schema(
            {"values": _number_array()},
            ("values",),
        ),
        "example_request": {"values": [10, 11, 9, 10.5, 10.2, 14]},
    },
    "quality.process_capability": {
        "request_schema": _object_schema(
            {
                "values": _number_array(),
                "lower_specification": _NUMBER,
                "upper_specification": _NUMBER,
                "target": _NUMBER,
                "subgroup_size": {"type": "integer", "minimum": 1},
            },
            ("values", "lower_specification", "upper_specification"),
        ),
        "example_request": {
            "values": [9.8, 10.1, 10.0, 10.2, 9.9, 10.1],
            "lower_specification": 9.0,
            "upper_specification": 11.0,
            "target": 10.0,
            "subgroup_size": 2,
        },
    },
    **EXPANDED_TOOL_CONTRACTS,
    **SCIENTIFIC_TOOL_CONTRACTS,
}


def tool_contract(tool_id: str) -> Mapping[str, Any] | None:
    return TOOL_CONTRACTS.get(tool_id)


_FIXED_QUADRATIC_CAP_TOOLS: Final[frozenset[str]] = frozenset(
    {"multivariate.distance_clustering"}
)
_COLUMNAR_ROW_DATA_PATHS: Final[frozenset[str]] = frozenset(
    {
        "input.values",
        "input.before",
        "input.after",
        "input.group1",
        "input.group2",
        "input.x_values",
        "input.y_values",
        "input.response",
        "input.groups",
        "input.subject_ids",
        "input.within_levels",
        "input.factor_a",
        "input.factor_b",
        "input.p_values",
        "input.labels",
        "input.scores",
        "input.sample1",
        "input.sample2",
        "input.group_ids",
        "input.sample_a",
        "input.sample_b",
        "input.counts_a",
        "input.counts_b",
        "input.y",
        "input.times",
        "input.matrix",
        "input.x",
        "input.rows",
        "input.numeric_predictors",
        "input.categorical_predictors",
        "input.random_slope_predictors",
        "input.design_rows",
        "input.sample_labels",
        "input.group_labels",
        "input.pair_labels",
        "input.states",
        "input.observation_ids",
        "input.unit_ids",
        "input.pair_ids",
        "input.replica_ids",
        "input.segment_ids",
        "input.durations",
        "input.interval_starts",
        "input.interval_ends",
        "input.weights",
        "input.exclusion_reasons",
        "input.additional_flags",
    }
)
_MAX_PARETO_HIGHDIM_ROWS: Final = 10_000


def _should_lift_max_items(
    path: str, *, is_columnar: bool, preserve_max_items: bool
) -> bool:
    if not is_columnar or preserve_max_items:
        return False
    if path in _COLUMNAR_ROW_DATA_PATHS:
        return True
    if path.startswith("input.columns.") and path.count(".") == 2:
        return True
    if path.startswith("input.comparison_series.") and path.count(".") == 2:
        return True
    if path.startswith("input.event_indicators.") and path.count(".") == 2:
        return True
    return False


def _effective_max_items(
    maximum: Any,
    *,
    path: str,
    is_columnar: bool,
    max_columnar_rows: int,
    preserve_max_items: bool,
    max_inline_items: int | None = None,
) -> int | None:
    if maximum is None:
        return None
    schema_max = int(maximum)
    if _should_lift_max_items(
        path, is_columnar=is_columnar, preserve_max_items=preserve_max_items
    ):
        return int(max_columnar_rows)
    if (
        not is_columnar
        and max_inline_items is not None
        and _should_lift_max_items(
            path, is_columnar=True, preserve_max_items=preserve_max_items
        )
    ):
        return min(schema_max, int(max_inline_items))
    return schema_max


def _check_numeric_bounds_vectorized(
    schema: Mapping[str, Any], min_val: float, max_val: float, *, path: str
) -> None:
    minimum = schema.get("minimum")
    maximum = schema.get("maximum")
    exclusive_minimum = schema.get("exclusiveMinimum")
    exclusive_maximum = schema.get("exclusiveMaximum")
    if minimum is not None and min_val < minimum:
        raise ValueError(f"{path} must be at least {minimum}")
    if maximum is not None and max_val > maximum:
        raise ValueError(f"{path} must be at most {maximum}")
    if exclusive_minimum is not None and min_val <= exclusive_minimum:
        raise ValueError(f"{path} must be greater than {exclusive_minimum}")
    if exclusive_maximum is not None and max_val >= exclusive_maximum:
        raise ValueError(f"{path} must be less than {exclusive_maximum}")


def _validate_item_ndarray(
    item_schema: Mapping[str, Any],
    arr: np.ndarray,
    *,
    path: str,
) -> None:
    expected = item_schema.get("type")
    allowed_types = expected if isinstance(expected, list) else [expected]
    allows_null = "null" in allowed_types
    non_null = [t for t in allowed_types if t != "null"]
    if "number" in non_null:
        if arr.dtype == np.bool_ or np.issubdtype(arr.dtype, np.bool_):
            raise ValueError(f"{path} must be a number")
        if not np.issubdtype(arr.dtype, np.number):
            raise ValueError(f"{path} must be a number")
        if arr.size == 0:
            return
        if np.issubdtype(arr.dtype, np.floating):
            if allows_null:
                if bool(np.any(np.isinf(arr))):
                    raise ValueError(
                        f"{path} must be within the supported finite float range"
                    )
                finite_mask = np.isfinite(arr)
                if bool(np.any(finite_mask)):
                    _check_numeric_bounds_vectorized(
                        item_schema,
                        float(np.min(arr[finite_mask])),
                        float(np.max(arr[finite_mask])),
                        path=path,
                    )
            else:
                if not bool(np.all(np.isfinite(arr))):
                    raise ValueError(
                        f"{path} must be within the supported finite float range"
                    )
                _check_numeric_bounds_vectorized(
                    item_schema, float(np.min(arr)), float(np.max(arr)), path=path
                )
        else:
            _check_numeric_bounds_vectorized(
                item_schema, float(np.min(arr)), float(np.max(arr)), path=path
            )
        return
    if "integer" in non_null:
        if arr.dtype == np.bool_ or np.issubdtype(arr.dtype, np.bool_):
            raise ValueError(f"{path} must be an integer")
        if not np.issubdtype(arr.dtype, np.integer):
            raise ValueError(f"{path} must be an integer")
        if arr.size > 0:
            _check_numeric_bounds_vectorized(
                item_schema, float(np.min(arr)), float(np.max(arr)), path=path
            )
        return
    if "string" in non_null:
        if arr.dtype.kind not in ("U", "S"):
            raise ValueError(f"{path} must be a string")
        min_len = item_schema.get("minLength")
        max_len = item_schema.get("maxLength")
        if arr.size > 0 and (min_len is not None or max_len is not None):
            lengths = np.char.str_len(arr)
            if min_len is not None and int(np.min(lengths)) < min_len:
                raise ValueError(f"{path} is too short")
            if max_len is not None and int(np.max(lengths)) > max_len:
                raise ValueError(f"{path} is too long")
        return
    raise ValueError(f"{path} has unsupported array item type")


def _validate_arrow_array(
    schema: Mapping[str, Any],
    value: pa.Array | pa.ChunkedArray,
    *,
    path: str,
    is_columnar: bool,
    max_columnar_rows: int,
    preserve_max_items: bool,
    max_inline_items: int | None = None,
) -> None:
    n = len(value)
    minimum = schema.get("minItems")
    maximum = schema.get("maxItems")
    if minimum is not None and n < minimum:
        raise ValueError(f"{path} must contain at least {minimum} items")
    effective_max = _effective_max_items(
        maximum,
        path=path,
        is_columnar=is_columnar,
        max_columnar_rows=max_columnar_rows,
        preserve_max_items=preserve_max_items,
        max_inline_items=max_inline_items,
    )
    if effective_max is not None and n > effective_max:
        raise ValueError(f"{path} must contain at most {effective_max} items")
    item_schema = schema.get("items")
    if not isinstance(item_schema, Mapping):
        return
    expected = item_schema.get("type")
    allowed_types = expected if isinstance(expected, list) else [expected]
    allows_null = "null" in allowed_types
    non_null = [t for t in allowed_types if t != "null"]
    if not allows_null and value.null_count > 0:
        raise ValueError(f"{path} must not contain null values")
    if pa.types.is_null(value.type):
        if allows_null or n == 0:
            return
        raise ValueError(f"{path} must not contain null values")
    if "number" in non_null:
        if pa.types.is_boolean(value.type) or not (
            pa.types.is_integer(value.type)
            or pa.types.is_floating(value.type)
            or pa.types.is_decimal(value.type)
        ):
            raise ValueError(f"{path} must be a number")
        non_null_arr = pc.drop_null(value)
        if len(non_null_arr) > 0:
            if pa.types.is_floating(non_null_arr.type):
                if not allows_null and not bool(
                    pc.all(pc.is_finite(non_null_arr)).as_py()
                ):
                    raise ValueError(
                        f"{path} must be within the supported finite float range"
                    )
                if allows_null and bool(pc.any(pc.is_inf(non_null_arr)).as_py()):
                    raise ValueError(
                        f"{path} must be within the supported finite float range"
                    )
            mm = pc.min_max(non_null_arr).as_py()
            if (
                mm is not None
                and mm.get("min") is not None
                and mm.get("max") is not None
            ):
                _check_numeric_bounds_vectorized(
                    item_schema, float(mm["min"]), float(mm["max"]), path=path
                )
        return
    if "integer" in non_null:
        if pa.types.is_boolean(value.type) or not pa.types.is_integer(value.type):
            raise ValueError(f"{path} must be an integer")
        non_null_arr = pc.drop_null(value)
        if len(non_null_arr) > 0:
            mm = pc.min_max(non_null_arr).as_py()
            if (
                mm is not None
                and mm.get("min") is not None
                and mm.get("max") is not None
            ):
                _check_numeric_bounds_vectorized(
                    item_schema, float(mm["min"]), float(mm["max"]), path=path
                )
        return
    if "string" in non_null:
        str_value = value
        if pa.types.is_dictionary(str_value.type) and (
            pa.types.is_string(str_value.type.value_type)
            or pa.types.is_large_string(str_value.type.value_type)
        ):
            str_value = pc.cast(str_value, pa.string())
        if not (
            pa.types.is_string(str_value.type)
            or pa.types.is_large_string(str_value.type)
        ):
            raise ValueError(f"{path} must be a string")
        min_len = item_schema.get("minLength")
        max_len = item_schema.get("maxLength")
        if n > 0 and (min_len is not None or max_len is not None):
            non_null_arr = pc.drop_null(str_value)
            if len(non_null_arr) > 0:
                lengths = pc.utf8_length(non_null_arr)
                mm = pc.min_max(lengths).as_py()
                if mm is not None and mm.get("min") is not None:
                    if min_len is not None and int(mm["min"]) < min_len:
                        raise ValueError(f"{path} is too short")
                    if max_len is not None and int(mm["max"]) > max_len:
                        raise ValueError(f"{path} is too long")
        return
    if "array" in non_null:
        if not (pa.types.is_list(value.type) or pa.types.is_large_list(value.type)):
            raise ValueError(f"{path} must be an array")
        non_null_lists = pc.drop_null(value)
        inner_min = item_schema.get("minItems")
        inner_max = item_schema.get("maxItems")
        if len(non_null_lists) > 0 and (inner_min is not None or inner_max is not None):
            list_lengths = pc.list_value_length(non_null_lists)
            mm = pc.min_max(list_lengths).as_py()
            if mm is not None and mm.get("min") is not None:
                if inner_min is not None and int(mm["min"]) < inner_min:
                    raise ValueError(f"{path} must contain at least {inner_min} items")
                if inner_max is not None and int(mm["max"]) > inner_max:
                    raise ValueError(f"{path} must contain at most {inner_max} items")
        leaf_schema = item_schema.get("items")
        if isinstance(leaf_schema, Mapping) and len(non_null_lists) > 0:
            flattened = pc.list_flatten(non_null_lists)
            _validate_arrow_array(
                {"type": "array", "items": leaf_schema},
                flattened,
                path=f"{path}[]",
                is_columnar=False,
                max_columnar_rows=max_columnar_rows,
                preserve_max_items=True,
            )
        return
    raise ValueError(f"{path} has unsupported array item type")


def _validate_ndarray(
    schema: Mapping[str, Any],
    value: np.ndarray,
    *,
    path: str,
    is_columnar: bool,
    max_columnar_rows: int,
    preserve_max_items: bool,
    max_inline_items: int | None = None,
) -> None:
    if value.ndim not in (1, 2):
        raise ValueError(f"{path} must be a 1D or 2D array")
    n_rows = int(value.shape[0])
    minimum = schema.get("minItems")
    maximum = schema.get("maxItems")
    if minimum is not None and n_rows < minimum:
        raise ValueError(f"{path} must contain at least {minimum} items")
    effective_max = _effective_max_items(
        maximum,
        path=path,
        is_columnar=is_columnar,
        max_columnar_rows=max_columnar_rows,
        preserve_max_items=preserve_max_items,
        max_inline_items=max_inline_items,
    )
    if effective_max is not None and n_rows > effective_max:
        raise ValueError(f"{path} must contain at most {effective_max} items")
    item_schema = schema.get("items")
    if not isinstance(item_schema, Mapping):
        return
    if value.ndim == 1:
        _validate_item_ndarray(item_schema, value, path=path)
        return
    # 2D ndarray
    n_cols = int(value.shape[1])
    item_type = item_schema.get("type")
    if item_type == "array":
        inner_min = item_schema.get("minItems")
        inner_max = item_schema.get("maxItems")
        if inner_min is not None and n_cols < inner_min:
            raise ValueError(f"{path} must contain at least {inner_min} columns")
        if inner_max is not None and n_cols > inner_max:
            raise ValueError(f"{path} must contain at most {inner_max} columns")
        leaf_schema = item_schema.get("items")
        if isinstance(leaf_schema, Mapping):
            _validate_item_ndarray(leaf_schema, value, path=path)
        return
    if is_columnar and item_type == "object":
        min_props = item_schema.get("minProperties")
        max_props = item_schema.get("maxProperties")
        if min_props is not None and n_cols < min_props:
            raise ValueError(f"{path} must contain at least {min_props} fields")
        if max_props is not None and n_cols > max_props:
            label = "factors" if path == "input.design_rows" else "fields"
            raise ValueError(f"{path} must contain at most {max_props} {label}")
        leaf_schema = item_schema.get("additionalProperties")
        if isinstance(leaf_schema, Mapping):
            _validate_item_ndarray(leaf_schema, value, path=path)
        return
    raise ValueError(f"{path} must be a 1D array")


def _validate_json_value(
    schema: Mapping[str, Any],
    value: Any,
    *,
    path: str,
    is_columnar: bool = False,
    max_columnar_rows: int = 5_000_000,
    preserve_max_items: bool = False,
    max_inline_items: int | None = None,
) -> None:
    expected_type = schema.get("type")
    if isinstance(expected_type, list):
        if value is None and "null" in expected_type:
            return
        non_null_types = [t for t in expected_type if t != "null"]
        last_error: ValueError | None = None
        for candidate_type in non_null_types:
            candidate_schema = {**schema, "type": candidate_type}
            try:
                _validate_json_value(
                    candidate_schema,
                    value,
                    path=path,
                    is_columnar=is_columnar,
                    max_columnar_rows=max_columnar_rows,
                    preserve_max_items=preserve_max_items,
                    max_inline_items=max_inline_items,
                )
                return
            except ValueError as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise ValueError(f"{path} has unsupported type")
    if expected_type == "object":
        if not isinstance(value, dict):
            raise ValueError(f"{path} must be an object")
        required = set(schema.get("required", ()))
        missing = sorted(required.difference(value))
        if missing:
            raise ValueError(f"{path} is missing required fields: {', '.join(missing)}")
        properties = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        unexpected = sorted(set(value).difference(properties))
        if additional is False and unexpected:
            raise ValueError(f"{path} has unexpected fields: {', '.join(unexpected)}")
        minimum = schema.get("minProperties")
        maximum = schema.get("maxProperties")
        if minimum is not None and len(value) < minimum:
            raise ValueError(f"{path} must contain at least {minimum} fields")
        if maximum is not None and len(value) > maximum:
            label = "factors" if path.startswith("input.design_rows[") else "fields"
            raise ValueError(f"{path} must contain at most {maximum} {label}")
        for key, item in value.items():
            child_schema = properties.get(key, additional)
            if isinstance(child_schema, Mapping):
                _validate_json_value(
                    child_schema,
                    item,
                    path=f"{path}.{key}",
                    is_columnar=is_columnar,
                    max_columnar_rows=max_columnar_rows,
                    preserve_max_items=preserve_max_items,
                    max_inline_items=max_inline_items,
                )
        return
    if expected_type == "array":
        if isinstance(value, (pa.Array, pa.ChunkedArray)):
            _validate_arrow_array(
                schema,
                value,
                path=path,
                is_columnar=is_columnar,
                max_columnar_rows=max_columnar_rows,
                preserve_max_items=preserve_max_items,
                max_inline_items=max_inline_items,
            )
            return
        if isinstance(value, np.ndarray):
            _validate_ndarray(
                schema,
                value,
                path=path,
                is_columnar=is_columnar,
                max_columnar_rows=max_columnar_rows,
                preserve_max_items=preserve_max_items,
                max_inline_items=max_inline_items,
            )
            return
        item_schema = schema.get("items")
        if (
            is_columnar
            and isinstance(value, Mapping)
            and isinstance(item_schema, Mapping)
            and item_schema.get("type") == "object"
        ):
            min_props = item_schema.get("minProperties")
            max_props = item_schema.get("maxProperties")
            if min_props is not None and len(value) < min_props:
                raise ValueError(f"{path} must contain at least {min_props} fields")
            if max_props is not None and len(value) > max_props:
                raise ValueError(f"{path} must contain at most {max_props} fields")
            leaf_schema = item_schema.get("additionalProperties")
            minimum = schema.get("minItems")
            maximum = schema.get("maxItems")
            effective_max = _effective_max_items(
                maximum,
                path=path,
                is_columnar=is_columnar,
                max_columnar_rows=max_columnar_rows,
                preserve_max_items=preserve_max_items,
                max_inline_items=max_inline_items,
            )
            col_len: int | None = None
            for col_key, col_val in value.items():
                if not isinstance(col_key, str) or not col_key:
                    raise ValueError(f"{path} column keys must be non-empty strings")
                cur_len = len(col_val) if hasattr(col_val, "__len__") else -1
                if cur_len < 0:
                    raise ValueError(f"{path}.{col_key} must be an array")
                if col_len is None:
                    col_len = cur_len
                elif cur_len != col_len:
                    raise ValueError(f"{path} columns must have equal length")
                if minimum is not None and cur_len < minimum:
                    raise ValueError(f"{path} must contain at least {minimum} items")
                if effective_max is not None and cur_len > effective_max:
                    raise ValueError(
                        f"{path} must contain at most {effective_max} items"
                    )
                if isinstance(leaf_schema, Mapping):
                    col_schema = {
                        "type": "array",
                        "items": leaf_schema,
                        "minItems": minimum if minimum is not None else 0,
                        "maxItems": effective_max,
                    }
                    _validate_json_value(
                        col_schema,
                        col_val,
                        path=f"{path}.{col_key}",
                        is_columnar=is_columnar,
                        max_columnar_rows=max_columnar_rows,
                        preserve_max_items=preserve_max_items,
                        max_inline_items=max_inline_items,
                    )
            return
        if not isinstance(value, list):
            raise ValueError(f"{path} must be an array")
        minimum = schema.get("minItems")
        maximum = schema.get("maxItems")
        effective_max = _effective_max_items(
            maximum,
            path=path,
            is_columnar=is_columnar,
            max_columnar_rows=max_columnar_rows,
            preserve_max_items=preserve_max_items,
            max_inline_items=max_inline_items,
        )
        if minimum is not None and len(value) < minimum:
            raise ValueError(f"{path} must contain at least {minimum} items")
        if effective_max is not None and len(value) > effective_max:
            raise ValueError(f"{path} must contain at most {effective_max} items")
        if isinstance(item_schema, Mapping):
            if (
                item_schema.get("type") == "string"
                and "enum" not in item_schema
                and len(value) > 1000
            ):
                min_len = item_schema.get("minLength")
                max_len = item_schema.get("maxLength")
                for index, item in enumerate(value):
                    if not isinstance(item, str):
                        raise ValueError(f"{path}[{index}] must be a string")
                    if min_len is not None and len(item) < min_len:
                        raise ValueError(f"{path}[{index}] is too short")
                    if max_len is not None and len(item) > max_len:
                        raise ValueError(f"{path}[{index}] is too long")
                return
            for index, item in enumerate(value):
                _validate_json_value(
                    item_schema,
                    item,
                    path=f"{path}[{index}]",
                    is_columnar=is_columnar,
                    max_columnar_rows=max_columnar_rows,
                    preserve_max_items=preserve_max_items,
                    max_inline_items=max_inline_items,
                )
        return
    if expected_type == "number":
        if isinstance(value, (bool, np.bool_)) or not isinstance(
            value, (int, float, np.integer, np.floating)
        ):
            raise ValueError(f"{path} must be a number")
        try:
            finite = math.isfinite(float(value))
        except (OverflowError, TypeError, ValueError) as exc:
            raise ValueError(
                f"{path} must be within the supported finite float range"
            ) from exc
        if not finite:
            raise ValueError(f"{path} must be within the supported finite float range")
    elif expected_type == "integer":
        if isinstance(value, (bool, np.bool_)) or not isinstance(
            value, (int, np.integer)
        ):
            raise ValueError(f"{path} must be an integer")
    elif expected_type == "string":
        if not isinstance(value, str):
            raise ValueError(f"{path} must be a string")
        minimum_length = schema.get("minLength")
        maximum_length = schema.get("maxLength")
        if minimum_length is not None and len(value) < minimum_length:
            raise ValueError(f"{path} is too short")
        if maximum_length is not None and len(value) > maximum_length:
            raise ValueError(f"{path} is too long")
    elif expected_type == "boolean" and not isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{path} must be a boolean")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path} must be one of {schema['enum']}")
    minimum = schema.get("minimum")
    maximum = schema.get("maximum")
    exclusive_minimum = schema.get("exclusiveMinimum")
    exclusive_maximum = schema.get("exclusiveMaximum")
    if minimum is not None and value < minimum:
        raise ValueError(f"{path} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{path} must be at most {maximum}")
    if exclusive_minimum is not None and value <= exclusive_minimum:
        raise ValueError(f"{path} must be greater than {exclusive_minimum}")
    if exclusive_maximum is not None and value >= exclusive_maximum:
        raise ValueError(f"{path} must be less than {exclusive_maximum}")


def _validate_finite_output(value: Any, *, path: str) -> None:
    if isinstance(value, (float, np.floating)) and not math.isfinite(float(value)):
        raise ValueError(
            f"tool produced non-finite scientific output at {path}; input scale or variation is unsupported"
        )
    if isinstance(value, Mapping):
        for key, item in value.items():
            _validate_finite_output(item, path=f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _validate_finite_output(item, path=f"{path}[{index}]")


def validate_tool_request(
    tool_id: str,
    inputs: Mapping[str, Any],
    *,
    is_columnar: bool = False,
    max_columnar_rows: int = 5_000_000,
    max_inline_items: int | None = None,
) -> None:
    """Validate one allowlisted request without executing its numerical kernel."""
    contract = TOOL_CONTRACTS[tool_id]
    preserve_max = tool_id in _FIXED_QUADRATIC_CAP_TOOLS
    _validate_json_value(
        contract["request_schema"],
        inputs,
        path="input",
        is_columnar=is_columnar,
        max_columnar_rows=max_columnar_rows,
        preserve_max_items=preserve_max,
        max_inline_items=max_inline_items,
    )
    if tool_id == "ranking.pareto_front":
        objectives = inputs.get("objectives")
        rows = inputs.get("rows")
        n_obj = len(objectives) if isinstance(objectives, (list, tuple)) else 0
        if isinstance(rows, Mapping) and rows:
            n_rows = len(next(iter(rows.values())))
        elif isinstance(rows, (list, tuple)):
            n_rows = len(rows)
        else:
            n_rows = 0
        if n_obj > 2 and n_rows > _MAX_PARETO_HIGHDIM_ROWS:
            raise ValueError(
                f"input.rows must contain at most {_MAX_PARETO_HIGHDIM_ROWS} items when more than 2 objectives are specified"
            )


def execute_tool(
    tool_id: str,
    inputs: Mapping[str, Any],
    *,
    is_columnar: bool = False,
    max_columnar_rows: int = 5_000_000,
    max_inline_items: int | None = None,
) -> dict[str, Any]:
    validate_tool_request(
        tool_id,
        inputs,
        is_columnar=is_columnar,
        max_columnar_rows=max_columnar_rows,
        max_inline_items=max_inline_items,
    )
    handler = TOOL_HANDLERS[tool_id]
    with columnar_row_limit(max_columnar_rows if is_columnar else None):
        numerical_inputs = dict(inputs)
        if tool_id in {"inference.paired_t", "inference.wilcoxon_signed_rank"}:
            # Retain display metadata with the request, never in the numerical kernel.
            numerical_inputs.pop("before_label", None)
            numerical_inputs.pop("after_label", None)
        result = handler(**numerical_inputs)
    if not is_dataclass(result) or isinstance(result, type):
        raise RuntimeError(f"registered tool {tool_id} returned an unsupported result")
    serialized = asdict(result)
    _validate_finite_output(serialized, path="result")
    return serialized
