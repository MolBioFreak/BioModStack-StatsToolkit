from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import math
from typing import Any, Literal
import warnings as python_warnings

import numpy as np
import statsmodels
import statsmodels.api as sm
from scipy import stats
from statsmodels.regression.mixed_linear_model import MixedLMParams

from bms_stats_toolkit.tools._validation import finite_vector, significance_level
from bms_stats_toolkit.tools.models.design_matrix import (
    CategoricalEncoding,
    DesignColumn,
    build_design_matrix,
)

FitMethod = Literal["reml", "ml"]
CovarianceStructure = Literal["independent", "unstructured"]
GroupId = str | int
MAX_GROUPS = 2_000
MIN_GROUPS = 3
MAX_RANDOM_SLOPES = 4
MAX_ITERATIONS = 1_000
SINGULARITY_RELATIVE_TOLERANCE = 1e-8
_SMALLEST_POSITIVE_FLOAT = float(np.nextafter(0.0, 1.0))


class MixedModelFitError(ValueError):
    """A bounded scientific fit failure with JSON-safe diagnostic detail."""

    def __init__(self, message: str, *, diagnostics: Mapping[str, object]) -> None:
        super().__init__(message)
        self.diagnostics = dict(diagnostics)


@dataclass(frozen=True, slots=True)
class MixedFixedEffect:
    term_id: str
    label: str
    estimate: float
    standard_error: float
    statistic: float
    p_value: float
    confidence_interval: tuple[float, float]
    reject: bool
    reference_distribution: str = "normal_z_approximation"


@dataclass(frozen=True, slots=True)
class RandomCovarianceComponent:
    term_a: str
    term_b: str
    covariance: float
    correlation: float


@dataclass(frozen=True, slots=True)
class GroupSize:
    group_id: GroupId
    n: int


@dataclass(frozen=True, slots=True)
class GroupRandomEffect:
    group_id: GroupId
    effects: tuple[tuple[str, float], ...]


@dataclass(frozen=True, slots=True)
class OptimizationAttempt:
    optimizer: str
    converged: bool
    iterations: int | None
    warning_messages: tuple[str, ...]
    error: str | None


@dataclass(frozen=True, slots=True)
class MixedModelDiagnostics:
    covariance_eigenvalues: tuple[float, ...]
    singularity_tolerance: float
    boundary_warning: bool
    optimization_attempts: tuple[OptimizationAttempt, ...]
    interpretation: str = (
        "convergence and singularity diagnostics qualify the fitted model; "
        "they do not prove model assumptions"
    )


@dataclass(frozen=True, slots=True)
class LinearMixedEffectsResult:
    n: int
    n_received: int
    n_analyzed: int
    group_count: int
    group_sizes: tuple[GroupSize, ...]
    fixed_design_rank: int
    fixed_effects: tuple[MixedFixedEffect, ...]
    design_columns: tuple[DesignColumn, ...]
    categorical_encodings: tuple[CategoricalEncoding, ...]
    random_effect_terms: tuple[str, ...]
    random_covariance: tuple[RandomCovarianceComponent, ...]
    residual_variance: float
    intraclass_correlation: float | None
    marginal_r_squared: float
    conditional_r_squared: float
    r_squared_method: str
    aic: float | None
    bic: float | None
    log_likelihood: float
    fitted: tuple[float, ...]
    conditional_residuals: tuple[float, ...]
    group_random_effects: tuple[GroupRandomEffect, ...]
    converged: bool
    singular: bool
    optimizer: str
    iterations: int | None
    fit_method: FitMethod
    covariance_structure: CovarianceStructure
    alpha: float
    confidence_level: float
    diagnostics: MixedModelDiagnostics
    warnings: tuple[str, ...]
    backend_package: str = field(default="statsmodels", init=False)
    backend_version: str = field(default=statsmodels.__version__, init=False)
    method: str = field(default="statsmodels_gaussian_mixedlm", init=False)
    method_version: str = field(default="1.0.0", init=False)


def _finite(value: Any, *, name: str) -> float:
    array = np.asarray(value)
    if array.size != 1:
        raise MixedModelFitError(
            f"{name} is not scalar", diagnostics={"stage": "result_validation"}
        )
    scalar = float(array.reshape(-1)[0])
    if not math.isfinite(scalar):
        raise MixedModelFitError(
            f"{name} is not finite", diagnostics={"stage": "result_validation"}
        )
    return scalar


def _optional_finite(value: Any) -> float | None:
    if value is None:
        return None
    array = np.asarray(value)
    if array.size != 1:
        return None
    scalar = float(array.reshape(-1)[0])
    return scalar if math.isfinite(scalar) else None


def _finite_tuple(values: Any, *, name: str) -> tuple[float, ...]:
    array = np.asarray(values, dtype=float).reshape(-1)
    if not np.all(np.isfinite(array)):
        raise MixedModelFitError(
            f"{name} contains non-finite values",
            diagnostics={"stage": "result_validation"},
        )
    return tuple(float(value) for value in array)


def _p_value(value: Any, warnings: list[str], *, name: str) -> float:
    scalar = _finite(value, name=name)
    if not 0.0 <= scalar <= 1.0:
        raise MixedModelFitError(
            f"{name} is outside the probability range",
            diagnostics={"stage": "result_validation"},
        )
    if scalar == 0.0:
        warnings.append("p_value_underflow")
        return _SMALLEST_POSITIVE_FLOAT
    return scalar


def _validate_groups(
    group_ids: Sequence[GroupId], *, n_rows: int
) -> tuple[tuple[GroupId, ...], tuple[GroupId, ...], tuple[int, ...]]:
    groups = tuple(group_ids)
    if len(groups) != n_rows:
        raise ValueError("group_ids length must match response length")
    for value in groups:
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise ValueError("group_ids must contain strings or integers, not booleans")
        if isinstance(value, str) and not value:
            raise ValueError("group_ids must not contain empty strings")
    ordered = tuple(dict.fromkeys(groups))
    if len(ordered) < MIN_GROUPS:
        raise ValueError(f"mixed model requires at least {MIN_GROUPS} groups")
    if len(ordered) > MAX_GROUPS:
        raise ValueError(f"mixed model allows at most {MAX_GROUPS} groups")
    counts = Counter(groups)
    if sum(count >= 2 for count in counts.values()) < 2:
        raise ValueError("at least two groups must contain at least two observations")
    code_by_group = {group: index for index, group in enumerate(ordered)}
    codes = tuple(code_by_group[group] for group in groups)
    return groups, ordered, codes


def _iterations(result: Any) -> int | None:
    history = getattr(result, "hist", None)
    if not history:
        return None
    value = history[-1].get("iterations")
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        return None
    return int(value)


def _bounded_message(value: object) -> str:
    text = " ".join(str(value).split())
    return text[:240]


def _fit_model(
    model: Any,
    *,
    reml: bool,
    covariance_structure: CovarianceStructure,
    random_effect_count: int,
    max_iterations: int,
) -> tuple[Any, str, tuple[OptimizationAttempt, ...]]:
    free: MixedLMParams | None = None
    if covariance_structure == "independent" and random_effect_count > 1:
        free = MixedLMParams.from_components(
            fe_params=np.ones(model.k_fe), cov_re=np.eye(random_effect_count)
        )
    attempts: list[OptimizationAttempt] = []
    for optimizer in ("lbfgs", "bfgs"):
        caught_messages: tuple[str, ...]
        try:
            with python_warnings.catch_warnings(record=True) as caught:
                python_warnings.simplefilter("always")
                result = model.fit(
                    reml=reml,
                    method=optimizer,
                    maxiter=max_iterations,
                    full_output=True,
                    disp=False,
                    free=free,
                )
            caught_messages = tuple(
                dict.fromkeys(_bounded_message(item.message) for item in caught[:10])
            )
            converged = bool(getattr(result, "converged", False))
            attempts.append(
                OptimizationAttempt(
                    optimizer=optimizer,
                    converged=converged,
                    iterations=_iterations(result),
                    warning_messages=caught_messages,
                    error=None,
                )
            )
            if converged:
                return result, optimizer, tuple(attempts)
        except Exception as exc:  # statsmodels exposes several numerical failures
            attempts.append(
                OptimizationAttempt(
                    optimizer=optimizer,
                    converged=False,
                    iterations=None,
                    warning_messages=(),
                    error=f"{type(exc).__name__}: {_bounded_message(exc)}",
                )
            )
    raise MixedModelFitError(
        "mixed-effects model did not converge",
        diagnostics={
            "stage": "optimization",
            "max_iterations": max_iterations,
            "attempts": [
                {
                    "optimizer": attempt.optimizer,
                    "converged": attempt.converged,
                    "iterations": attempt.iterations,
                    "warnings": list(attempt.warning_messages),
                    "error": attempt.error,
                }
                for attempt in attempts
            ],
        },
    )


def linear_mixed_effects(
    response: Sequence[float],
    *,
    group_ids: Sequence[GroupId],
    numeric_predictors: Sequence[Mapping[str, object]] | None = None,
    categorical_predictors: Sequence[Mapping[str, object]] | None = None,
    random_slope_predictors: Sequence[Mapping[str, object]] | None = None,
    interactions: Sequence[Sequence[str]] = (),
    fit_method: FitMethod = "reml",
    covariance_structure: CovarianceStructure = "independent",
    alpha: float = 0.05,
    max_iterations: int = 200,
    level_orders: Mapping[str, Sequence[str]] | None = None,
    reference_levels: Mapping[str, str] | None = None,
) -> LinearMixedEffectsResult:
    outcome = finite_vector(response, name="response", minimum_size=3)
    if float(np.ptp(outcome)) <= 0.0:
        raise ValueError("response must vary")
    if fit_method not in ("reml", "ml"):
        raise ValueError("fit_method must be 'reml' or 'ml'")
    if covariance_structure not in ("independent", "unstructured"):
        raise ValueError("covariance_structure must be 'independent' or 'unstructured'")
    if (
        isinstance(max_iterations, bool)
        or not isinstance(max_iterations, int)
        or not 1 <= max_iterations <= MAX_ITERATIONS
    ):
        raise ValueError(f"max_iterations must be between 1 and {MAX_ITERATIONS}")
    level = significance_level(alpha)
    _, ordered_groups, group_codes = _validate_groups(
        group_ids, n_rows=int(outcome.size)
    )

    fixed_design = build_design_matrix(
        n_rows=int(outcome.size),
        numeric_predictors=numeric_predictors,
        categorical_predictors=categorical_predictors,
        interactions=interactions,
        include_intercept=True,
        level_orders=level_orders,
        reference_levels=reference_levels,
        require_predictor=False,
    )
    fixed_rank = int(np.linalg.matrix_rank(fixed_design.matrix))
    if fixed_rank != fixed_design.matrix.shape[1]:
        raise ValueError("fixed-effect design matrix must have full column rank")
    if int(outcome.size) - fixed_rank <= 0:
        raise ValueError("fixed effects require positive residual degrees of freedom")

    random_terms = ["random_intercept"]
    random_arrays = [np.ones(int(outcome.size), dtype=float)]
    if random_slope_predictors is not None:
        random_design = build_design_matrix(
            n_rows=int(outcome.size),
            numeric_predictors=random_slope_predictors,
            include_intercept=False,
        )
        if len(random_design.columns) > MAX_RANDOM_SLOPES:
            raise ValueError(
                f"random_slope_predictors allows a maximum of {MAX_RANDOM_SLOPES} columns"
            )
        for column_index, column in enumerate(random_design.columns):
            values = random_design.matrix[:, column_index]
            varying_groups = 0
            for group_code in range(len(ordered_groups)):
                within_group = values[np.asarray(group_codes) == group_code]
                if within_group.size >= 2 and float(np.ptp(within_group)) > 0.0:
                    varying_groups += 1
            if varying_groups < 2:
                raise ValueError(
                    f"random slope {column.label!r} must vary within at least two groups"
                )
            random_terms.append(f"random_slope:{column.label}")
            random_arrays.append(values)
    random_matrix = np.column_stack(random_arrays)
    if len(ordered_groups) <= random_matrix.shape[1]:
        raise ValueError("too few groups to identify the requested random effects")
    if np.linalg.matrix_rank(random_matrix) != random_matrix.shape[1]:
        raise ValueError("random-effect design matrix must have full column rank")

    model = sm.MixedLM(
        outcome,
        fixed_design.matrix,
        groups=np.asarray(group_codes),
        exog_re=random_matrix,
    )
    fitted_result, optimizer, attempts = _fit_model(
        model,
        reml=fit_method == "reml",
        covariance_structure=covariance_structure,
        random_effect_count=random_matrix.shape[1],
        max_iterations=max_iterations,
    )

    covariance = np.asarray(fitted_result.cov_re, dtype=float)
    if not np.all(np.isfinite(covariance)):
        raise MixedModelFitError(
            "random-effect covariance is non-finite",
            diagnostics={"stage": "singularity", "optimizer": optimizer},
        )
    covariance = (covariance + covariance.T) / 2.0
    eigenvalues = np.linalg.eigvalsh(covariance)
    largest = max(1.0, float(np.max(np.abs(eigenvalues))))
    singularity_tolerance = SINGULARITY_RELATIVE_TOLERANCE * largest
    if float(np.min(eigenvalues)) <= singularity_tolerance:
        raise MixedModelFitError(
            "mixed-effects fit has a singular random-effect covariance",
            diagnostics={
                "stage": "singularity",
                "optimizer": optimizer,
                "covariance_eigenvalues": [float(value) for value in eigenvalues],
                "singularity_tolerance": singularity_tolerance,
            },
        )
    if covariance_structure == "independent":
        covariance = np.diag(np.diag(covariance))

    output_warnings: list[str] = []
    warning_messages = tuple(
        dict.fromkeys(
            message for attempt in attempts for message in attempt.warning_messages
        )
    )
    boundary_warning = any(
        "boundary" in message.lower() for message in warning_messages
    )
    output_warnings.extend(warning_messages)

    confidence = np.asarray(fitted_result.conf_int(alpha=level), dtype=float)
    fixed_effects: list[MixedFixedEffect] = []
    for index, column in enumerate(fixed_design.columns):
        estimate = _finite(
            fitted_result.fe_params[index], name=f"estimate for {column.column_id}"
        )
        standard_error = _finite(
            fitted_result.bse_fe[index],
            name=f"standard error for {column.column_id}",
        )
        statistic = estimate / standard_error
        p_value = _p_value(
            2.0 * stats.norm.sf(abs(statistic)),
            output_warnings,
            name=f"p-value for {column.column_id}",
        )
        fixed_effects.append(
            MixedFixedEffect(
                term_id=column.column_id,
                label=column.label,
                estimate=estimate,
                standard_error=standard_error,
                statistic=statistic,
                p_value=p_value,
                confidence_interval=(
                    _finite(
                        confidence[index, 0],
                        name=f"lower confidence limit for {column.column_id}",
                    ),
                    _finite(
                        confidence[index, 1],
                        name=f"upper confidence limit for {column.column_id}",
                    ),
                ),
                reject=bool(p_value < level),
            )
        )

    covariance_components: list[RandomCovarianceComponent] = []
    standard_deviations = np.sqrt(np.diag(covariance))
    for first in range(len(random_terms)):
        for second in range(first, len(random_terms)):
            value = _finite(
                covariance[first, second], name="random-effect covariance component"
            )
            correlation = (
                1.0
                if first == second
                else value / (standard_deviations[first] * standard_deviations[second])
            )
            covariance_components.append(
                RandomCovarianceComponent(
                    term_a=random_terms[first],
                    term_b=random_terms[second],
                    covariance=value,
                    correlation=_finite(
                        correlation, name="random-effect correlation component"
                    ),
                )
            )

    residual_variance = _finite(fitted_result.scale, name="residual variance")
    if residual_variance <= 0.0:
        raise MixedModelFitError(
            "residual variance is not positive",
            diagnostics={"stage": "result_validation"},
        )
    fixed_values = fixed_design.matrix @ np.asarray(fitted_result.fe_params)
    fixed_variance = float(np.var(fixed_values, ddof=0))
    observation_random_variance = float(
        np.mean(np.einsum("ij,jk,ik->i", random_matrix, covariance, random_matrix))
    )
    total_variance = fixed_variance + observation_random_variance + residual_variance
    if not math.isfinite(total_variance) or total_variance <= 0.0:
        raise MixedModelFitError(
            "mixed-model R-squared is undefined",
            diagnostics={"stage": "result_validation"},
        )
    marginal_r_squared = fixed_variance / total_variance
    conditional_r_squared = (
        fixed_variance + observation_random_variance
    ) / total_variance

    if random_matrix.shape[1] == 1:
        intraclass_correlation = float(
            covariance[0, 0] / (covariance[0, 0] + residual_variance)
        )
    else:
        intraclass_correlation = None
        output_warnings.append("intraclass_correlation_not_defined_with_random_slopes")

    if fit_method == "reml":
        aic = None
        bic = None
        output_warnings.append("information_criteria_unavailable_for_reml")
    else:
        aic = _optional_finite(fitted_result.aic)
        bic = _optional_finite(fitted_result.bic)
        if aic is None or bic is None:
            output_warnings.append("information_criteria_unavailable")

    group_sizes_counter = Counter(group_codes)
    group_sizes = tuple(
        GroupSize(group_id=group, n=group_sizes_counter[index])
        for index, group in enumerate(ordered_groups)
    )
    group_effects: list[GroupRandomEffect] = []
    raw_random_effects = fitted_result.random_effects
    for group_code, group in enumerate(ordered_groups):
        values = np.asarray(raw_random_effects[group_code], dtype=float).reshape(-1)
        group_effects.append(
            GroupRandomEffect(
                group_id=group,
                effects=tuple(
                    (term, _finite(value, name=f"random effect for group {group!r}"))
                    for term, value in zip(random_terms, values, strict=True)
                ),
            )
        )

    fitted_values = _finite_tuple(fitted_result.fittedvalues, name="fitted values")
    conditional_residuals = _finite_tuple(
        outcome - np.asarray(fitted_values), name="conditional residuals"
    )
    diagnostics = MixedModelDiagnostics(
        covariance_eigenvalues=tuple(float(value) for value in eigenvalues),
        singularity_tolerance=singularity_tolerance,
        boundary_warning=boundary_warning,
        optimization_attempts=attempts,
    )
    n = int(outcome.size)
    return LinearMixedEffectsResult(
        n=n,
        n_received=n,
        n_analyzed=n,
        group_count=len(ordered_groups),
        group_sizes=group_sizes,
        fixed_design_rank=fixed_rank,
        fixed_effects=tuple(fixed_effects),
        design_columns=fixed_design.columns,
        categorical_encodings=fixed_design.categorical_encodings,
        random_effect_terms=tuple(random_terms),
        random_covariance=tuple(covariance_components),
        residual_variance=residual_variance,
        intraclass_correlation=intraclass_correlation,
        marginal_r_squared=marginal_r_squared,
        conditional_r_squared=conditional_r_squared,
        r_squared_method=(
            "Nakagawa-Schielzeth observation-averaged random-effect variance"
        ),
        aic=aic,
        bic=bic,
        log_likelihood=_finite(fitted_result.llf, name="log likelihood"),
        fitted=fitted_values,
        conditional_residuals=conditional_residuals,
        group_random_effects=tuple(group_effects),
        converged=True,
        singular=False,
        optimizer=optimizer,
        iterations=_iterations(fitted_result),
        fit_method=fit_method,
        covariance_structure=covariance_structure,
        alpha=level,
        confidence_level=1.0 - level,
        diagnostics=diagnostics,
        warnings=tuple(dict.fromkeys(output_warnings)),
    )
