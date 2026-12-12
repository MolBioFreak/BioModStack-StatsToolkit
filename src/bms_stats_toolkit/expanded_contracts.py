"""Strict request schemas and executable examples for expanded statistical methods."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any, Final

MAX_VECTOR_ITEMS: Final = 10_000
MAX_DESIGN_COLUMNS: Final = 64
MAX_RESAMPLES: Final = 50_000
MAX_GROUP_LEVELS: Final = 100

_NUMBER = {"type": "number"}
_ALPHA = {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 1}
_SHORT_STRING = {"type": "string", "minLength": 1, "maxLength": 200}


def _object(
    properties: Mapping[str, Mapping[str, Any]], required: tuple[str, ...]
) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": deepcopy(dict(properties)),
        "required": list(required),
    }


def _numbers(minimum: int = 2) -> dict[str, Any]:
    return {
        "type": "array",
        "items": deepcopy(_NUMBER),
        "minItems": minimum,
        "maxItems": MAX_VECTOR_ITEMS,
    }


def _strings(minimum: int = 2) -> dict[str, Any]:
    return {
        "type": "array",
        "items": deepcopy(_SHORT_STRING),
        "minItems": minimum,
        "maxItems": MAX_VECTOR_ITEMS,
    }


def _string_list(
    *, minimum: int = 1, maximum: int = MAX_GROUP_LEVELS
) -> dict[str, Any]:
    return {
        "type": "array",
        "items": deepcopy(_SHORT_STRING),
        "minItems": minimum,
        "maxItems": maximum,
    }


def _record_rows(
    value_schema: Mapping[str, Any], *, maximum_fields: int
) -> dict[str, Any]:
    return {
        "type": "array",
        "minItems": 2,
        "maxItems": MAX_VECTOR_ITEMS,
        "items": {
            "type": "object",
            "minProperties": 1,
            "maxProperties": maximum_fields,
            "additionalProperties": deepcopy(dict(value_schema)),
        },
    }


def _interactions() -> dict[str, Any]:
    return {
        "type": "array",
        "minItems": 0,
        "maxItems": 31,
        "items": {
            "type": "array",
            "items": deepcopy(_SHORT_STRING),
            "minItems": 2,
            "maxItems": 2,
        },
    }


def _level_orders() -> dict[str, Any]:
    return {
        "type": "object",
        "maxProperties": 8,
        "additionalProperties": _string_list(minimum=2),
    }


def _reference_levels() -> dict[str, Any]:
    return {
        "type": "object",
        "maxProperties": 8,
        "additionalProperties": deepcopy(_SHORT_STRING),
    }


_model_properties: dict[str, Mapping[str, Any]] = {
    "response": _numbers(minimum=3),
    "numeric_predictors": _record_rows(_NUMBER, maximum_fields=31),
    "categorical_predictors": _record_rows(_SHORT_STRING, maximum_fields=8),
    "interactions": _interactions(),
    "include_intercept": {"type": "boolean"},
    "alpha": deepcopy(_ALPHA),
    "level_orders": _level_orders(),
    "reference_levels": _reference_levels(),
}
_mixed_model_properties = {
    key: value for key, value in _model_properties.items() if key != "include_intercept"
}
_robust_model_properties = {
    key: value for key, value in _model_properties.items() if key != "level_orders"
}
_robust_model_properties["categorical_level_order"] = _level_orders()

EXPANDED_TOOL_CONTRACTS: Final[Mapping[str, Mapping[str, Any]]] = {
    "inference.one_way_anova": {
        "request_schema": _object(
            {
                "values": _numbers(minimum=4),
                "groups": _strings(minimum=4),
                "variance_model": {"type": "string", "enum": ["equal", "welch"]},
                "post_hoc": {
                    "type": "string",
                    "enum": ["none", "auto", "tukey_hsd", "games_howell"],
                },
                "alpha": deepcopy(_ALPHA),
                "level_order": _string_list(minimum=2),
            },
            ("values", "groups"),
        ),
        "example_request": {
            "values": [4.2, 5.1, 4.8, 5.0, 6.3, 6.8, 7.1, 6.6, 8.0, 7.7, 8.4, 8.2],
            "groups": ["control"] * 4 + ["low"] * 4 + ["high"] * 4,
            "variance_model": "equal",
            "post_hoc": "tukey_hsd",
            "alpha": 0.05,
        },
    },
    "inference.factorial_anova": {
        "request_schema": _object(
            {
                "values": _numbers(minimum=8),
                "factor_a": _strings(minimum=8),
                "factor_b": _strings(minimum=8),
                "include_interaction": {"type": "boolean"},
                "sum_of_squares": {"type": "string", "enum": ["type_2", "type_3"]},
                "alpha": deepcopy(_ALPHA),
                "factor_a_level_order": _string_list(minimum=2, maximum=20),
                "factor_b_level_order": _string_list(minimum=2, maximum=20),
                "factor_a_reference": deepcopy(_SHORT_STRING),
                "factor_b_reference": deepcopy(_SHORT_STRING),
            },
            ("values", "factor_a", "factor_b"),
        ),
        "example_request": {
            "values": [8, 9, 10, 12, 13, 10, 11, 12, 18, 19, 17, 20],
            "factor_a": ["A0"] * 6 + ["A1"] * 6,
            "factor_b": ["B0"] * 3 + ["B1"] * 3 + ["B0"] * 3 + ["B1"] * 3,
            "include_interaction": True,
            "sum_of_squares": "type_2",
            "alpha": 0.05,
        },
    },
    "inference.repeated_measures_anova": {
        "request_schema": _object(
            {
                "values": _numbers(minimum=6),
                "subject_ids": _strings(minimum=6),
                "within_levels": _strings(minimum=6),
                "alpha": deepcopy(_ALPHA),
                "level_order": _string_list(minimum=2, maximum=20),
                "sphericity_correction": {
                    "type": "string",
                    "enum": ["auto", "none", "greenhouse_geisser"],
                },
            },
            ("values", "subject_ids", "within_levels"),
        ),
        "example_request": {
            "values": [10, 12, 15, 9, 12, 14, 11, 13, 17, 8, 11, 13],
            "subject_ids": ["s1"] * 3 + ["s2"] * 3 + ["s3"] * 3 + ["s4"] * 3,
            "within_levels": ["before", "middle", "after"] * 4,
            "alpha": 0.05,
            "sphericity_correction": "auto",
        },
    },
    "inference.adjust_p_values": {
        "request_schema": _object(
            {
                "p_values": {
                    "type": "array",
                    "items": {"type": "number", "minimum": 0, "maximum": 1},
                    "minItems": 2,
                    "maxItems": MAX_VECTOR_ITEMS,
                },
                "method": {
                    "type": "string",
                    "enum": ["holm", "benjamini_hochberg", "bonferroni"],
                },
                "alpha": deepcopy(_ALPHA),
                "labels": _string_list(minimum=2, maximum=MAX_VECTOR_ITEMS),
            },
            ("p_values", "method"),
        ),
        "example_request": {
            "p_values": [0.004, 0.03, 0.2, 0.8],
            "method": "holm",
            "alpha": 0.05,
            "labels": ["a", "b", "c", "d"],
        },
    },
    "models.multiple_ols": {
        "request_schema": _object(
            {
                **_model_properties,
                "covariance": {"type": "string", "enum": ["nonrobust", "hc3"]},
            },
            ("response",),
        ),
        "example_request": {
            "response": [2.2, 4.1, 6.4, 8.1, 10.5, 11.9, 14.3, 16.0],
            "numeric_predictors": [
                {"dose": value} for value in [1, 2, 3, 4, 5, 6, 7, 8]
            ],
            "categorical_predictors": [{"batch": value} for value in ["A", "B"] * 4],
            "interactions": [],
            "include_intercept": True,
            "alpha": 0.05,
            "covariance": "hc3",
        },
    },
    "models.linear_mixed_effects": {
        "request_schema": _object(
            {
                **_mixed_model_properties,
                "group_ids": _strings(minimum=6),
                "random_slope_predictors": _record_rows(_NUMBER, maximum_fields=4),
                "fit_method": {"type": "string", "enum": ["reml", "ml"]},
                "covariance_structure": {
                    "type": "string",
                    "enum": ["independent", "unstructured"],
                },
                "max_iterations": {"type": "integer", "minimum": 1, "maximum": 1_000},
            },
            ("response", "group_ids"),
        ),
        "example_request": {
            "response": [
                8.1,
                9.0,
                9.8,
                9.5,
                10.4,
                11.3,
                10.7,
                11.6,
                12.6,
                12.2,
                13.1,
                14.0,
                13.4,
                14.2,
                15.3,
            ],
            "group_ids": [f"g{group}" for group in range(5) for _ in range(3)],
            "numeric_predictors": [
                {"time": time} for _ in range(5) for time in (0.0, 1.0, 2.0)
            ],
            "interactions": [],
            "fit_method": "reml",
            "covariance_structure": "independent",
            "alpha": 0.05,
            "max_iterations": 300,
        },
    },
    "inference.mann_whitney_u": {
        "request_schema": _object(
            {
                "group1": _numbers(),
                "group2": _numbers(),
                "alternative": {
                    "type": "string",
                    "enum": ["two_sided", "less", "greater"],
                },
                "method": {"type": "string", "enum": ["auto", "exact", "asymptotic"]},
                "alpha": deepcopy(_ALPHA),
            },
            ("group1", "group2"),
        ),
        "example_request": {
            "group1": [1.2, 1.8, 2.1, 2.9, 3.1],
            "group2": [3.4, 3.9, 4.2, 4.8, 5.0],
            "alternative": "two_sided",
            "method": "auto",
            "alpha": 0.05,
        },
    },
    "inference.wilcoxon_signed_rank": {
        "request_schema": _object(
            {
                "before_label": {"type": "string", "minLength": 1, "maxLength": 255},
                "after_label": {"type": "string", "minLength": 1, "maxLength": 255},
                "before": _numbers(),
                "after": _numbers(),
                "pair_labels": {
                    "type": ["array", "null"],
                    "items": deepcopy(_SHORT_STRING),
                    "minItems": 2,
                    "maxItems": MAX_VECTOR_ITEMS,
                },
                "alternative": {
                    "type": "string",
                    "enum": ["two_sided", "less", "greater"],
                },
                "zero_method": {"type": "string", "enum": ["wilcox", "pratt"]},
                "method": {"type": "string", "enum": ["auto", "exact", "asymptotic"]},
                "alpha": deepcopy(_ALPHA),
            },
            ("before", "after"),
        ),
        "example_request": {
            "before": [12, 15, 18, 21, 25, 29],
            "after": [10, 16, 15, 19, 20, 25],
            "alternative": "two_sided",
            "zero_method": "wilcox",
            "method": "auto",
            "alpha": 0.05,
        },
    },
    "inference.kruskal_wallis": {
        "request_schema": _object(
            {
                "values": _numbers(minimum=6),
                "groups": _strings(minimum=6),
                "alpha": deepcopy(_ALPHA),
                "level_order": _string_list(minimum=2),
                "post_hoc": {"type": "string", "enum": ["none", "dunn_holm"]},
            },
            ("values", "groups"),
        ),
        "example_request": {
            "values": [1.1, 1.8, 2.2, 3.0, 3.3, 4.0, 5.2, 5.8, 6.4],
            "groups": ["control"] * 3 + ["low"] * 3 + ["high"] * 3,
            "alpha": 0.05,
            "post_hoc": "dunn_holm",
        },
    },
    "inference.permutation_test": {
        "request_schema": _object(
            {
                "sample1": _numbers(),
                "sample2": _numbers(),
                "paired": {"type": "boolean"},
                "statistic": {
                    "type": "string",
                    "enum": ["mean", "median", "mean_difference", "median_difference"],
                },
                "alternative": {
                    "type": "string",
                    "enum": ["two_sided", "less", "greater"],
                },
                "n_resamples": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_RESAMPLES,
                },
                "seed": {"type": "integer", "minimum": 0, "maximum": 4_294_967_295},
                "alpha": deepcopy(_ALPHA),
            },
            ("sample1", "statistic", "n_resamples", "seed"),
        ),
        "example_request": {
            "sample1": [1, 2, 3, 4, 5],
            "sample2": [3, 4, 5, 6, 7],
            "paired": False,
            "statistic": "mean_difference",
            "alternative": "two_sided",
            "n_resamples": 499,
            "seed": 17,
            "alpha": 0.05,
        },
    },
    "inference.bootstrap_interval": {
        "request_schema": _object(
            {
                "sample1": _numbers(),
                "sample2": _numbers(),
                "paired": {"type": "boolean"},
                "statistic": {
                    "type": "string",
                    "enum": ["mean", "median", "mean_difference", "median_difference"],
                },
                "interval_method": {
                    "type": "string",
                    "enum": ["bca", "percentile", "basic"],
                },
                "n_resamples": {
                    "type": "integer",
                    "minimum": 2,
                    "maximum": MAX_RESAMPLES,
                },
                "seed": {"type": "integer", "minimum": 0, "maximum": 4_294_967_295},
                "alpha": deepcopy(_ALPHA),
            },
            ("sample1", "statistic", "n_resamples", "seed"),
        ),
        "example_request": {
            "sample1": [1.2, 1.9, 2.7, 3.3, 4.1, 5.0, 5.6, 6.2],
            "statistic": "mean",
            "interval_method": "percentile",
            "n_resamples": 499,
            "seed": 19,
            "alpha": 0.05,
        },
    },
    "models.robust_linear": {
        "request_schema": _object(
            {
                **_robust_model_properties,
                "estimator": {"type": "string", "enum": ["huber_t", "tukey_biweight"]},
                "scale_estimator": {"type": "string", "enum": ["mad", "huber"]},
                "tuning_constant": {
                    "type": "number",
                    "exclusiveMinimum": 0.1,
                    "maximum": 20,
                },
                "max_iterations": {"type": "integer", "minimum": 1, "maximum": 1_000},
            },
            ("response",),
        ),
        "example_request": {
            "response": [2.1, 4.0, 6.2, 8.1, 10.1, 12.0, 14.2, 30.0],
            "numeric_predictors": [{"dose": value} for value in range(1, 9)],
            "interactions": [],
            "include_intercept": True,
            "estimator": "huber_t",
            "scale_estimator": "mad",
            "tuning_constant": 1.345,
            "alpha": 0.05,
            "max_iterations": 200,
        },
    },
}
