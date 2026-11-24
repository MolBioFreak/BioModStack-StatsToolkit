"""Unit and contract tests for Phase 3a scientific statistical tools."""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy import stats

from bms_stats_toolkit.execution import execute_tool
from bms_stats_toolkit.scientific_contracts import SCIENTIFIC_TOOL_CONTRACTS


@pytest.mark.parametrize("tool_id", sorted(SCIENTIFIC_TOOL_CONTRACTS))
def test_scientific_tool_example_executes_cleanly(tool_id: str) -> None:
    example = SCIENTIFIC_TOOL_CONTRACTS[tool_id]["example_request"]
    result = execute_tool(tool_id, example)
    assert isinstance(result, dict)
    assert result


def test_binomial_exact_matches_scipy() -> None:
    res = execute_tool(
        "inference.binomial_exact",
        {"successes": 18, "trials": 100, "null_probability": 0.1, "alternative": "greater"},
    )
    ref = stats.binomtest(18, 100, p=0.1, alternative="greater")
    assert res["p_value"] == pytest.approx(ref.pvalue, rel=1e-9)
    assert res["observed_proportion"] == pytest.approx(0.18)
    assert res["fold_enrichment"] == pytest.approx(1.8)
    assert 0.0 <= res["ci_low"] <= res["observed_proportion"] <= res["ci_high"] <= 1.0


def test_hypergeometric_enrichment_matches_scipy() -> None:
    res = execute_tool(
        "inference.hypergeometric_enrichment",
        {
            "population_size": 100,
            "population_successes": 20,
            "sample_size": 15,
            "observed_successes": 7,
            "alternative": "greater",
        },
    )
    ref_p = float(stats.hypergeom.sf(6, 100, 20, 15))
    assert res["p_value"] == pytest.approx(ref_p, rel=1e-9)
    assert res["expected_successes"] == pytest.approx(3.0)
    assert res["fold_enrichment"] == pytest.approx(7.0 / 3.0)


def test_two_proportion_fisher_and_z_pooled() -> None:
    fisher = execute_tool(
        "inference.two_proportion_test",
        {
            "successes_a": 25,
            "trials_a": 50,
            "successes_b": 10,
            "trials_b": 50,
            "method": "fisher_exact",
        },
    )
    ref_or, ref_p = stats.fisher_exact([[25, 25], [10, 40]])
    assert fisher["p_value"] == pytest.approx(ref_p, rel=1e-9)
    assert fisher["odds_ratio"] == pytest.approx(ref_or, rel=1e-9)

    zres = execute_tool(
        "inference.two_proportion_test",
        {
            "successes_a": 25,
            "trials_a": 50,
            "successes_b": 10,
            "trials_b": 50,
            "method": "z_pooled",
        },
    )
    assert zres["z_statistic"] is not None
    assert zres["p_value"] < 0.01


def test_correlation_matrix_spearman_and_constant_column() -> None:
    res = execute_tool(
        "inference.correlation_matrix",
        {
            "columns": {
                "x": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                "y": [1.2, 1.9, 3.1, 4.2, 4.9, 6.3],
                "const": [5.0, 5.0, 5.0, 5.0, 5.0, 5.0],
            },
            "method": "spearman",
            "p_adjust_method": "benjamini_hochberg",
        },
    )
    assert list(res["keys"]) == ["x", "y", "const"]
    assert res["correlation_matrix"][0][1] == pytest.approx(1.0)
    assert res["correlation_matrix"][0][2] is None
    assert res["p_value_matrix"][0][2] is None


def test_distribution_comparison_continuous_and_discrete() -> None:
    cont = execute_tool(
        "inference.distribution_comparison",
        {
            "mode": "continuous",
            "sample_a": [1.0, 1.2, 1.1, 0.9, 1.3, 1.05],
            "sample_b": [2.0, 2.2, 2.1, 1.9, 2.3, 2.05],
        },
    )
    ref_ks = stats.ks_2samp([1.0, 1.2, 1.1, 0.9, 1.3, 1.05], [2.0, 2.2, 2.1, 1.9, 2.3, 2.05])
    assert cont["ks_statistic"] == pytest.approx(ref_ks.statistic, rel=1e-9)
    assert cont["wasserstein_distance"] == pytest.approx(1.0, rel=1e-6)
    assert cont["js_divergence"] > 0.0

    disc = execute_tool(
        "inference.distribution_comparison",
        {
            "mode": "discrete",
            "counts_a": [50.0, 25.0, 15.0, 10.0],
            "counts_b": [25.0, 25.0, 25.0, 25.0],
            "log_base": "bits",
        },
    )
    assert disc["ks_statistic"] is None
    assert 0.0 < disc["js_divergence"] <= 1.0
    assert disc["total_variation_distance"] == pytest.approx(0.25)


def test_convergence_diagnostics_stationary_vs_drifting() -> None:
    rng = np.random.default_rng(42)
    stationary = (rng.normal(loc=2.0, scale=0.1, size=200)).tolist()
    res_stat = execute_tool("timeseries.convergence_diagnostics", {"values": stationary})
    assert res_stat["converged"] is True
    assert res_stat["effective_sample_size"] > 50.0
    assert len(res_stat["block_curve"]) >= 3

    drifting = (np.linspace(1.0, 5.0, 100) + rng.normal(0.0, 0.05, size=100)).tolist()
    res_drift = execute_tool("timeseries.convergence_diagnostics", {"values": drifting})
    assert res_drift["converged"] is False
    assert res_drift["drift_slope"] > 0.03
    assert res_drift["drift_p_value"] < 1e-6


def test_distance_clustering_hierarchical_and_dbscan() -> None:
    # Two tight clusters of 3 points each
    pts = np.array([[0.0, 0.0], [0.1, 0.0], [0.0, 0.1], [5.0, 5.0], [5.1, 5.0], [5.0, 5.1]])
    d = np.sqrt(np.sum((pts[:, None, :] - pts[None, :, :]) ** 2, axis=-1)).tolist()
    res_h = execute_tool(
        "multivariate.distance_clustering",
        {"distance_matrix": d, "method": "hierarchical", "n_clusters": 2, "mds_components": 2},
    )
    assert res_h["n_clusters"] == 2
    assert res_h["labels"][:3] == [res_h["labels"][0]] * 3
    assert res_h["labels"][3:] == [res_h["labels"][3]] * 3
    assert res_h["labels"][0] != res_h["labels"][3]
    assert res_h["silhouette_mean"] > 0.9
    assert len(res_h["mds_coordinates"]) == 6

    res_db = execute_tool(
        "multivariate.distance_clustering",
        {"distance_matrix": d, "method": "dbscan", "distance_threshold": 0.5, "min_samples": 2},
    )
    assert res_db["n_clusters"] == 2
    assert res_db["noise_count"] == 0


def test_pca_deterministic_sign_and_variance() -> None:
    mat = [[1.0, 2.0, 0.1], [2.0, 4.0, 0.2], [3.0, 6.0, 0.0], [4.0, 8.0, 0.3], [5.0, 10.0, 0.1]]
    r1 = execute_tool("multivariate.pca", {"matrix": mat, "n_components": 2})
    r2 = execute_tool("multivariate.pca", {"matrix": mat, "n_components": 2})
    assert r1 == r2
    assert r1["explained_variance_ratio"][0] > 0.99
    assert r1["cumulative_explained_variance_ratio"][-1] == pytest.approx(1.0, abs=1e-6)


def test_classification_metrics_perfect_and_delong() -> None:
    labels = [1, 1, 1, 1, 0, 0, 0, 0, 0, 0]
    scores = [0.95, 0.9, 0.85, 0.8, 0.4, 0.35, 0.3, 0.2, 0.1, 0.05]
    res = execute_tool(
        "ranking.classification_metrics",
        {"labels": labels, "scores": scores, "enrichment_fractions": [0.2, 0.4], "top_k": [4]},
    )
    assert res["roc_auc"] == pytest.approx(1.0)
    assert res["pr_auc"] == pytest.approx(1.0)
    assert res["youden_j"] == pytest.approx(1.0)
    assert res["enrichment_factors"][0]["ef"] == pytest.approx(2.5)
    assert res["top_k_metrics"][0]["recall"] == pytest.approx(1.0)


def test_pareto_front_ranks_and_desirability() -> None:
    rows = [
        {"score": 10.0, "cost": 1.0},
        {"score": 8.0, "cost": 0.5},
        {"score": 6.0, "cost": 2.0},
    ]
    res = execute_tool(
        "ranking.pareto_front",
        {
            "rows": rows,
            "objectives": [
                {"key": "score", "direction": "max", "weight": 1.0},
                {"key": "cost", "direction": "min", "weight": 1.0},
            ],
        },
    )
    assert res["is_pareto_front"] == [True, True, False]
    assert res["front_ranks"] == [1, 1, 2]
    assert res["pareto_indices"] == [0, 1]


def test_logistic_regression_fits_and_rejects_perfect_separation() -> None:
    x = [[-3.0], [-2.5], [-2.0], [-1.2], [-0.5], [-0.2], [0.1], [0.4], [1.0], [1.5], [2.2], [3.0]]
    y = [0, 0, 0, 1, 0, 0, 1, 0, 1, 1, 1, 1]
    res = execute_tool("models.logistic_regression", {"x": x, "y": y, "feature_names": ["dose"]})
    assert res["converged"] is True
    assert res["roc_auc"] > 0.8
    assert res["coefficients"][1]["name"] == "dose"
    assert res["coefficients"][1]["estimate"] > 0.0
    assert math.isfinite(res["coefficients"][1]["odds_ratio"])

    with pytest.raises(ValueError):
        execute_tool("models.logistic_regression", {"x": x, "y": [0] * 12})


def test_adjust_p_values_bonferroni() -> None:
    res = execute_tool(
        "inference.adjust_p_values",
        {"p_values": [0.01, 0.04, 0.3], "method": "bonferroni"},
    )
    assert res["adjusted_p_values"] == pytest.approx([0.03, 0.12, 0.9])
