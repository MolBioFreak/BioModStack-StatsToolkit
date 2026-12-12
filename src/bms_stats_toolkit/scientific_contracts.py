"""Strict request schemas and executable examples for Phase 3a scientific tools."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

_NUMBER = {"type": "number"}
_ALPHA = {"type": "number", "exclusiveMinimum": 0.0, "exclusiveMaximum": 1.0}
_BINARY_INT = {"type": "integer", "minimum": 0, "maximum": 1}


def _obj(
    properties: Mapping[str, Mapping[str, Any]], required: tuple[str, ...]
) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": dict(properties),
        "required": list(required),
    }


def _num_arr(*, minimum: int = 2, maximum: int = 10_000) -> dict[str, Any]:
    return {"type": "array", "items": _NUMBER, "minItems": minimum, "maxItems": maximum}


_HIERARCHICAL_GRID_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "minProperties": 0,
    "maxProperties": 500,
    "additionalProperties": {
        "type": "object",
        "minProperties": 0,
        "maxProperties": 500,
        "additionalProperties": {"type": ["number", "boolean", "null"]},
    },
}

SCIENTIFIC_TOOL_CONTRACTS: Final[Mapping[str, Mapping[str, Any]]] = {
    "descriptive.summary": {
        "request_schema": _obj(
            {
                "columns": {
                    "type": "object",
                    "minProperties": 1,
                    "maxProperties": 5_000,
                    "additionalProperties": {
                        "type": "array",
                        "items": {"type": ["number", "null"]},
                        "minItems": 0,
                        "maxItems": 100_000,
                    },
                },
                "histogram_bins": {
                    "type": ["integer", "null"],
                    "minimum": 2,
                    "maximum": 200,
                },
                "shared_bins": {"type": "boolean"},
                "histogram_range": {
                    "type": ["array", "null"],
                    "items": _NUMBER,
                    "minItems": 2,
                    "maxItems": 2,
                },
            },
            ("columns",),
        ),
        "example_request": {
            "columns": {
                "plddt": [82.5, 88.0, 91.2, 85.4, 90.1, None],
                "iptm": [0.72, 0.81, 0.85, 0.79, 0.84, 0.80],
            },
            "histogram_bins": 5,
            "shared_bins": False,
        },
    },
    "descriptive.state_occupancy": {
        "request_schema": _obj(
            {
                "sampling_basis": {
                    "type": "string",
                    "enum": [
                        "independent",
                        "paired",
                        "nested",
                        "time_series",
                        "weighted",
                        "unknown",
                    ],
                },
                "event_mode": {
                    "type": "string",
                    "enum": ["binary", "exclusive", "overlapping"],
                },
                "unit_of_independence": {
                    "type": "string",
                    "enum": [
                        "observation",
                        "parent",
                        "paired_unit",
                        "replica",
                        "block",
                        "unknown",
                    ],
                },
                "states": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {
                        "type": ["string", "null"],
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "event_indicators": {
                    "type": ["object", "null"],
                    "minProperties": 1,
                    "maxProperties": 200,
                    "additionalProperties": {
                        "type": "array",
                        "minItems": 0,
                        "maxItems": 100_000,
                        "items": {
                            "type": ["integer", "null"],
                            "minimum": 0,
                            "maximum": 1,
                        },
                    },
                },
                "groups": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {
                        "type": ["string", "null"],
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "observation_ids": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {
                        "type": ["string", "null"],
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "unit_ids": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {
                        "type": ["string", "null"],
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "pair_ids": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {
                        "type": ["string", "null"],
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "replica_ids": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {
                        "type": ["string", "null"],
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "segment_ids": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {
                        "type": ["string", "null"],
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "times": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {"type": ["number", "null"]},
                },
                "durations": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {"type": ["number", "null"]},
                },
                "interval_starts": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {"type": ["number", "null"]},
                },
                "interval_ends": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {"type": ["number", "null"]},
                },
                "weights": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {"type": ["number", "null"]},
                },
                "values": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {"type": ["number", "null"]},
                },
                "exclusion_reasons": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {
                        "type": ["string", "null"],
                        "minLength": 1,
                        "maxLength": 128,
                    },
                },
                "additional_flags": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 100_000,
                    "items": {
                        "type": ["array", "null"],
                        "minItems": 0,
                        "maxItems": 32,
                        "items": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 128,
                        },
                    },
                },
                "target_state": {
                    "type": ["string", "null"],
                    "minLength": 1,
                    "maxLength": 256,
                },
                "categories": {
                    "type": ["array", "null"],
                    "minItems": 1,
                    "maxItems": 200,
                    "items": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "unknown_labels": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 64,
                    "items": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "group_order": {
                    "type": ["array", "null"],
                    "minItems": 1,
                    "maxItems": 200,
                    "items": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "requested_count": {
                    "type": ["integer", "null"],
                    "minimum": 0,
                },
                "requested_counts_by_group": {
                    "type": ["object", "null"],
                    "minProperties": 1,
                    "maxProperties": 200,
                    "additionalProperties": {"type": "integer", "minimum": 0},
                },
                "replica_aggregation": {
                    "type": "string",
                    "enum": ["equal_replica", "pooled_time"],
                },
                "max_time_gap": {
                    "type": ["number", "null"],
                    "exclusiveMinimum": 0.0,
                },
                "time_unit": {
                    "type": ["string", "null"],
                    "minLength": 1,
                    "maxLength": 64,
                },
                "weight_source": {
                    "type": ["string", "null"],
                    "minLength": 1,
                    "maxLength": 256,
                },
                "weight_normalization": {
                    "type": "string",
                    "enum": ["sum_to_one", "unnormalized_ratio"],
                },
                "missing_weight_policy": {
                    "type": "string",
                    "enum": ["unavailable", "exclude"],
                },
                "contrasts": {
                    "type": ["array", "null"],
                    "minItems": 0,
                    "maxItems": 200,
                    "items": _obj(
                        {
                            "left": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 256,
                            },
                            "right": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 256,
                            },
                            "label": {
                                "type": ["string", "null"],
                                "minLength": 1,
                                "maxLength": 256,
                            },
                            "state": {
                                "type": ["string", "null"],
                                "minLength": 1,
                                "maxLength": 256,
                            },
                        },
                        ("left", "right"),
                    ),
                },
                "interval_method": {
                    "type": "string",
                    "enum": [
                        "auto",
                        "none",
                        "wilson",
                        "newcombe_wilson",
                        "paired_unit_bootstrap",
                        "nested_unit_bootstrap",
                        "replica_bootstrap",
                        "block_bootstrap",
                    ],
                },
                "alpha": _ALPHA,
                "n_resamples": {
                    "type": "integer",
                    "minimum": 100,
                    "maximum": 50_000,
                },
                "seed": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 4_294_967_295,
                },
                "block_size": {
                    "type": ["integer", "null"],
                    "minimum": 1,
                    "maximum": 100_000,
                },
                "block_duration": {
                    "type": ["number", "null"],
                    "exclusiveMinimum": 0.0,
                },
                "sensitivity_block_sizes": {
                    "type": ["array", "null"],
                    "minItems": 1,
                    "maxItems": 12,
                    "items": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 100_000,
                    },
                },
                "sensitivity_block_durations": {
                    "type": ["array", "null"],
                    "minItems": 1,
                    "maxItems": 12,
                    "items": {
                        "type": "number",
                        "exclusiveMinimum": 0.0,
                    },
                },
                "confirmatory_family": {
                    "type": ["object", "null"],
                    "additionalProperties": False,
                    "properties": {
                        "name": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 128,
                        },
                        "adjustment": {
                            "type": "string",
                            "enum": ["none", "bonferroni"],
                        },
                    },
                    "required": ["name", "adjustment"],
                },
            },
            ("sampling_basis", "event_mode", "unit_of_independence"),
        ),
        "example_request": {
            "sampling_basis": "independent",
            "event_mode": "exclusive",
            "unit_of_independence": "observation",
            "states": [
                "open",
                "open",
                "closed",
                "open",
                "closed",
                "open",
                "open",
                "open",
                "open",
                "closed",
            ],
            "groups": [
                "baseline",
                "baseline",
                "baseline",
                "baseline",
                "baseline",
                "variant",
                "variant",
                "variant",
                "variant",
                "variant",
            ],
            "categories": ["open", "closed"],
            "target_state": "open",
            "contrasts": [
                {
                    "left": "baseline",
                    "right": "variant",
                    "label": "variant_minus_baseline",
                }
            ],
            "interval_method": "auto",
            "alpha": 0.05,
        },
    },
    "descriptive.hierarchical_summary": {
        "request_schema": _obj(
            {
                "expected": {
                    "type": "object",
                    "minProperties": 1,
                    "maxProperties": 500,
                    "additionalProperties": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 256},
                        "minItems": 1,
                        "maxItems": 500,
                    },
                },
                "values": _HIERARCHICAL_GRID_SCHEMA,
                "series": {
                    "type": "object",
                    "minProperties": 1,
                    "maxProperties": 5_000,
                    "additionalProperties": _HIERARCHICAL_GRID_SCHEMA,
                },
                "value_mode": {
                    "type": "string",
                    "enum": ["numeric", "boolean_fraction"],
                },
            },
            ("expected",),
        ),
        "example_request": {
            "expected": {
                "state_a": ["rep_1", "rep_2", "rep_3"],
                "state_b": ["rep_1", "rep_2", "rep_3"],
            },
            "values": {
                "state_a": {"rep_1": 1.2, "rep_2": 1.5, "rep_3": 1.8},
                "state_b": {"rep_1": 2.4, "rep_2": 2.7},
            },
            "value_mode": "numeric",
        },
    },
    "inference.binomial_exact": {
        "request_schema": _obj(
            {
                "successes": {"type": "integer", "minimum": 0},
                "trials": {"type": "integer", "minimum": 1},
                "null_probability": {
                    "type": "number",
                    "exclusiveMinimum": 0.0,
                    "exclusiveMaximum": 1.0,
                },
                "alternative": {
                    "type": "string",
                    "enum": ["two-sided", "greater", "less"],
                },
                "alpha": _ALPHA,
            },
            ("successes", "trials", "null_probability"),
        ),
        "example_request": {
            "successes": 18,
            "trials": 25,
            "null_probability": 0.5,
            "alternative": "greater",
            "alpha": 0.05,
        },
    },
    "inference.hypergeometric_enrichment": {
        "request_schema": _obj(
            {
                "population_size": {"type": "integer", "minimum": 1},
                "population_successes": {"type": "integer", "minimum": 0},
                "sample_size": {"type": "integer", "minimum": 1},
                "observed_successes": {"type": "integer", "minimum": 0},
                "alternative": {
                    "type": "string",
                    "enum": ["greater", "less", "two-sided"],
                },
                "alpha": _ALPHA,
            },
            (
                "population_size",
                "population_successes",
                "sample_size",
                "observed_successes",
            ),
        ),
        "example_request": {
            "population_size": 200,
            "population_successes": 20,
            "sample_size": 30,
            "observed_successes": 8,
            "alternative": "greater",
            "alpha": 0.05,
        },
    },
    "inference.two_proportion_test": {
        "request_schema": _obj(
            {
                "successes_a": {"type": "integer", "minimum": 0},
                "trials_a": {"type": "integer", "minimum": 1},
                "successes_b": {"type": "integer", "minimum": 0},
                "trials_b": {"type": "integer", "minimum": 1},
                "method": {"type": "string", "enum": ["fisher_exact", "z_pooled"]},
                "alternative": {
                    "type": "string",
                    "enum": ["two-sided", "greater", "less"],
                },
                "alpha": _ALPHA,
            },
            ("successes_a", "trials_a", "successes_b", "trials_b"),
        ),
        "example_request": {
            "successes_a": 16,
            "trials_a": 40,
            "successes_b": 6,
            "trials_b": 40,
            "method": "fisher_exact",
            "alternative": "two-sided",
            "alpha": 0.05,
        },
    },
    "inference.correlation_matrix": {
        "request_schema": _obj(
            {
                "columns": {
                    "type": "object",
                    "minProperties": 2,
                    "maxProperties": 50,
                    "additionalProperties": _num_arr(minimum=3, maximum=10_000),
                },
                "method": {
                    "type": "string",
                    "enum": ["pearson", "spearman", "kendall"],
                },
                "p_adjust_method": {
                    "type": "string",
                    "enum": ["none", "holm", "benjamini_hochberg", "bonferroni"],
                },
                "alpha": _ALPHA,
            },
            ("columns",),
        ),
        "example_request": {
            "columns": {
                "affinity": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                "stability": [1.2, 1.9, 3.1, 3.9, 5.2, 5.8],
                "noise": [3.0, 1.0, 4.0, 2.0, 5.0, 1.5],
            },
            "method": "pearson",
            "p_adjust_method": "benjamini_hochberg",
            "alpha": 0.05,
        },
    },
    "inference.distribution_comparison": {
        "request_schema": _obj(
            {
                "mode": {"type": "string", "enum": ["continuous", "discrete"]},
                "sample_a": _num_arr(minimum=2, maximum=10_000),
                "sample_b": _num_arr(minimum=2, maximum=10_000),
                "counts_a": _num_arr(minimum=2, maximum=10_000),
                "counts_b": _num_arr(minimum=2, maximum=10_000),
                "histogram_bins": {"type": "integer", "minimum": 2, "maximum": 200},
                "log_base": {"type": "string", "enum": ["bits", "nats"]},
                "alpha": _ALPHA,
            },
            (),
        ),
        "example_request": {
            "mode": "continuous",
            "sample_a": [1.1, 1.3, 1.5, 1.2, 1.4, 1.6],
            "sample_b": [2.1, 2.4, 2.2, 2.5, 2.3, 2.6],
            "histogram_bins": 10,
            "log_base": "bits",
            "alpha": 0.05,
        },
    },
    "timeseries.convergence_diagnostics": {
        "request_schema": _obj(
            {
                "values": _num_arr(minimum=12, maximum=50_000),
                "times": _num_arr(minimum=12, maximum=50_000),
                "max_lag": {"type": "integer", "minimum": 1, "maximum": 5000},
                "geweke_first_frac": {
                    "type": "number",
                    "exclusiveMinimum": 0.0,
                    "exclusiveMaximum": 1.0,
                },
                "geweke_last_frac": {
                    "type": "number",
                    "exclusiveMinimum": 0.0,
                    "exclusiveMaximum": 1.0,
                },
                "alpha": _ALPHA,
            },
            ("values",),
        ),
        "example_request": {
            "values": [
                1.0,
                1.1,
                0.9,
                1.05,
                0.95,
                1.02,
                0.98,
                1.01,
                0.99,
                1.03,
                0.97,
                1.0,
                1.02,
                0.98,
                1.01,
                0.99,
            ],
            "times": [
                0.0,
                1.0,
                2.0,
                3.0,
                4.0,
                5.0,
                6.0,
                7.0,
                8.0,
                9.0,
                10.0,
                11.0,
                12.0,
                13.0,
                14.0,
                15.0,
            ],
            "alpha": 0.05,
        },
    },
    "multivariate.distance_clustering": {
        "request_schema": _obj(
            {
                "distance_matrix": {
                    "type": "array",
                    "minItems": 3,
                    "maxItems": 1000,
                    "items": _num_arr(minimum=3, maximum=1000),
                },
                "method": {"type": "string", "enum": ["hierarchical", "dbscan"]},
                "linkage": {
                    "type": "string",
                    "enum": ["average", "complete", "single", "ward_approx"],
                },
                "n_clusters": {"type": "integer", "minimum": 1, "maximum": 1000},
                "distance_threshold": {"type": "number", "minimum": 0.0},
                "min_samples": {"type": "integer", "minimum": 1, "maximum": 1000},
                "mds_components": {"type": "integer", "minimum": 0, "maximum": 5},
            },
            ("distance_matrix",),
        ),
        "example_request": {
            "distance_matrix": [
                [0.0, 0.2, 0.3, 3.0, 3.1],
                [0.2, 0.0, 0.25, 2.9, 3.0],
                [0.3, 0.25, 0.0, 3.1, 3.2],
                [3.0, 2.9, 3.1, 0.0, 0.2],
                [3.1, 3.0, 3.2, 0.2, 0.0],
            ],
            "method": "hierarchical",
            "linkage": "average",
            "n_clusters": 2,
            "mds_components": 2,
        },
    },
    "multivariate.pca": {
        "request_schema": _obj(
            {
                "matrix": {
                    "type": "array",
                    "minItems": 2,
                    "maxItems": 5000,
                    "items": _num_arr(minimum=1, maximum=2000),
                },
                "n_components": {"type": "integer", "minimum": 1, "maximum": 50},
                "standardize": {"type": "boolean"},
                "feature_names": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                    "minItems": 1,
                    "maxItems": 2000,
                },
                "sample_labels": {
                    "type": ["array", "null"],
                    "items": {"type": "string", "minLength": 1, "maxLength": 200},
                    "minItems": 2,
                    "maxItems": 5000,
                },
                "group_labels": {
                    "type": ["array", "null"],
                    "items": {"type": "string", "minLength": 1, "maxLength": 200},
                    "minItems": 2,
                    "maxItems": 5000,
                },
            },
            ("matrix",),
        ),
        "example_request": {
            "matrix": [
                [1.0, 2.0, 0.5],
                [2.0, 4.1, 0.4],
                [3.0, 5.9, 0.6],
                [4.0, 8.0, 0.3],
                [5.0, 10.2, 0.7],
            ],
            "n_components": 2,
            "standardize": False,
        },
    },
    "ranking.classification_metrics": {
        "request_schema": _obj(
            {
                "labels": {
                    "type": "array",
                    "items": _BINARY_INT,
                    "minItems": 4,
                    "maxItems": 50_000,
                },
                "scores": _num_arr(minimum=4, maximum=50_000),
                "score_label": {
                    "type": ["string", "null"],
                    "minLength": 1,
                    "maxLength": 200,
                },
                "comparison_series": {
                    "type": ["object", "null"],
                    "minProperties": 1,
                    "maxProperties": 12,
                    "additionalProperties": _num_arr(minimum=4, maximum=50_000),
                },
                "enrichment_fractions": {
                    "type": "array",
                    "items": {
                        "type": "number",
                        "exclusiveMinimum": 0.0,
                        "maximum": 1.0,
                    },
                    "minItems": 1,
                    "maxItems": 20,
                },
                "top_k": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 1},
                    "minItems": 1,
                    "maxItems": 20,
                },
                "alpha": _ALPHA,
            },
            ("labels", "scores"),
        ),
        "example_request": {
            "labels": [1, 1, 1, 0, 1, 0, 0, 0],
            "scores": [0.95, 0.85, 0.72, 0.60, 0.55, 0.30, 0.20, 0.10],
            "enrichment_fractions": [0.25, 0.5],
            "top_k": [2, 4],
            "alpha": 0.05,
        },
    },
    "ranking.pareto_front": {
        "request_schema": _obj(
            {
                "rows": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 10_000,
                    "items": {
                        "type": "object",
                        "minProperties": 1,
                        "additionalProperties": _NUMBER,
                    },
                },
                "objectives": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 16,
                    "items": _obj(
                        {
                            "key": {"type": "string", "minLength": 1},
                            "direction": {"type": "string", "enum": ["min", "max"]},
                            "weight": {"type": "number", "exclusiveMinimum": 0.0},
                        },
                        ("key", "direction"),
                    ),
                },
            },
            ("rows", "objectives"),
        ),
        "example_request": {
            "rows": [
                {"ddg": -12.0, "iptm": 0.85},
                {"ddg": -10.0, "iptm": 0.90},
                {"ddg": -8.0, "iptm": 0.70},
            ],
            "objectives": [
                {"key": "ddg", "direction": "min", "weight": 1.0},
                {"key": "iptm", "direction": "max", "weight": 1.0},
            ],
        },
    },
    "models.logistic_regression": {
        "request_schema": _obj(
            {
                "x": {
                    "type": "array",
                    "minItems": 10,
                    "maxItems": 10_000,
                    "items": _num_arr(minimum=1, maximum=30),
                },
                "y": {
                    "type": "array",
                    "items": _BINARY_INT,
                    "minItems": 10,
                    "maxItems": 10_000,
                },
                "feature_names": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                    "minItems": 1,
                    "maxItems": 30,
                },
                "fit_intercept": {"type": "boolean"},
                "alpha": _ALPHA,
            },
            ("x", "y"),
        ),
        "example_request": {
            "x": [
                [-2.0],
                [-1.5],
                [-1.0],
                [-0.5],
                [-0.2],
                [0.2],
                [0.5],
                [1.0],
                [1.5],
                [2.0],
                [2.5],
                [-2.5],
            ],
            "y": [0, 0, 0, 0, 1, 0, 1, 1, 1, 1, 1, 0],
            "feature_names": ["score"],
            "fit_intercept": True,
            "alpha": 0.05,
        },
    },
}

__all__ = ["SCIENTIFIC_TOOL_CONTRACTS"]
