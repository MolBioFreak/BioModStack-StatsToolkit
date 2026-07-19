"""Explicit platform capability registry."""

from __future__ import annotations

from typing import Final


REGISTRY_VERSION: Final = "1.0.0"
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
    {
        "id": "doe.fit_quadratic_response_surface",
        "kind": "tool",
        "version": "1.0.0",
        "summary": "Fit a quadratic response-surface model",
        "python_entrypoint": (
            "bms_stats_toolkit.tools.doe.response_surface:"
            "fit_quadratic_response_surface"
        ),
    },
    {
        "id": "doe.generate_design",
        "kind": "tool",
        "version": "1.0.0",
        "summary": "Generate a retained factorial or response-surface design",
        "python_entrypoint": "bms_stats_toolkit.tools.doe.designs:generate_design",
    },
    {
        "id": "inference.one_sample_t",
        "kind": "tool",
        "version": "1.0.0",
        "summary": "Run a one-sample t test",
        "python_entrypoint": "bms_stats_toolkit.tools.inference.t_tests:one_sample_t",
    },
    {
        "id": "inference.paired_t",
        "kind": "tool",
        "version": "1.0.0",
        "summary": "Run a paired-sample t test",
        "python_entrypoint": "bms_stats_toolkit.tools.inference.t_tests:paired_t",
    },
    {
        "id": "inference.welch_t",
        "kind": "tool",
        "version": "1.0.0",
        "summary": "Run a two-sample Welch t test",
        "python_entrypoint": "bms_stats_toolkit.tools.inference.t_tests:welch_t",
    },
    {
        "id": "models.simple_ols",
        "kind": "tool",
        "version": "1.0.0",
        "summary": "Fit a simple ordinary least-squares model",
        "python_entrypoint": "bms_stats_toolkit.tools.models.linear:simple_ols",
    },
    {
        "id": "quality.individuals_capability",
        "kind": "tool",
        "version": "1.0.0",
        "summary": "Calculate individuals capability using moving-range variation",
        "python_entrypoint": (
            "bms_stats_toolkit.tools.quality.capability:individuals_capability"
        ),
    },
    {
        "id": "quality.individuals_limits",
        "kind": "tool",
        "version": "1.0.0",
        "summary": "Calculate individuals limits",
        "python_entrypoint": (
            "bms_stats_toolkit.tools.quality.individuals_limits:individuals_limits"
        ),
    },
    {
        "id": "quality.process_capability",
        "kind": "tool",
        "version": "1.0.0",
        "summary": "Calculate process capability",
        "python_entrypoint": (
            "bms_stats_toolkit.tools.quality.capability:process_capability"
        ),
    },
)
