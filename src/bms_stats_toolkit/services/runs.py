"""Durable orchestration around the characterized allowlisted kernels."""

from __future__ import annotations

from dataclasses import asdict
import hashlib
from importlib.metadata import PackageNotFoundError, version as package_version
import inspect

import json
import platform
import re
from typing import TYPE_CHECKING, Any, Mapping

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from bms_stats_toolkit.execution import (
    MAX_VECTOR_ITEMS,
    TOOL_HANDLERS,
    execute_tool,
    validate_tool_request,
)
from bms_stats_toolkit.persistence.analytics import AnalyticsStore
from bms_stats_toolkit.persistence.artifacts import ArtifactReceipt, ArtifactStore
from bms_stats_toolkit.persistence.metadata import (
    DEFAULT_WORKSPACE_ID,
    MetadataStore,
    _UNSET,
    canonical_json,
    compact_summary_payload,
    new_id,
    normalize_run_notes,
    normalize_run_title,
    parse_figure_settings_json,
    utc_now,
)
from bms_stats_toolkit.services.coordination import MutationGate

if TYPE_CHECKING:
    from bms_stats_toolkit.services.datasets import DatasetService


class IdempotencyConflict(ValueError):
    """A caller reused a key for a different canonical operation."""


class RunAuthorityConflict(ValueError):
    """A request named contradictory input authorities before admission."""


_ENGINE_PROVENANCE: dict[str, tuple[str, str]] = {
    "descriptive.hierarchical_summary": (
        "numpy",
        "two-level stratified hierarchical summary over expected outer/inner grid",
    ),
    "descriptive.state_occupancy": (
        "scipy",
        "state occupancy reconciliation, Wilson/Newcombe-Wilson intervals, temporal diagnostics, external weighting, and unit/block bootstrap contrasts",
    ),
    "descriptive.summary": (
        "numpy",
        "batched per-column descriptive summary (sample SD, type-7 quartiles, optional histogram)",
    ),
    "doe.fit_quadratic_response_surface": (
        "statsmodels",
        "statsmodels.api.OLS.fit",
    ),
    "doe.generate_design": ("pydoe3", "pyDOE3 allowlisted design generator"),
    "inference.adjust_p_values": ("numpy", "bounded Holm/BH adjustment equations"),
    "inference.bootstrap_interval": ("numpy", "bounded deterministic bootstrap engine"),
    "inference.factorial_anova": ("statsmodels", "bounded OLS ANOVA decomposition"),
    "inference.kruskal_wallis": ("scipy", "scipy.stats.kruskal and Dunn-Holm"),
    "inference.mann_whitney_u": ("scipy", "scipy.stats.mannwhitneyu"),
    "inference.one_sample_t": ("scipy", "scipy.stats.ttest_1samp"),
    "inference.one_way_anova": ("scipy", "classical/Welch ANOVA and declared post-hoc"),
    "inference.paired_t": ("scipy", "scipy.stats.ttest_rel"),
    "inference.permutation_test": ("numpy", "bounded deterministic permutation engine"),
    "inference.repeated_measures_anova": (
        "statsmodels",
        "balanced repeated-measures decomposition",
    ),
    "inference.welch_t": ("scipy", "scipy.stats.ttest_ind(equal_var=False)"),
    "inference.wilcoxon_signed_rank": ("scipy", "scipy.stats.wilcoxon"),
    "models.linear_mixed_effects": (
        "statsmodels",
        "statsmodels.regression.MixedLM.fit",
    ),
    "models.multiple_ols": ("statsmodels", "statsmodels.api.OLS.fit"),
    "models.robust_linear": ("statsmodels", "statsmodels.api.RLM.fit"),
    "models.simple_ols": ("statsmodels", "statsmodels.api.OLS.fit"),
    "quality.individuals_capability": (
        "numpy",
        "NumPy moving-range capability equations",
    ),
    "quality.individuals_limits": (
        "numpy",
        "NumPy individuals-limit equations",
    ),
    "quality.process_capability": (
        "numpy",
        "NumPy process-capability equations",
    ),
    "inference.binomial_exact": (
        "scipy",
        "scipy.stats.binomtest and exact Clopper-Pearson CI",
    ),
    "inference.correlation_matrix": (
        "scipy",
        "pairwise Pearson/Spearman/Kendall with Fisher-z CI and multiplicity adjustment",
    ),
    "inference.distribution_comparison": (
        "scipy",
        "KS, Wasserstein, energy, Jensen-Shannon, and KL divergence",
    ),
    "inference.hypergeometric_enrichment": (
        "scipy",
        "scipy.stats.hypergeom and Fisher exact enrichment",
    ),
    "inference.two_proportion_test": (
        "scipy",
        "Fisher exact and pooled-proportion z-test with Wilson CI",
    ),
    "models.logistic_regression": ("statsmodels", "statsmodels.api.Logit.fit"),
    "multivariate.distance_clustering": (
        "scipy",
        "hierarchical/DBSCAN distance clustering, medoids, silhouette, and classical MDS",
    ),
    "multivariate.pca": (
        "numpy",
        "sign-deterministic SVD principal component analysis",
    ),
    "ranking.classification_metrics": (
        "numpy",
        "DeLong ROC-AUC CI, PR-AUC, Youden J, enrichment factors, and top-k",
    ),
    "ranking.pareto_front": (
        "numpy",
        "fast non-dominated sorting, crowding distance, and desirability",
    ),
    "timeseries.convergence_diagnostics": (
        "scipy",
        "FFT ACF, Flyvbjerg-Petersen block SEM, Geweke z, changepoint, and drift",
    ),
}

PUBLIC_VALIDATION_MESSAGE = "The statistical request was rejected."
PUBLIC_EXECUTION_MESSAGE = "The statistical execution could not be completed."
_RECOVERY_EXPLANATIONS = {
    "incomplete_stage": "Execution stopped before result materialization began.",
    "result_manifest_incomplete": "Persisted result evidence is incomplete.",
    "result_manifest_invalid": "Persisted result evidence is not a valid terminal envelope.",
    "artifact_verification_failed": "A persisted result artifact failed integrity verification.",
    "relation_verification_failed": "A persisted analytical relation failed integrity verification.",
    "recorded_evidence_incomplete": "Recorded execution evidence could not be verified as complete.",
}
_RUN_REQUEST_FIELDS = frozenset(
    {
        "schema_version",
        "workspace_id",
        "dataset_version_id",
        "tool_id",
        "inputs",
        "variables",
        "parameters",
        "title",
        "notes",
    }
)
_STATE_OCCUPANCY_COLUMN_FIELDS = frozenset(
    {
        "states",
        "groups",
        "observation_ids",
        "unit_ids",
        "pair_ids",
        "replica_ids",
        "segment_ids",
        "times",
        "durations",
        "interval_starts",
        "interval_ends",
        "weights",
        "values",
        "exclusion_reasons",
        "additional_flags",
    }
)
_STATE_OCCUPANCY_VECTOR_ROLES = _STATE_OCCUPANCY_COLUMN_FIELDS | {"event_indicators"}
_SAFE_VALIDATION_DETAIL = re.compile(
    r"^input(?:\.[A-Za-z_][A-Za-z0-9_]*|\[[0-9]+\])*(?: "
    r"(?:must|is missing required fields:|has unexpected fields:).*)$"
)
_SAFE_RESULT_DETAIL = re.compile(
    r"^tool produced non-finite scientific output at "
    r"result(?:\.[A-Za-z_][A-Za-z0-9_]*|\[[0-9]+\])*; "
    r"input scale or variation is unsupported$"
)
_SENSITIVE_VALIDATION_DETAIL = re.compile(
    r"[/\\]|\b(?:attach|credential|delete|insert|password|secret|select|sqlite|token|update)\b",
    re.IGNORECASE,
)


def _public_validation_detail(exc: BaseException) -> str:
    detail = str(exc)
    if (
        len(detail) <= 300
        and not _SENSITIVE_VALIDATION_DETAIL.search(detail)
        and (
            _SAFE_VALIDATION_DETAIL.fullmatch(detail)
            or _SAFE_RESULT_DETAIL.fullmatch(detail)
            or detail == "t-test is undefined for zero-variance data"
        )
    ):
        return detail
    return PUBLIC_VALIDATION_MESSAGE


_FIXED_CHOICES: dict[str, dict[str, Any]] = {
    "inference.adjust_p_values": {"missing_policy": "error"},
    "inference.bootstrap_interval": {"missing_policy": "error"},
    "inference.factorial_anova": {"missing_policy": "error"},
    "inference.kruskal_wallis": {"missing_policy": "error"},
    "inference.mann_whitney_u": {"missing_policy": "error"},
    "inference.one_sample_t": {
        "alternative": "two-sided",
        "missing_policy": "error",
    },
    "inference.one_way_anova": {"missing_policy": "error"},
    "inference.paired_t": {
        "alternative": "two-sided",
        "pairing": "ordinal",
        "missing_policy": "error",
    },
    "inference.permutation_test": {"missing_policy": "error"},
    "inference.repeated_measures_anova": {"missing_policy": "error"},
    "inference.welch_t": {
        "alternative": "two-sided",
        "equal_var": False,
        "missing_policy": "error",
    },
    "inference.wilcoxon_signed_rank": {"missing_policy": "error"},
    "models.linear_mixed_effects": {"missing_policy": "error"},
    "models.multiple_ols": {"missing_policy": "error"},
    "models.robust_linear": {"missing_policy": "error"},
    "models.simple_ols": {"intercept": True, "missing_policy": "error"},
    "quality.individuals_capability": {
        "subgroup_size": 1,
        "missing_policy": "error",
    },
    "quality.individuals_limits": {"missing_policy": "error"},
    "quality.process_capability": {"missing_policy": "error"},
    "doe.fit_quadratic_response_surface": {
        "intercept": True,
        "quadratic_terms": True,
        "missing_policy": "error",
    },
    "doe.generate_design": {"randomized": False},
}


def _package_version(name: str) -> str:
    try:
        return package_version(name)
    except PackageNotFoundError:  # pragma: no cover - source-only development fallback
        return "unknown"


def _parquet_bytes(frame: pd.DataFrame | pa.Table) -> bytes:
    table = (
        pa.Table.from_pandas(frame, preserve_index=False)
        if isinstance(frame, pd.DataFrame)
        else frame
    )
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink, compression="zstd")
    return sink.getvalue().to_pybytes()


def _json_safe_value(value: Any) -> Any:
    if hasattr(value, "item"):
        return value.item()
    return value


class RunService:
    """Single service owner for REST and MCP execution/history operations."""

    def __init__(
        self,
        metadata: MetadataStore,
        artifacts: ArtifactStore,
        analytics: AnalyticsStore,
        *,
        application_version: str,
        source_revision: str,
        image_digest: str,
        datasets: DatasetService | None = None,
        coordination: MutationGate | None = None,
        max_columnar_rows: int = 5_000_000,
    ) -> None:
        self.metadata = metadata
        self.artifacts = artifacts
        self.analytics = analytics
        self.application_version = application_version
        self.source_revision = source_revision
        self.image_digest = image_digest
        self.datasets = datasets
        self.coordination = coordination or MutationGate(timeout_seconds=30)
        self.max_columnar_rows = max_columnar_rows

    def _max_inline_items(self) -> int | None:
        if self.datasets is None:
            return None
        configured = int(self.datasets.settings.max_vector_items)
        return configured if configured != MAX_VECTOR_ITEMS else None

    def normalize(
        self,
        *,
        workspace_id: str,
        tool_id: str,
        inputs: Mapping[str, Any],
        dataset_version_id: str | None = None,
        dataset_bound: set[str] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
        if tool_id not in TOOL_HANDLERS:
            raise KeyError(f"unknown tool: {tool_id}")
        if self.metadata.get_workspace(workspace_id) is None:
            raise KeyError("workspace does not exist")
        supplied = dict(inputs)
        validate_tool_request(
            tool_id,
            supplied,
            is_columnar=dataset_version_id is not None,
            max_columnar_rows=self.max_columnar_rows,
            max_inline_items=self._max_inline_items(),
        )
        signature = inspect.signature(TOOL_HANDLERS[tool_id])
        effective = dict(supplied)
        for name, parameter in signature.parameters.items():
            if (
                name not in effective
                and parameter.default is not inspect.Parameter.empty
                and parameter.default is not None
            ):
                effective[name] = parameter.default
        origins = set(dataset_bound or ())
        parameter_rows: list[dict[str, Any]] = []
        parameter_summary: dict[str, Any] = {}
        for name, value in effective.items():
            if isinstance(
                value, (list, tuple, dict, np.ndarray, pa.Array, pa.ChunkedArray)
            ):
                if name in origins:
                    bound_value = {
                        "dataset_version_id": dataset_version_id,
                        "item_count": self._value_row_count(value),
                    }
                    parameter_rows.append(
                        {
                            "name": name,
                            "value": bound_value,
                            "source": "dataset_bound",
                            "explanation": "resolved from immutable dataset column bindings",
                        }
                    )
                    parameter_summary[name] = {
                        "value": bound_value,
                        "source": "dataset_bound",
                    }
                continue
            source = (
                "dataset_bound"
                if name in origins
                else "selected"
                if name in supplied
                else "defaulted"
            )
            normalized_value = _json_safe_value(value)
            parameter_rows.append(
                {
                    "name": name,
                    "value": normalized_value,
                    "source": source,
                    **({"original_value": supplied[name]} if name in supplied else {}),
                    "explanation": f"{source} by durable request normalization",
                }
            )
            parameter_summary[name] = {
                "value": normalized_value,
                "source": source,
            }

        if (
            effective.get("target") is None
            and {
                "lower_specification",
                "upper_specification",
            }
            <= effective.keys()
        ):
            effective["target"] = (
                float(effective["lower_specification"])
                + float(effective["upper_specification"])
            ) / 2.0
            for row in parameter_rows:
                if row["name"] == "target":
                    row["value"] = effective["target"]
                    row["source"] = "derived"
                    row["explanation"] = "midpoint of specification limits"
            parameter_summary["target"] = {
                "value": effective["target"],
                "source": "derived",
            }

        fixed = dict(_FIXED_CHOICES.get(tool_id, {}))
        for name, value in fixed.items():
            parameter_rows.append(
                {
                    "name": name,
                    "value": value,
                    "source": "method_fixed",
                    "explanation": "fixed by characterized kernel contract",
                }
            )
            parameter_summary[name] = {"value": value, "source": "method_fixed"}
        normalized = {
            "schema_version": "1.0",
            "workspace_id": workspace_id,
            "dataset_version_id": dataset_version_id,
            "tool_id": tool_id,
            "tool_version": "1.0.0",
            "inputs": effective,
            "fixed_choices": fixed,
        }
        return normalized, parameter_rows, parameter_summary

    def validate(
        self,
        request: Mapping[str, Any],
    ) -> dict[str, Any]:
        self._validate_request_envelope(request)
        (
            workspace_id,
            tool_id,
            inputs,
            dataset_version_id,
            dataset_bound,
        ) = self._request_parts(request)
        normalized, _, summary = self.normalize(
            workspace_id=workspace_id,
            tool_id=tool_id,
            inputs=inputs,
            dataset_version_id=dataset_version_id,
            dataset_bound=dataset_bound,
        )
        response_normalized = (
            {
                **self._request_receipt(
                    request,
                    normalized=normalized,
                    workspace_id=workspace_id,
                    tool_id=tool_id,
                    dataset_version_id=dataset_version_id,
                ),
                "fixed_choices": normalized["fixed_choices"],
            }
            if dataset_version_id is not None
            else normalized
        )
        return {
            "valid": True,
            "normalized_request": response_normalized,
            "parameters": summary,
        }

    def _request_parts(
        self, request: Mapping[str, Any]
    ) -> tuple[str, str, dict[str, Any], str | None, set[str]]:
        tool_id = request.get("tool_id")
        if not isinstance(tool_id, str):
            raise ValueError("tool_id is required")
        if tool_id not in TOOL_HANDLERS:
            raise KeyError(f"unknown tool: {tool_id}")
        workspace_id = request.get("workspace_id", "ws_default")
        if not isinstance(workspace_id, str):
            raise ValueError("workspace_id must be a string")
        if self.metadata.get_workspace(workspace_id) is None:
            raise KeyError("workspace does not exist")
        dataset_version_id = request.get("dataset_version_id")
        if dataset_version_id is not None and not isinstance(dataset_version_id, str):
            raise ValueError("dataset_version_id must be a string")
        if dataset_version_id is not None:
            dataset = self.metadata.get_dataset_version(dataset_version_id)
            if dataset is None:
                raise KeyError("dataset version does not exist")
            if dataset["workspace_id"] != workspace_id:
                raise ValueError(
                    "dataset version ownership does not match run workspace"
                )
        inputs = request.get("inputs")
        dataset_bound: set[str] = set()
        if inputs is None and dataset_version_id is not None:
            variables = request.get("variables")
            if not isinstance(variables, dict) or not variables:
                raise ValueError(
                    "variables must be a non-empty object for a dataset run"
                )
            if self.datasets is None:
                raise RuntimeError("dataset service is unavailable")
            inputs = self.datasets.resolve_variables_columnar(
                dataset_version_id, variables, tool_id=tool_id
            )
            if (
                tool_id == "models.logistic_regression"
                and "X" in inputs
                and "x" not in inputs
            ):
                inputs["x"] = inputs.pop("X")
            if (
                tool_id == "multivariate.distance_clustering"
                and "matrix" in inputs
                and "distance_matrix" not in inputs
            ):
                inputs["distance_matrix"] = inputs.pop("matrix")
            if tool_id == "ranking.classification_metrics":
                if "y_true" in inputs and "labels" not in inputs:
                    inputs["labels"] = inputs.pop("y_true")
                if "y_score" in inputs and "scores" not in inputs:
                    inputs["scores"] = inputs.pop("y_score")
            if (
                tool_id == "ranking.pareto_front"
                and "objectives" in inputs
                and isinstance(inputs["objectives"], dict)
            ):
                columnar_rows = inputs.pop("objectives")
                if "rows" not in inputs:
                    inputs["rows"] = columnar_rows
            if (
                tool_id == "descriptive.state_occupancy"
                and "columns" in inputs
                and isinstance(inputs["columns"], Mapping)
            ):
                column_bundle = inputs.pop("columns")
                for col_key, col_val in column_bundle.items():
                    if (
                        col_key.startswith("event_indicators.")
                        and col_key.count(".") == 1
                        and len(col_key) > len("event_indicators.")
                    ):
                        event_name = col_key.split(".", 1)[1]
                        existing_ind = inputs.get("event_indicators")
                        if existing_ind is None:
                            existing_ind = {}
                            inputs["event_indicators"] = existing_ind
                        elif not isinstance(existing_ind, dict):
                            raise ValueError(
                                "event_indicators binding must be a mapping"
                            )
                        if event_name in existing_ind:
                            raise ValueError(
                                f"duplicate column binding for event_indicators.{event_name}"
                            )
                        existing_ind[event_name] = col_val
                    elif col_key in _STATE_OCCUPANCY_COLUMN_FIELDS:
                        if col_key in inputs:
                            raise ValueError(f"duplicate column binding for {col_key}")
                        inputs[col_key] = col_val
                    else:
                        raise ValueError(
                            f"unknown state_occupancy column binding: {col_key}"
                        )
            dataset_bound = set(inputs)
            parameters = request.get("parameters", {})
            if not isinstance(parameters, dict):
                raise ValueError("parameters must be an object")
            fixed = _FIXED_CHOICES.get(tool_id, {})
            signature = inspect.signature(TOOL_HANDLERS[tool_id])
            for name, value in parameters.items():
                if name in fixed:
                    if value != fixed[name]:
                        raise ValueError(f"{name} is fixed by the kernel contract")
                    continue
                if name not in signature.parameters:
                    raise ValueError(f"unknown parameter: {name}")
                if name in dataset_bound and value is None:
                    continue
                if (
                    tool_id == "descriptive.state_occupancy"
                    and name in _STATE_OCCUPANCY_VECTOR_ROLES
                    and value is not None
                ):
                    raise ValueError(
                        f"observation vector '{name}' must be bound via variables, not inline parameters"
                    )
                inputs[name] = value
            if (
                tool_id == "ranking.pareto_front"
                and "rows" in inputs
                and isinstance(inputs["rows"], dict)
                and "objectives" not in inputs
            ):
                inputs["objectives"] = [
                    {"key": key, "direction": "max", "weight": 1.0}
                    for key in inputs["rows"].keys()
                ]
            if "feature_names" not in inputs:
                if tool_id == "multivariate.pca" and "matrix" in variables:
                    inputs["feature_names"] = self.datasets.column_display_names(
                        dataset_version_id,
                        [str(item) for item in variables["matrix"]],
                    )
                elif tool_id == "models.logistic_regression":
                    x_cols = variables.get("x") or variables.get("X")
                    if isinstance(x_cols, list) and x_cols:
                        inputs["feature_names"] = self.datasets.column_display_names(
                            dataset_version_id,
                            [str(item) for item in x_cols],
                        )
            if (
                tool_id == "ranking.classification_metrics"
                and "score_label" not in inputs
                and "comparison_series" in inputs
            ):
                score_cols = variables.get("scores") or variables.get("y_score")
                if isinstance(score_cols, list) and len(score_cols) == 1:
                    names = self.datasets.column_display_names(
                        dataset_version_id,
                        [str(score_cols[0])],
                    )
                    if names:
                        inputs["score_label"] = names[0]
        if not isinstance(inputs, dict):
            raise ValueError("inputs must be an object")
        return workspace_id, tool_id, dict(inputs), dataset_version_id, dataset_bound

    @staticmethod
    def _request_receipt(
        request: Mapping[str, Any],
        *,
        normalized: Mapping[str, Any],
        workspace_id: str,
        tool_id: str,
        dataset_version_id: str | None,
    ) -> dict[str, Any]:
        if dataset_version_id is None:
            return dict(normalized)
        variables = request.get("variables")
        parameters = request.get("parameters", {})
        if not isinstance(variables, dict) or not isinstance(parameters, dict):
            raise ValueError("dataset request authority is incomplete")
        return {
            "schema_version": "1.0",
            "workspace_id": workspace_id,
            "dataset_version_id": dataset_version_id,
            "tool_id": tool_id,
            "tool_version": normalized["tool_version"],
            "variables": dict(variables),
            "parameters": dict(parameters),
        }

    @staticmethod
    def _validate_request_envelope(request: Mapping[str, Any]) -> None:
        if set(request) - _RUN_REQUEST_FIELDS:
            raise ValueError("unknown run request field")
        if request.get("schema_version", "1.0") != "1.0":
            raise ValueError("unsupported run request schema version")
        if (
            request.get("inputs") is not None
            and request.get("dataset_version_id") is not None
        ):
            raise RunAuthorityConflict(
                "inputs and dataset_version_id are mutually exclusive"
            )

    def _reject_admission(
        self,
        request: Mapping[str, Any],
        *,
        original_bytes: bytes,
        actor: str,
    ) -> dict[str, Any]:
        requested_workspace = request.get("workspace_id", DEFAULT_WORKSPACE_ID)
        workspace_id = (
            requested_workspace
            if isinstance(requested_workspace, str)
            and self.metadata.get_workspace(requested_workspace) is not None
            else DEFAULT_WORKSPACE_ID
        )
        requested_tool = request.get("tool_id")
        tool_id = (
            requested_tool
            if isinstance(requested_tool, str) and 1 <= len(requested_tool) <= 200
            else "invalid.request"
        )
        run_id = new_id("run")
        request_hash = hashlib.sha256(original_bytes).hexdigest()
        original = self.artifacts.put_bytes(
            original_bytes, kind="request_original", media_type="application/json"
        )
        error = {
            "schema_version": "1.0",
            "run_id": run_id,
            "workspace_id": workspace_id,
            "status": "rejected",
            "deployment": {
                "source_revision": self.source_revision,
                "image_digest": self.image_digest,
            },
            "error": {
                "code": "validation_error",
                "message": PUBLIC_VALIDATION_MESSAGE,
            },
            "provenance": {
                "runtime": {
                    "source_revision": self.source_revision,
                    "image_digest": self.image_digest,
                }
            },
        }
        error_receipt = self.artifacts.put_json(error, kind="error")
        self.metadata.create_rejected_run(
            run_id=run_id,
            workspace_id=workspace_id,
            tool_id=tool_id,
            tool_version="1.0.0",
            request_hash=request_hash,
            actor=actor,
            source_revision=self.source_revision,
            image_digest=self.image_digest,
            original_artifact=original.as_record(
                workspace_id=workspace_id, run_id=run_id
            ),
            error_artifact=error_receipt.as_record(
                workspace_id=workspace_id, run_id=run_id
            ),
        )
        return error

    def execute_legacy(
        self,
        *,
        tool_id: str,
        inputs: Mapping[str, Any],
        original_bytes: bytes,
        actor: str = "rest",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        return self.execute(
            {
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "tool_id": tool_id,
                "inputs": dict(inputs),
            },
            original_bytes=original_bytes,
            actor=actor,
            idempotency_key=idempotency_key,
            legacy=True,
        )

    def execute(self, request: Mapping[str, Any], **kwargs: Any) -> dict[str, Any]:
        with self.coordination.mutation():
            return self._execute(request, **kwargs)

    def _execute(
        self,
        request: Mapping[str, Any],
        *,
        original_bytes: bytes | None = None,
        actor: str = "rest",
        idempotency_key: str | None = None,
        rerun_of_run_id: str | None = None,
        legacy: bool = False,
    ) -> dict[str, Any]:
        raw = (
            original_bytes
            if original_bytes is not None
            else canonical_json(request).encode()
        )
        try:
            self._validate_request_envelope(request)
            run_title = normalize_run_title(request.get("title"))
            run_notes = normalize_run_notes(request.get("notes"))
            (
                workspace_id,
                tool_id,
                inputs,
                dataset_version_id,
                dataset_bound,
            ) = self._request_parts(request)
        except RunAuthorityConflict:
            raise
        except (KeyError, OverflowError, TypeError, ValueError):
            return self._reject_admission(request, original_bytes=raw, actor=actor)
        canonical_request = {
            "schema_version": "1.0",
            "workspace_id": workspace_id,
            "dataset_version_id": dataset_version_id,
            "tool_id": tool_id,
            "rerun_of_run_id": rerun_of_run_id,
        }
        if dataset_bound:
            canonical_request.update(
                {
                    "variables": dict(request["variables"]),
                    "parameters": dict(request.get("parameters", {})),
                }
            )
        else:
            canonical_request["inputs"] = inputs
        request_hash = hashlib.sha256(
            canonical_json(canonical_request).encode()
        ).hexdigest()
        if idempotency_key:
            if not 1 <= len(idempotency_key) <= 200:
                raise ValueError("Idempotency-Key must contain 1-200 characters")
            disposition, run = self.metadata.create_idempotent_run(
                scope=f"runs:{workspace_id}",
                key=idempotency_key,
                workspace_id=workspace_id,
                tool_id=tool_id,
                tool_version="1.0.0",
                request_hash=request_hash,
                actor=actor,
                dataset_version_id=dataset_version_id,
                rerun_of_run_id=rerun_of_run_id,
                title=run_title,
                notes=run_notes,
            )
            if disposition == "conflict":
                raise IdempotencyConflict(
                    "idempotency key reused with different request"
                )
            if disposition == "replay":
                return self.get(str(run["run_id"]), legacy=legacy)
        else:
            run = self.metadata.create_run(
                workspace_id=workspace_id,
                tool_id=tool_id,
                tool_version="1.0.0",
                request_hash=request_hash,
                actor=actor,
                dataset_version_id=dataset_version_id,
                rerun_of_run_id=rerun_of_run_id,
                title=run_title,
                notes=run_notes,
            )
        run_id = str(run["run_id"])
        original = self.artifacts.put_bytes(
            raw, kind="request_original", media_type="application/json"
        )
        self.metadata.register_artifact(
            original.as_record(workspace_id=workspace_id, run_id=run_id)
        )
        current_status = "accepted"
        try:
            run = self.metadata.transition_run(
                run_id,
                "accepted",
                "validating",
                actor=actor,
                updates={
                    "original_request_artifact_id": original.artifact_id,
                    "original_request_hash": original.sha256,
                    "source_revision": self.source_revision,
                    "image_digest": self.image_digest,
                },
            )
            current_status = "validating"
            normalized, parameter_rows, parameter_summary = self.normalize(
                workspace_id=workspace_id,
                tool_id=tool_id,
                inputs=inputs,
                dataset_version_id=dataset_version_id,
                dataset_bound=dataset_bound,
            )
            persisted_normalized = (
                {
                    **self._request_receipt(
                        request,
                        normalized=normalized,
                        workspace_id=workspace_id,
                        tool_id=tool_id,
                        dataset_version_id=dataset_version_id,
                    ),
                    "fixed_choices": normalized["fixed_choices"],
                }
                if dataset_version_id is not None
                else normalized
            )
            normalized_artifact = self.artifacts.put_json(
                persisted_normalized, kind="request_normalized"
            )
            self.metadata.register_artifact(
                normalized_artifact.as_record(workspace_id=workspace_id, run_id=run_id)
            )
            self.metadata.record_run_parameters(run_id, parameter_rows)
            provenance = self._provenance(tool_id)
            run = self.metadata.transition_run(
                run_id,
                "validating",
                "prepared",
                actor=actor,
                updates={
                    "normalized_request_artifact_id": normalized_artifact.artifact_id,
                    "normalized_request_hash": normalized_artifact.sha256,
                    "kernel_module": provenance["kernel"]["module"],
                    "kernel_callable": provenance["kernel"]["callable"],
                    "kernel_version": provenance["kernel"]["version"],
                    "engine_package": provenance["engine"]["package"],
                    "engine_version": provenance["engine"]["version"],
                    "engine_method": provenance["engine"]["method"],
                    "source_revision": provenance["runtime"]["source_revision"],
                    "image_digest": provenance["runtime"]["image_digest"],
                    "python_version": provenance["runtime"]["python"],
                    "numpy_version": provenance["runtime"]["numpy"],
                },
            )
            current_status = "prepared"
            input_artifacts = self._materialize_inputs(
                run_id=run_id,
                workspace_id=workspace_id,
                inputs=normalized["inputs"],
                dataset_version_id=dataset_version_id,
            )
            run = self.metadata.transition_run(
                run_id, "prepared", "running", actor=actor
            )
            current_status = "running"
            result = execute_tool(
                tool_id,
                normalized["inputs"],
                is_columnar=dataset_version_id is not None,
                max_columnar_rows=self.max_columnar_rows,
                max_inline_items=self._max_inline_items(),
            )
            run = self.metadata.transition_run(
                run_id, "running", "materializing", actor=actor
            )
            current_status = "materializing"
            output_records, output_artifacts = self._materialize_outputs(
                run_id=run_id,
                workspace_id=workspace_id,
                result=result,
            )
            rows_total = self._population_count(normalized["inputs"])
            rows_used = rows_total
            rows_excluded = 0
            exclusion_reasons_summary: dict[str, Any] = {}
            if tool_id == "descriptive.state_occupancy" and isinstance(
                result.get("reconciliation"), Mapping
            ):
                rec = result["reconciliation"]
                rows_total = int(rec.get("selected_unique_count", rows_total))
                rows_used = int(rec.get("eligible_count", rows_total))
                rows_excluded = int(rec.get("excluded_count", 0))
                exclusion_reasons_summary = dict(rec.get("excluded_by_reason", {}))
            completed_at = utc_now()
            request_receipt = self._request_receipt(
                request,
                normalized=normalized,
                workspace_id=workspace_id,
                tool_id=tool_id,
                dataset_version_id=dataset_version_id,
            )
            envelope = {
                "api_version": "v1",
                "schema_version": "1.0",
                "run_id": run_id,
                "workspace_id": workspace_id,
                "dataset_version_id": dataset_version_id,
                "rerun_of_run_id": rerun_of_run_id,
                "status": "completed",
                "deployment": {
                    "source_revision": self.source_revision,
                    "image_digest": self.image_digest,
                },
                "tool": {"id": tool_id, "version": "1.0.0"},
                "tool_id": tool_id,
                "tool_version": "1.0.0",
                "dataset": (
                    {"dataset_version_id": dataset_version_id}
                    if dataset_version_id
                    else None
                ),
                "request": request_receipt,
                "parameters": parameter_summary,
                "population": {
                    "rows_total": rows_total,
                    "rows_used": rows_used,
                    "rows_excluded": rows_excluded,
                    "exclusion_reasons": exclusion_reasons_summary,
                },
                "result": result,
                "diagnostics": list(result.get("diagnostics", [])),
                "warnings": list(result.get("warnings", [])),
                "provenance": provenance,
                "outputs": output_records,
                "artifacts": [
                    asdict(original),
                    asdict(normalized_artifact),
                    *[asdict(item) for item in input_artifacts],
                    *[asdict(item) for item in output_artifacts],
                ],
                "started_at": run["started_at"],
                "completed_at": completed_at,
            }
            result_artifact = self.artifacts.put_result_envelope(envelope)
            self.metadata.register_artifact(
                result_artifact.as_record(workspace_id=workspace_id, run_id=run_id)
            )
            finalized = self.metadata.finalize_run(
                run_id,
                expected_revision=int(run["revision"]),
                result_artifact_id=result_artifact.artifact_id,
                result_hash=result_artifact.sha256,
                artifact_verifier=self.artifacts.verify,
                relation_verifier=lambda receipt: bool(
                    self.analytics.verify_relation(
                        str(receipt["duckdb_relation_key"]),
                        expected_rows=int(receipt["item_count"]),
                    )["ok"]
                ),
                actor=actor,
                updates={
                    "compact_summary_json": compact_summary_payload(result),
                    "completed_at": completed_at,
                    "rows_total": rows_total,
                    "rows_used": rows_used,
                    "rows_excluded": rows_excluded,
                    "warning_count": len(envelope["warnings"]),
                },
            )
            return {
                **envelope,
                "title": finalized.get("title"),
                "notes": finalized.get("notes"),
                "figure_settings": parse_figure_settings_json(
                    finalized.get("figure_settings_json")
                ),
                "revision": int(finalized.get("revision") or 1),
                "storage_receipt": {
                    "artifact_id": result_artifact.artifact_id,
                    "sha256": result_artifact.sha256,
                    "size_bytes": result_artifact.size_bytes,
                },
            }
        except (KeyError, OverflowError, TypeError, ValueError) as exc:
            if isinstance(exc, IdempotencyConflict):
                raise
            if current_status in {"accepted", "validating", "prepared", "running"}:
                return self._record_error(
                    run_id,
                    workspace_id,
                    current_status,
                    exc,
                    actor=actor,
                    terminal_status="rejected",
                )
            return self._record_error(
                run_id,
                workspace_id,
                current_status,
                exc,
                actor=actor,
                terminal_status="failed",
            )
        except Exception as exc:
            return self._record_error(
                run_id,
                workspace_id,
                current_status,
                exc,
                actor=actor,
                terminal_status="failed",
            )

    def _record_error(
        self,
        run_id: str,
        workspace_id: str,
        current_status: str,
        exc: Exception,
        *,
        actor: str,
        terminal_status: str,
    ) -> dict[str, Any]:
        code = (
            "validation_error" if terminal_status == "rejected" else "execution_error"
        )
        public_message = (
            _public_validation_detail(exc)
            if terminal_status == "rejected"
            else PUBLIC_EXECUTION_MESSAGE
        )
        error = {
            "schema_version": "1.0",
            "run_id": run_id,
            "workspace_id": workspace_id,
            "status": terminal_status,
            "deployment": {
                "source_revision": self.source_revision,
                "image_digest": self.image_digest,
            },
            "error": {"code": code, "message": public_message},
            "provenance": {
                "runtime": {
                    "source_revision": self.source_revision,
                    "image_digest": self.image_digest,
                }
            },
        }
        receipt = self.artifacts.put_json(error, kind="error")
        self.metadata.register_artifact(
            receipt.as_record(workspace_id=workspace_id, run_id=run_id)
        )
        try:
            self.metadata.transition_run(
                run_id,
                current_status,
                terminal_status,
                actor=actor,
                updates={
                    "error_artifact_id": receipt.artifact_id,
                    "error_hash": receipt.sha256,
                    "error_count": 1,
                },
            )
        except ValueError:
            # A conditional terminal winner is authoritative.
            persisted = self.metadata.get_run(run_id)
            if persisted is None or persisted["status"] not in {
                "completed",
                "rejected",
                "failed",
                "recovery_required",
            }:
                raise
            return self.get(run_id)
        return error

    def _materialize_inputs(
        self,
        *,
        run_id: str,
        workspace_id: str,
        inputs: Mapping[str, Any],
        dataset_version_id: str | None = None,
    ) -> list[ArtifactReceipt]:
        receipts: list[ArtifactReceipt] = []
        for role, value in inputs.items():
            if isinstance(value, (pa.Array, pa.ChunkedArray)):
                if dataset_version_id is not None and len(value) > 10_000:
                    continue
                item_count = len(value)
                if pa.types.is_list(value.type) or pa.types.is_large_list(value.type):
                    stored_values: Any = [
                        canonical_json(item)
                        if isinstance(item, (dict, list, tuple))
                        else item
                        for item in value.to_pylist()
                    ]
                else:
                    stored_values = value
            elif isinstance(value, np.ndarray):
                if value.ndim != 1 or (
                    dataset_version_id is not None and value.shape[0] > 10_000
                ):
                    continue
                stored_values = pa.array(value)
                item_count = int(value.shape[0])
            elif isinstance(value, (list, tuple)):
                if dataset_version_id is not None and len(value) > 10_000:
                    continue
                stored_values = [
                    canonical_json(item)
                    if isinstance(item, (dict, list, tuple))
                    else item
                    for item in value
                ]
                item_count = len(value)
            else:
                continue
            value_col = (
                stored_values
                if isinstance(stored_values, (pa.Array, pa.ChunkedArray))
                else pa.array(stored_values)
            )
            row_locators = [f"{run_id}:{role}:{index}" for index in range(item_count)]
            input_table = pa.table(
                {
                    "run_id": [run_id] * item_count,
                    "role": [role] * item_count,
                    "ordinal": list(range(item_count)),
                    "row_locator": row_locators,
                    "value": value_col,
                }
            )
            normalized_table = self.analytics.normalize_arrow_for_parquet(input_table)
            parquet = self.artifacts.put_bytes(
                _parquet_bytes(normalized_table),
                kind="table",
                media_type="application/vnd.apache.parquet",
            )
            self.metadata.register_artifact(
                parquet.as_record(workspace_id=workspace_id, run_id=run_id)
            )
            relation = self.analytics.materialize_run_input(
                run_id=run_id,
                role=role,
                values=stored_values,
                row_locators=row_locators,
                source_dataset_version_id=dataset_version_id,
                parquet_sha256=parquet.sha256,
            )
            relation_receipt = self.analytics.verify_relation(
                relation, expected_rows=item_count
            )
            if not relation_receipt["ok"]:
                raise RuntimeError("run input relation registration failed")
            self.metadata.record_run_input(
                {
                    "run_id": run_id,
                    "logical_role": role,
                    "source_type": "dataset" if dataset_version_id else "inline",
                    "dataset_version_id": dataset_version_id,
                    "duckdb_relation_key": relation,
                    "duckdb_column_key": "value",
                    "row_locator_artifact_id": parquet.artifact_id,
                    "item_count": item_count,
                    "content_fingerprint": relation_receipt["content_fingerprint"],
                    "schema_fingerprint": relation_receipt["schema_fingerprint"],
                    "row_locator_sha256": parquet.sha256,
                }
            )
            receipts.append(parquet)
        return receipts

    def _output_frame(
        self, name: str, value: list[Any], result: Mapping[str, Any]
    ) -> pd.DataFrame:
        if name == "matrix" and value and isinstance(value[0], list):
            names = list(result.get("factor_names", []))
            frame = pd.DataFrame(value, columns=names or None)
            frame.insert(0, "ordinal", range(len(frame)))
            return frame
        if value and isinstance(value[0], Mapping):
            records = [
                {
                    key: canonical_json(item)
                    if isinstance(item, (Mapping, list, tuple))
                    else _json_safe_value(item)
                    for key, item in record.items()
                }
                for record in value
            ]
            frame = pd.DataFrame.from_records(records)
            for column in frame.columns:
                if frame[column].dtype == object and bool(frame[column].isna().all()):
                    frame[column] = pd.Series([None] * len(frame), dtype="string")
            frame.insert(0, "ordinal", range(len(frame)))
            return frame
        if value and isinstance(value[0], (list, tuple)):
            return pd.DataFrame(
                {
                    "ordinal": range(len(value)),
                    "value_json": [canonical_json(item) for item in value],
                }
            )
        if not value:
            return pd.DataFrame(
                {
                    "ordinal": pd.Series([], dtype="int64"),
                    name: pd.Series([], dtype="string"),
                }
            )
        return pd.DataFrame({"ordinal": range(len(value)), name: value})

    def _materialize_outputs(
        self,
        *,
        run_id: str,
        workspace_id: str,
        result: Mapping[str, Any],
    ) -> tuple[list[dict[str, Any]], list[ArtifactReceipt]]:
        records: list[dict[str, Any]] = []
        receipts: list[ArtifactReceipt] = []
        for name, raw_value in result.items():
            value = list(raw_value) if isinstance(raw_value, tuple) else raw_value
            if isinstance(value, list):
                frame = self._output_frame(name, value, result)
                parquet = self.artifacts.put_bytes(
                    _parquet_bytes(frame),
                    kind="table",
                    media_type="application/vnd.apache.parquet",
                )
                self.metadata.register_artifact(
                    parquet.as_record(workspace_id=workspace_id, run_id=run_id)
                )
                relation = self.analytics.materialize_run_output(
                    run_id=run_id,
                    name=name,
                    output_type="table"
                    if value and isinstance(value[0], (list, dict))
                    else "vector",
                    frame=frame,
                    parquet_sha256=parquet.sha256,
                )
                record = {
                    "name": name,
                    "type": "table"
                    if value and isinstance(value[0], (list, dict))
                    else "vector",
                    "relation": relation,
                    "artifact_id": parquet.artifact_id,
                    "sha256": parquet.sha256,
                    "item_count": len(value),
                    "schema": {
                        column: str(dtype) for column, dtype in frame.dtypes.items()
                    },
                }
                relation_receipt = self.analytics.verify_relation(
                    relation, expected_rows=len(value)
                )
                if not relation_receipt["ok"]:
                    raise RuntimeError("run output relation registration failed")
                self.metadata.record_run_output(
                    {
                        "run_id": run_id,
                        "output_name": name,
                        "output_type": record["type"],
                        "duckdb_relation_key": relation,
                        "artifact_id": parquet.artifact_id,
                        "sha256": parquet.sha256,
                        "media_type": parquet.media_type,
                        "item_count": len(value),
                        "schema": record["schema"],
                        "schema_fingerprint": relation_receipt["schema_fingerprint"],
                        "content_fingerprint": relation_receipt["content_fingerprint"],
                    }
                )
                receipts.append(parquet)
            else:
                record = {
                    "name": name,
                    "type": "json" if isinstance(value, dict) else "scalar",
                    "relation": None,
                    "artifact_id": None,
                    "sha256": None,
                    "item_count": 1,
                    "schema": {"value": type(value).__name__},
                }
                self.metadata.record_run_output(
                    {
                        "run_id": run_id,
                        "output_name": name,
                        "output_type": record["type"],
                        "item_count": 1,
                        "schema": record["schema"],
                    }
                )
            records.append(record)
        if not receipts:
            summary_row = [
                {
                    k: canonical_json(v)
                    if isinstance(v, (Mapping, list, tuple))
                    else _json_safe_value(v)
                    for k, v in result.items()
                }
            ]
            frame = pd.DataFrame.from_records(summary_row)
            frame.insert(0, "ordinal", range(len(frame)))
            parquet = self.artifacts.put_bytes(
                _parquet_bytes(frame),
                kind="table",
                media_type="application/vnd.apache.parquet",
            )
            self.metadata.register_artifact(
                parquet.as_record(workspace_id=workspace_id, run_id=run_id)
            )
            relation = self.analytics.materialize_run_output(
                run_id=run_id,
                name="summary",
                output_type="table",
                frame=frame,
                parquet_sha256=parquet.sha256,
            )
            record = {
                "name": "summary",
                "type": "table",
                "relation": relation,
                "artifact_id": parquet.artifact_id,
                "sha256": parquet.sha256,
                "item_count": 1,
                "schema": {
                    column: str(dtype) for column, dtype in frame.dtypes.items()
                },
            }
            relation_receipt = self.analytics.verify_relation(relation, expected_rows=1)
            if not relation_receipt["ok"]:
                raise RuntimeError("run output relation registration failed")
            self.metadata.record_run_output(
                {
                    "run_id": run_id,
                    "output_name": "summary",
                    "output_type": "table",
                    "duckdb_relation_key": relation,
                    "artifact_id": parquet.artifact_id,
                    "sha256": parquet.sha256,
                    "media_type": parquet.media_type,
                    "item_count": 1,
                    "schema": record["schema"],
                    "schema_fingerprint": relation_receipt["schema_fingerprint"],
                    "content_fingerprint": relation_receipt["content_fingerprint"],
                }
            )
            receipts.append(parquet)
            records.append(record)
        return records, receipts

    def _verify_completion(self, run_id: str, receipts: list[ArtifactReceipt]) -> None:
        for receipt in receipts:
            self.artifacts.verify(receipt)
        for item in self.metadata.list_run_inputs(run_id):
            status = self.analytics.verify_relation(
                item["duckdb_relation_key"], expected_rows=int(item["item_count"])
            )
            if not status["ok"]:
                raise RuntimeError("run input relation verification failed")
        for item in self.metadata.list_run_outputs(run_id):
            if item["duckdb_relation_key"]:
                status = self.analytics.verify_relation(
                    item["duckdb_relation_key"], expected_rows=int(item["item_count"])
                )
                if not status["ok"]:
                    raise RuntimeError("run output relation verification failed")

    @classmethod
    def _value_row_count(cls, value: Any) -> int:
        if isinstance(value, (pa.Array, pa.ChunkedArray)):
            return len(value)
        if isinstance(value, np.ndarray):
            return int(value.shape[0]) if value.ndim >= 1 else 1
        if isinstance(value, (list, tuple)):
            return len(value)
        if isinstance(value, Mapping):
            col_lengths = [
                cls._value_row_count(item)
                for item in value.values()
                if isinstance(
                    item, (pa.Array, pa.ChunkedArray, np.ndarray, list, tuple)
                )
            ]
            if col_lengths:
                return max(col_lengths)
            return len(value)
        return 0

    @classmethod
    def _population_count(cls, inputs: Mapping[str, Any]) -> int:
        skip_keys = {
            "objectives",
            "feature_names",
            "enrichment_fractions",
            "top_k",
            "interactions",
            "histogram_range",
            "level_order",
            "factor_a_level_order",
            "factor_b_level_order",
            "categories",
            "unknown_labels",
            "group_order",
            "contrasts",
            "sensitivity_block_sizes",
            "sensitivity_block_durations",
        }
        lengths: list[int] = []
        for key, value in inputs.items():
            if key in skip_keys:
                continue
            if isinstance(value, (list, tuple, np.ndarray, pa.Array, pa.ChunkedArray)):
                lengths.append(cls._value_row_count(value))
            elif isinstance(value, Mapping):
                for item in value.values():
                    if isinstance(
                        item, (list, tuple, np.ndarray, pa.Array, pa.ChunkedArray)
                    ):
                        lengths.append(cls._value_row_count(item))
        return max(lengths, default=0)

    def _provenance(self, tool_id: str) -> dict[str, Any]:
        handler = TOOL_HANDLERS[tool_id]
        package, method = _ENGINE_PROVENANCE[tool_id]
        return {
            "kernel": {
                "module": handler.__module__,
                "callable": handler.__name__,
                "version": "1.0.0",
            },
            "engine": {
                "package": package,
                "version": _package_version(package),
                "method": method,
            },
            "runtime": {
                "python": platform.python_version(),
                "numpy": np.__version__,
                "application": self.application_version,
                "source_revision": self.source_revision,
                "image_digest": self.image_digest,
            },
        }

    def get(self, run_id: str, *, legacy: bool = False) -> dict[str, Any]:
        run = self.metadata.get_run(run_id)
        if run is None:
            raise KeyError("run does not exist")
        if run["status"] == "recovery_required":
            return self._run_summary(run)
        artifact_id = run["result_artifact_id"] or run["error_artifact_id"]
        if not artifact_id:
            return self._run_summary(run)
        artifact = self.metadata.get_artifact(str(artifact_id))
        if artifact is None:
            raise RuntimeError("run artifact metadata is missing")
        payload = json.loads(self.artifacts.read_verified(artifact))
        if not isinstance(payload, dict):
            raise RuntimeError("run artifact envelope is malformed")
        if run["status"] == "completed":
            self._verify_completed_dataset_authority(run, payload)
        receipt_name = (
            "storage_receipt" if run["result_artifact_id"] else "error_storage_receipt"
        )
        payload[receipt_name] = {
            "artifact_id": artifact["artifact_id"],
            "sha256": artifact["sha256"],
            "size_bytes": artifact["size_bytes"],
        }
        payload["deployment"] = self._deployment_receipt(run)
        payload["title"] = run.get("title")
        payload["notes"] = run.get("notes")
        payload["figure_settings"] = parse_figure_settings_json(
            run.get("figure_settings_json")
        )
        payload["revision"] = int(run.get("revision") or 1)
        return payload

    def update_metadata(
        self,
        run_id: str,
        *,
        title: Any = _UNSET,
        notes: Any = _UNSET,
        figure_settings: Any = _UNSET,
        figure_settings_patch: Any = _UNSET,
        expected_revision: int | None = None,
        actor: str = "rest",
    ) -> dict[str, Any]:
        with self.coordination.mutation():
            self.metadata.update_run_metadata(
                run_id,
                title=title,
                notes=notes,
                figure_settings=figure_settings,
                figure_settings_patch=figure_settings_patch,
                expected_revision=expected_revision,
                actor=actor,
            )
            return self.get(run_id)

    @staticmethod
    def _verify_completed_dataset_authority(
        run: Mapping[str, Any], payload: Mapping[str, Any]
    ) -> None:
        if "dataset_version_id" not in payload or "dataset" not in payload:
            raise RuntimeError("run artifact dataset authority is incomplete")
        request = payload.get("request")
        if not isinstance(request, dict) or "dataset_version_id" not in request:
            raise RuntimeError("run request dataset authority is incomplete")
        recorded = run["dataset_version_id"]
        top_level = payload["dataset_version_id"]
        nested = payload["dataset"]
        requested = request["dataset_version_id"]
        if recorded is None:
            if top_level is not None or nested is not None or requested is not None:
                raise RuntimeError("inline run dataset authority is contradictory")
            return
        if (
            top_level != recorded
            or not isinstance(nested, dict)
            or nested.get("dataset_version_id") != recorded
            or requested != recorded
        ):
            raise RuntimeError("dataset run authority is contradictory")

    @staticmethod
    def _deployment_receipt(
        run: Mapping[str, Any],
    ) -> dict[str, str] | None:
        source_revision = run["source_revision"]
        image_digest = run["image_digest"]
        status = str(run["status"])
        if source_revision is None and image_digest is None:
            if status in {"accepted", "recovery_required"}:
                return None
            raise RuntimeError("run deployment identity is unavailable")
        if (
            not isinstance(source_revision, str)
            or not source_revision
            or not isinstance(image_digest, str)
            or not image_digest
            or status == "accepted"
        ):
            raise RuntimeError("run deployment identity is contradictory")
        return {
            "source_revision": source_revision,
            "image_digest": image_digest,
        }

    def _run_summary(self, run: Mapping[str, Any]) -> dict[str, Any]:
        summary = {
            "schema_version": "1.0",
            "run_id": run["run_id"],
            "workspace_id": run["workspace_id"],
            "dataset_version_id": run["dataset_version_id"],
            "rerun_of_run_id": run["rerun_of_run_id"],
            "tool_id": run["tool_id"],
            "tool_version": run["tool_version"],
            "status": run["status"],
            "created_at": run["created_at"],
            "started_at": run["started_at"],
            "completed_at": run["completed_at"],
            "failed_at": run["failed_at"],
            "title": run.get("title"),
            "notes": run.get("notes"),
            "revision": int(run.get("revision") or 1),
            "deployment": self._deployment_receipt(run),
        }
        if run["status"] == "recovery_required":
            code = "recorded_evidence_incomplete"
            for event in reversed(self.metadata.list_run_events(str(run["run_id"]))):
                if event["new_status"] != "recovery_required":
                    continue
                try:
                    detail = json.loads(str(event["detail_json"]))
                except json.JSONDecodeError:
                    break
                if (
                    isinstance(detail, dict)
                    and detail.get("code") in _RECOVERY_EXPLANATIONS
                ):
                    code = str(detail["code"])
                break
            summary["recovery"] = {
                "summary": "Recorded execution evidence requires operator recovery.",
                "explanation": _RECOVERY_EXPLANATIONS[code],
            }
        return summary

    def list(
        self,
        *,
        workspace_id: str | None = None,
        tool_id: str | None = None,
        status: str | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        return [
            self._run_summary(run)
            for run in self.metadata.list_runs(
                workspace_id=workspace_id,
                tool_id=tool_id,
                status=status,
                created_from=created_from,
                created_to=created_to,
                offset=offset,
                limit=limit,
            )
        ]

    def events(self, run_id: str) -> list[dict[str, Any]]:
        if self.metadata.get_run(run_id) is None:
            raise KeyError("run does not exist")
        return self.metadata.list_run_events(run_id)

    def artifacts_for_run(self, run_id: str) -> list[dict[str, Any]]:
        if self.metadata.get_run(run_id) is None:
            raise KeyError("run does not exist")
        return self.metadata.list_artifacts_for_run(run_id)

    def lineage(self, run_id: str) -> dict[str, Any]:
        run = self.metadata.get_run(run_id)
        if run is None:
            raise KeyError("run does not exist")
        children = [
            item["run_id"]
            for item in self.metadata.list_runs(offset=0, limit=500)
            if item["rerun_of_run_id"] == run_id
        ]
        return {
            "run_id": run_id,
            "rerun_of_run_id": run["rerun_of_run_id"],
            "rerun_run_ids": children,
            "dataset_version_id": run["dataset_version_id"],
        }

    def rerun(
        self,
        run_id: str,
        *,
        actor: str = "rest",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        existing = self.get(run_id)
        request = existing.get("request")
        if not isinstance(request, dict):
            raise ValueError("only prepared/completed runs can be rerun")
        dataset_version_id = existing.get("dataset_version_id")
        canonical: dict[str, Any] = {
            "schema_version": "1.0",
            "workspace_id": request["workspace_id"],
            "tool_id": request["tool_id"],
        }
        if dataset_version_id is None:
            inputs = request.get("inputs")
            if not isinstance(inputs, dict):
                raise ValueError("inline rerun request is incomplete")
            canonical["inputs"] = inputs
        else:
            variables = request.get("variables")
            parameters = request.get("parameters", {})
            if (
                request.get("dataset_version_id") != dataset_version_id
                or not isinstance(variables, dict)
                or not variables
                or not isinstance(parameters, dict)
                or request.get("inputs") is not None
            ):
                raise ValueError("dataset rerun request authority is contradictory")
            canonical.update(
                {
                    "dataset_version_id": dataset_version_id,
                    "variables": variables,
                    "parameters": parameters,
                }
            )
        return self.execute(
            canonical,
            actor=actor,
            idempotency_key=idempotency_key,
            rerun_of_run_id=run_id,
        )

    def query_input(
        self, run_id: str, name: str, *, offset: int, limit: int
    ) -> dict[str, Any]:
        item = next(
            (
                row
                for row in self.metadata.list_run_inputs(run_id)
                if row["logical_role"] == name
            ),
            None,
        )
        if item is None:
            raise KeyError("run input does not exist")
        return {
            "run_id": run_id,
            "name": name,
            "offset": offset,
            "limit": limit,
            "total": item["item_count"],
            "rows": self.analytics.query_relation(
                item["duckdb_relation_key"], offset=offset, limit=limit
            ),
        }

    def query_output(
        self, run_id: str, name: str, *, offset: int, limit: int
    ) -> dict[str, Any]:
        item = next(
            (
                row
                for row in self.metadata.list_run_outputs(run_id)
                if row["output_name"] == name
            ),
            None,
        )
        if item is None:
            raise KeyError("run output does not exist")
        if item["duckdb_relation_key"]:
            rows = self.analytics.query_relation(
                item["duckdb_relation_key"], offset=offset, limit=limit
            )
        else:
            result = self.get(run_id).get("result", {})
            rows = [] if offset else [{"value": result.get(name)}][:limit]
        return {
            "run_id": run_id,
            "name": name,
            "offset": offset,
            "limit": limit,
            "total": item["item_count"],
            "rows": rows,
        }
