"""Agent-facing contracts and allowlisted execution for retained statistical tools."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, is_dataclass
import math
from typing import Any, Final

from bms_stats_toolkit.expanded_contracts import EXPANDED_TOOL_CONTRACTS
from bms_stats_toolkit.scientific_contracts import SCIENTIFIC_TOOL_CONTRACTS
from bms_stats_toolkit.tools.descriptive.hierarchical import hierarchical_summary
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
from bms_stats_toolkit.tools.ranking.screening import classification_metrics, pareto_front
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


def _validate_json_value(schema: Mapping[str, Any], value: Any, *, path: str) -> None:
    expected_type = schema.get("type")
    if isinstance(expected_type, list):
        if value is None and "null" in expected_type:
            return
        non_null_types = [t for t in expected_type if t != "null"]
        last_error: ValueError | None = None
        for candidate_type in non_null_types:
            candidate_schema = {**schema, "type": candidate_type}
            try:
                _validate_json_value(candidate_schema, value, path=path)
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
                _validate_json_value(child_schema, item, path=f"{path}.{key}")
        return
    if expected_type == "array":
        if not isinstance(value, list):
            raise ValueError(f"{path} must be an array")
        minimum = schema.get("minItems")
        maximum = schema.get("maxItems")
        if minimum is not None and len(value) < minimum:
            raise ValueError(f"{path} must contain at least {minimum} items")
        if maximum is not None and len(value) > maximum:
            raise ValueError(f"{path} must contain at most {maximum} items")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(value):
                _validate_json_value(item_schema, item, path=f"{path}[{index}]")
        return
    if expected_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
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
        if isinstance(value, bool) or not isinstance(value, int):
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
    elif expected_type == "boolean" and not isinstance(value, bool):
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
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(
            f"tool produced non-finite scientific output at {path}; input scale or variation is unsupported"
        )
    if isinstance(value, Mapping):
        for key, item in value.items():
            _validate_finite_output(item, path=f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _validate_finite_output(item, path=f"{path}[{index}]")


def validate_tool_request(tool_id: str, inputs: Mapping[str, Any]) -> None:
    """Validate one allowlisted request without executing its numerical kernel."""
    contract = TOOL_CONTRACTS[tool_id]
    _validate_json_value(contract["request_schema"], inputs, path="input")


def execute_tool(tool_id: str, inputs: Mapping[str, Any]) -> dict[str, Any]:
    validate_tool_request(tool_id, inputs)
    handler = TOOL_HANDLERS[tool_id]
    result = handler(**dict(inputs))
    if not is_dataclass(result) or isinstance(result, type):
        raise RuntimeError(f"registered tool {tool_id} returned an unsupported result")
    serialized = asdict(result)
    _validate_finite_output(serialized, path="result")
    return serialized
