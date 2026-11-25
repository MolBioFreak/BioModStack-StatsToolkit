from __future__ import annotations

import math
import inspect
from typing import Any

import pytest

from bms_stats_toolkit.execution import (
    TOOL_CONTRACTS,
    TOOL_HANDLERS,
    execute_tool,
    validate_tool_request,
)
from bms_stats_toolkit.registry import CAPABILITY_REGISTRY, REGISTRY_VERSION


NEW_TOOL_IDS = {
    "inference.one_way_anova",
    "inference.factorial_anova",
    "inference.repeated_measures_anova",
    "inference.adjust_p_values",
    "models.multiple_ols",
    "models.linear_mixed_effects",
    "inference.mann_whitney_u",
    "inference.wilcoxon_signed_rank",
    "inference.kruskal_wallis",
    "inference.permutation_test",
    "inference.bootstrap_interval",
    "models.robust_linear",
}
EXPECTED_TOOL_IDS = {
    "descriptive.hierarchical_summary",
    "descriptive.summary",
    "inference.one_sample_t",
    "inference.paired_t",
    "inference.welch_t",
    "models.simple_ols",
    "doe.generate_design",
    "doe.fit_quadratic_response_surface",
    "quality.individuals_limits",
    "quality.individuals_capability",
    "quality.process_capability",
    *NEW_TOOL_IDS,
    "inference.binomial_exact",
    "inference.correlation_matrix",
    "inference.distribution_comparison",
    "inference.hypergeometric_enrichment",
    "inference.two_proportion_test",
    "models.logistic_regression",
    "multivariate.distance_clustering",
    "multivariate.pca",
    "ranking.classification_metrics",
    "ranking.pareto_front",
    "timeseries.convergence_diagnostics",
}


def _assert_finite_json(value: Any) -> None:
    if isinstance(value, float):
        assert math.isfinite(value)
    elif isinstance(value, dict):
        for child in value.values():
            _assert_finite_json(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _assert_finite_json(child)


def test_expanded_registry_handler_contract_sets_are_exact_and_executable() -> None:
    registry_tools = {
        str(item["id"]) for item in CAPABILITY_REGISTRY if item.get("kind") == "tool"
    }
    assert REGISTRY_VERSION == "1.3.0"
    assert registry_tools == EXPECTED_TOOL_IDS
    assert set(TOOL_HANDLERS) == EXPECTED_TOOL_IDS
    assert set(TOOL_CONTRACTS) == EXPECTED_TOOL_IDS
    assert len(EXPECTED_TOOL_IDS) == 34

    for tool_id in sorted(EXPECTED_TOOL_IDS):
        signature = inspect.signature(TOOL_HANDLERS[tool_id])
        assert set(TOOL_CONTRACTS[tool_id]["request_schema"]["properties"]) <= set(
            signature.parameters
        )
        example = TOOL_CONTRACTS[tool_id]["example_request"]
        validate_tool_request(tool_id, example)
        result = execute_tool(tool_id, example)
        assert isinstance(result, dict) and result
        _assert_finite_json(result)


@pytest.mark.parametrize(
    "tool_id", ["models.multiple_ols", "models.linear_mixed_effects"]
)
def test_model_contracts_do_not_expose_an_execution_language(tool_id: str) -> None:
    properties = TOOL_CONTRACTS[tool_id]["request_schema"]["properties"]
    assert "formula" not in properties
    assert "expression" not in properties
    with pytest.raises(ValueError, match="unexpected fields"):
        validate_tool_request(
            tool_id,
            {
                **TOOL_CONTRACTS[tool_id]["example_request"],
                "formula": "__import__('os')",
            },
        )


def test_resampling_contracts_publish_deterministic_bounded_admission() -> None:
    for tool_id in ["inference.permutation_test", "inference.bootstrap_interval"]:
        schema = TOOL_CONTRACTS[tool_id]["request_schema"]
        assert schema["properties"]["seed"]["type"] == "integer"
        assert schema["properties"]["n_resamples"]["maximum"] == 50_000
        assert "seed" in schema["required"]
        with pytest.raises(ValueError):
            validate_tool_request(
                tool_id,
                {**TOOL_CONTRACTS[tool_id]["example_request"], "n_resamples": 50_001},
            )
