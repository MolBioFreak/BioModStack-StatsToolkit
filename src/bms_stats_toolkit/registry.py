"""Explicit platform capability registry."""

from __future__ import annotations

from typing import Final


REGISTRY_VERSION: Final = "1.1.0"


def _tool(tool_id: str, summary: str, entrypoint: str) -> dict[str, str]:
    return {
        "id": tool_id,
        "kind": "tool",
        "version": "1.0.0",
        "summary": summary,
        "python_entrypoint": entrypoint,
    }


_TOOL_CAPABILITIES: Final = (
    _tool(
        "doe.fit_quadratic_response_surface",
        "Fit a quadratic response-surface model",
        "bms_stats_toolkit.tools.doe.response_surface:fit_quadratic_response_surface",
    ),
    _tool(
        "doe.generate_design",
        "Generate a retained factorial or response-surface design",
        "bms_stats_toolkit.tools.doe.designs:generate_design",
    ),
    _tool(
        "inference.adjust_p_values",
        "Apply Holm or Benjamini-Hochberg p-value adjustment",
        "bms_stats_toolkit.tools.inference.multiplicity:adjust_p_values",
    ),
    _tool(
        "inference.bootstrap_interval",
        "Estimate a deterministic bootstrap confidence interval",
        "bms_stats_toolkit.tools.inference.resampling:bootstrap_interval",
    ),
    _tool(
        "inference.factorial_anova",
        "Run a bounded two-factor fixed-effects ANOVA",
        "bms_stats_toolkit.tools.inference.anova:factorial_anova",
    ),
    _tool(
        "inference.kruskal_wallis",
        "Run Kruskal-Wallis with optional Dunn-Holm comparisons",
        "bms_stats_toolkit.tools.inference.nonparametric:kruskal_wallis",
    ),
    _tool(
        "inference.mann_whitney_u",
        "Run a two-group Mann-Whitney rank test",
        "bms_stats_toolkit.tools.inference.nonparametric:mann_whitney_u",
    ),
    _tool(
        "inference.one_sample_t",
        "Run a one-sample t test",
        "bms_stats_toolkit.tools.inference.t_tests:one_sample_t",
    ),
    _tool(
        "inference.one_way_anova",
        "Run equal-variance or Welch one-way ANOVA with declared post-hoc inference",
        "bms_stats_toolkit.tools.inference.anova:one_way_anova",
    ),
    _tool(
        "inference.paired_t",
        "Run a paired-sample t test",
        "bms_stats_toolkit.tools.inference.t_tests:paired_t",
    ),
    _tool(
        "inference.permutation_test",
        "Run deterministic bounded randomization inference",
        "bms_stats_toolkit.tools.inference.resampling:permutation_test",
    ),
    _tool(
        "inference.repeated_measures_anova",
        "Run one-factor balanced repeated-measures ANOVA",
        "bms_stats_toolkit.tools.inference.anova:repeated_measures_anova",
    ),
    _tool(
        "inference.welch_t",
        "Run a two-sample Welch t test",
        "bms_stats_toolkit.tools.inference.t_tests:welch_t",
    ),
    _tool(
        "inference.wilcoxon_signed_rank",
        "Run a paired Wilcoxon signed-rank test",
        "bms_stats_toolkit.tools.inference.nonparametric:wilcoxon_signed_rank",
    ),
    _tool(
        "models.linear_mixed_effects",
        "Fit a Gaussian random-intercept mixed-effects model",
        "bms_stats_toolkit.tools.models.mixed_linear:linear_mixed_effects",
    ),
    _tool(
        "models.multiple_ols",
        "Fit bounded multiple ordinary least squares with diagnostics",
        "bms_stats_toolkit.tools.models.multiple_linear:multiple_ols",
    ),
    _tool(
        "models.robust_linear",
        "Fit a bounded robust linear model with declared M-estimator",
        "bms_stats_toolkit.tools.models.robust_linear:robust_linear",
    ),
    _tool(
        "models.simple_ols",
        "Fit a simple ordinary least-squares model",
        "bms_stats_toolkit.tools.models.linear:simple_ols",
    ),
    _tool(
        "quality.individuals_capability",
        "Calculate individuals capability using moving-range variation",
        "bms_stats_toolkit.tools.quality.capability:individuals_capability",
    ),
    _tool(
        "quality.individuals_limits",
        "Calculate individuals limits",
        "bms_stats_toolkit.tools.quality.individuals_limits:individuals_limits",
    ),
    _tool(
        "quality.process_capability",
        "Calculate process capability",
        "bms_stats_toolkit.tools.quality.capability:process_capability",
    ),
)

EXPECTED_TOOL_IDS: Final = frozenset(item["id"] for item in _TOOL_CAPABILITIES)
CAPABILITY_REGISTRY: Final = (
    {
        "id": "platform.status",
        "kind": "platform",
        "version": "1.0.0",
        "summary": "Read-only platform status",
    },
    {
        "id": "platform.discovery",
        "kind": "platform",
        "version": "1.0.0",
        "summary": "Versioned capability discovery",
    },
    *_TOOL_CAPABILITIES,
)
