from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import math

import numpy as np
import scipy
from scipy import stats
import statsmodels
import statsmodels.api as sm
from statsmodels.stats.oneway import anova_oneway

from bms_stats_toolkit.tools._validation import (
    effective_max_rows,
    finite_vector,
    significance_level,
)

_MAX_OBSERVATIONS = 10_000
_MAX_GROUPS = 100
_MAX_DESIGN_COLUMNS = 64


@dataclass(frozen=True, slots=True)
class GroupSummary:
    level: str
    n: int
    mean: float
    standard_deviation: float
    standard_error: float
    confidence_lower: float
    confidence_upper: float


@dataclass(frozen=True, slots=True)
class PairwiseComparison:
    first_level: str
    second_level: str
    mean_difference: float
    standard_error: float
    degrees_of_freedom: float
    confidence_lower: float
    confidence_upper: float
    adjusted_p_value: float
    reject: bool
    correction_method: str
    sign_convention: str = "first_level_minus_second_level"


@dataclass(frozen=True, slots=True)
class OneWayAnovaResult:
    method: str
    statistic: float
    numerator_df: float
    denominator_df: float
    p_value: float
    alpha: float
    significant: bool
    group_count: int
    levels: tuple[str, ...]
    group_summaries: tuple[GroupSummary, ...]
    eta_squared: float | None
    omega_squared: float | None
    variance_model: str
    post_hoc_method: str
    pairwise: tuple[PairwiseComparison, ...]
    n_received: int
    n_analyzed: int
    warnings: tuple[str, ...]
    backend_package: str
    backend_version: str
    method_version: str = "1.0.0"


@dataclass(frozen=True, slots=True)
class AnovaTableRow:
    term: str
    degrees_of_freedom: float
    sum_of_squares: float
    mean_square: float
    f_statistic: float | None
    p_value: float | None
    partial_eta_squared: float | None
    reject: bool | None


@dataclass(frozen=True, slots=True)
class CellSummary:
    factor_a_level: str
    factor_b_level: str
    n: int
    mean: float
    std: float | None = None
    se: float | None = None


@dataclass(frozen=True, slots=True)
class MarginalSummary:
    factor: str
    level: str
    n: int
    mean: float
    std: float | None = None
    se: float | None = None


@dataclass(frozen=True, slots=True)
class ResidualDiagnostics:
    mean: float
    standard_deviation: float
    minimum: float
    maximum: float
    root_mean_square: float


@dataclass(frozen=True, slots=True)
class FactorialAnovaResult:
    method: str
    anova_table: tuple[AnovaTableRow, ...]
    cell_summaries: tuple[CellSummary, ...]
    marginal_summaries: tuple[MarginalSummary, ...]
    design_rank: int
    residual_degrees_of_freedom: int
    residual_diagnostics: ResidualDiagnostics
    fitted: tuple[float, ...]
    residuals: tuple[float, ...]
    factor_a_levels: tuple[str, ...]
    factor_b_levels: tuple[str, ...]
    factor_a_reference: str
    factor_b_reference: str
    design_columns: tuple[str, ...]
    include_interaction: bool
    sum_of_squares: str
    coding: str
    alpha: float
    n_received: int
    n_analyzed: int
    warnings: tuple[str, ...]
    backend_package: str = "statsmodels"
    backend_version: str = statsmodels.__version__
    method_version: str = "1.0.0"


@dataclass(frozen=True, slots=True)
class RepeatedMeasuresAnovaResult:
    method: str
    statistic: float
    numerator_df: float
    denominator_df: float
    p_value: float
    alpha: float
    significant: bool
    mauchly_statistic: float | None
    mauchly_chi_square: float | None
    mauchly_degrees_of_freedom: float | None
    mauchly_p_value: float | None
    greenhouse_geisser_epsilon: float | None
    corrected_numerator_df: float
    corrected_denominator_df: float
    corrected_p_value: float
    correction_requested: str
    correction_used: str
    partial_eta_squared: float
    generalized_eta_squared: float
    subject_count: int
    levels: tuple[str, ...]
    level_summaries: tuple[GroupSummary, ...]
    n_received: int
    n_analyzed: int
    warnings: tuple[str, ...]
    backend_package: str = "scipy"
    backend_version: str = scipy.__version__
    method_version: str = "1.0.0"


def one_way_anova(
    values: Iterable[float],
    groups: Iterable[str],
    *,
    variance_model: str = "welch",
    post_hoc: str = "auto",
    alpha: float = 0.05,
    level_order: Iterable[str] | None = None,
) -> OneWayAnovaResult:
    vector = _bounded_finite_vector(values, name="values", minimum_size=3)
    labels = _categorical_vector(groups, name="groups")
    if vector.size != len(labels):
        raise ValueError("values and groups must have equal length")
    level = significance_level(alpha)
    levels = _ordered_levels(labels, level_order, name="groups", minimum=2, maximum=100)
    if variance_model not in {"equal", "welch"}:
        raise ValueError("variance_model must be 'equal' or 'welch'")
    if post_hoc not in {"none", "auto", "tukey_hsd", "games_howell"}:
        raise ValueError(
            "post_hoc must be 'none', 'auto', 'tukey_hsd', or 'games_howell'"
        )
    if variance_model == "welch" and post_hoc == "tukey_hsd":
        raise ValueError("Tukey HSD requires variance_model='equal'")
    if variance_model == "equal" and post_hoc == "games_howell":
        raise ValueError("Games-Howell requires variance_model='welch'")

    samples = tuple(vector[np.asarray(labels) == group_level] for group_level in levels)
    if any(sample.size < 2 for sample in samples):
        raise ValueError("every group must contain at least 2 observations")
    if float(np.var(vector, ddof=1)) <= 0.0:
        raise ValueError("ANOVA is undefined when all observations are constant")
    sample_variances = tuple(float(np.var(sample, ddof=1)) for sample in samples)
    if variance_model == "equal" and sum(
        (int(sample.size) - 1) * variance
        for sample, variance in zip(samples, sample_variances, strict=True)
    ) <= _numeric_tolerance(vector):
        raise ValueError(
            "equal-variance ANOVA requires positive pooled within-group variance"
        )
    if variance_model == "welch" and any(
        variance <= 0.0 for variance in sample_variances
    ):
        raise ValueError("Welch ANOVA requires positive variance in every group")

    warnings: list[str] = []
    if variance_model == "equal":
        oracle = stats.f_oneway(*samples, equal_var=True)
        statistic = _finite_statistic(oracle.statistic, name="ANOVA statistic")
        p_value = _finite_probability(oracle.pvalue, warnings=warnings)
        numerator_df = float(len(levels) - 1)
        denominator_df = float(vector.size - len(levels))
        grand_mean = float(np.mean(vector))
        between_ss = sum(
            int(sample.size) * (float(np.mean(sample)) - grand_mean) ** 2
            for sample in samples
        )
        within_ss = sum(
            float(np.sum((sample - float(np.mean(sample))) ** 2)) for sample in samples
        )
        total_ss = between_ss + within_ss
        mean_square_error = within_ss / denominator_df
        eta_squared = _bounded_effect(between_ss / total_ss)
        omega_squared = _bounded_effect(
            (between_ss - numerator_df * mean_square_error)
            / (total_ss + mean_square_error)
        )
        method = "scipy_one_way_anova"
        backend_package = "scipy"
        backend_version = scipy.__version__
    else:
        oracle = anova_oneway(samples, use_var="unequal", welch_correction=True)
        statistic = _finite_statistic(oracle.statistic, name="Welch ANOVA statistic")
        p_value = _finite_probability(oracle.pvalue, warnings=warnings)
        numerator_df = _positive_finite(
            oracle.df_num, name="numerator degrees of freedom"
        )
        denominator_df = _positive_finite(
            oracle.df_denom, name="denominator degrees of freedom"
        )
        eta_squared = None
        omega_squared = None
        warnings.append("welch_effect_size_not_reported")
        method = "statsmodels_welch_anova"
        backend_package = "statsmodels"
        backend_version = statsmodels.__version__

    resolved_post_hoc = (
        ("tukey_hsd" if variance_model == "equal" else "games_howell")
        if post_hoc == "auto"
        else post_hoc
    )
    group_summaries = tuple(
        _group_summary(sample, group_level, level)
        for sample, group_level in zip(samples, levels, strict=True)
    )
    pairwise = (
        _pairwise_comparisons(
            samples,
            levels,
            method=resolved_post_hoc,
            alpha=level,
            warnings=warnings,
        )
        if resolved_post_hoc != "none"
        else ()
    )
    return OneWayAnovaResult(
        method=method,
        statistic=statistic,
        numerator_df=numerator_df,
        denominator_df=denominator_df,
        p_value=p_value,
        alpha=level,
        significant=bool(p_value < level),
        group_count=len(levels),
        levels=levels,
        group_summaries=group_summaries,
        eta_squared=eta_squared,
        omega_squared=omega_squared,
        variance_model=variance_model,
        post_hoc_method=resolved_post_hoc,
        pairwise=pairwise,
        n_received=int(vector.size),
        n_analyzed=int(vector.size),
        warnings=tuple(dict.fromkeys(warnings)),
        backend_package=backend_package,
        backend_version=backend_version,
    )


def factorial_anova(
    values: Iterable[float],
    factor_a: Iterable[str],
    factor_b: Iterable[str],
    *,
    include_interaction: bool = True,
    sum_of_squares: str = "type_2",
    alpha: float = 0.05,
    factor_a_level_order: Iterable[str] | None = None,
    factor_b_level_order: Iterable[str] | None = None,
    factor_a_reference: str | None = None,
    factor_b_reference: str | None = None,
) -> FactorialAnovaResult:
    vector = _bounded_finite_vector(values, name="values", minimum_size=4)
    labels_a = _categorical_vector(factor_a, name="factor_a")
    labels_b = _categorical_vector(factor_b, name="factor_b")
    if vector.size != len(labels_a) or vector.size != len(labels_b):
        raise ValueError("values, factor_a, and factor_b must have equal length")
    if not isinstance(include_interaction, bool):
        raise ValueError("include_interaction must be boolean")
    if sum_of_squares not in {"type_2", "type_3"}:
        raise ValueError("sum_of_squares must be 'type_2' or 'type_3'")
    if sum_of_squares == "type_3" and not include_interaction:
        raise ValueError("Type III ANOVA requires include_interaction=true")
    level = significance_level(alpha)
    levels_a = _ordered_levels(
        labels_a, factor_a_level_order, name="factor_a", minimum=2, maximum=20
    )
    levels_b = _ordered_levels(
        labels_b, factor_b_level_order, name="factor_b", minimum=2, maximum=20
    )
    reference_a = _reference_level(
        factor_a_reference, levels_a, name="factor_a_reference"
    )
    reference_b = _reference_level(
        factor_b_reference, levels_b, name="factor_b_reference"
    )

    observed_cells = set(zip(labels_a, labels_b, strict=True))
    expected_cells = {(a, b) for a in levels_a for b in levels_b}
    if observed_cells != expected_cells:
        raise ValueError("factorial design contains an empty cell")

    coding = "sum_to_zero" if sum_of_squares == "type_3" else "treatment"
    matrix_a, names_a = _factor_matrix(
        labels_a, levels_a, reference_a, prefix="factor_a", coding=coding
    )
    matrix_b, names_b = _factor_matrix(
        labels_b, levels_b, reference_b, prefix="factor_b", coding=coding
    )
    matrix_interaction, names_interaction = _interaction_matrix(
        matrix_a, names_a, matrix_b, names_b
    )
    intercept = np.ones((vector.size, 1), dtype=float)
    full_parts = [intercept, matrix_a, matrix_b]
    full_names = ["intercept", *names_a, *names_b]
    if include_interaction:
        full_parts.append(matrix_interaction)
        full_names.extend(names_interaction)
    full_matrix = np.column_stack(full_parts)
    if full_matrix.shape[1] > _MAX_DESIGN_COLUMNS:
        raise ValueError(
            f"factorial design exceeds {_MAX_DESIGN_COLUMNS} generated design columns"
        )
    full_fit = _fit_full_rank(vector, full_matrix, name="factorial design")
    residual_df = int(full_fit.df_resid)
    if residual_df <= 0:
        raise ValueError(
            "factorial design is saturated; residual degrees of freedom must be positive"
        )
    residual_ss = float(np.sum(np.asarray(full_fit.resid, dtype=float) ** 2))
    if residual_ss <= _numeric_tolerance(vector):
        raise ValueError("factorial ANOVA is undefined with zero residual variance")
    residual_mean_square = residual_ss / residual_df

    warnings: list[str] = []
    if sum_of_squares == "type_2":
        additive = np.column_stack((intercept, matrix_a, matrix_b))
        additive_fit = _fit_full_rank(
            vector, additive, name="additive factorial design"
        )
        fit_without_a = _fit_full_rank(
            vector, np.column_stack((intercept, matrix_b)), name="factor_b design"
        )
        fit_without_b = _fit_full_rank(
            vector, np.column_stack((intercept, matrix_a)), name="factor_a design"
        )
        term_specs = [
            (
                "factor_a",
                _ss_difference(fit_without_a, additive_fit, vector),
                matrix_a.shape[1],
            ),
            (
                "factor_b",
                _ss_difference(fit_without_b, additive_fit, vector),
                matrix_b.shape[1],
            ),
        ]
        if include_interaction:
            term_specs.append(
                (
                    "factor_a:factor_b",
                    _ss_difference(additive_fit, full_fit, vector),
                    matrix_interaction.shape[1],
                )
            )
    else:
        without_a = np.column_stack((intercept, matrix_b, matrix_interaction))
        without_b = np.column_stack((intercept, matrix_a, matrix_interaction))
        additive = np.column_stack((intercept, matrix_a, matrix_b))
        term_specs = [
            (
                "factor_a",
                _ss_difference(
                    _fit_full_rank(
                        vector, without_a, name="Type III factor_a reduced design"
                    ),
                    full_fit,
                    vector,
                ),
                matrix_a.shape[1],
            ),
            (
                "factor_b",
                _ss_difference(
                    _fit_full_rank(
                        vector, without_b, name="Type III factor_b reduced design"
                    ),
                    full_fit,
                    vector,
                ),
                matrix_b.shape[1],
            ),
            (
                "factor_a:factor_b",
                _ss_difference(
                    _fit_full_rank(
                        vector, additive, name="Type III interaction reduced design"
                    ),
                    full_fit,
                    vector,
                ),
                matrix_interaction.shape[1],
            ),
        ]

    table = tuple(
        _factorial_row(
            term,
            term_ss,
            term_df,
            residual_ss=residual_ss,
            residual_mean_square=residual_mean_square,
            alpha=level,
            warnings=warnings,
        )
        for term, term_ss, term_df in term_specs
    ) + (
        AnovaTableRow(
            term="residual",
            degrees_of_freedom=float(residual_df),
            sum_of_squares=residual_ss,
            mean_square=residual_mean_square,
            f_statistic=None,
            p_value=None,
            partial_eta_squared=None,
            reject=None,
        ),
    )
    fitted = np.asarray(full_fit.fittedvalues, dtype=float)
    residuals = np.asarray(full_fit.resid, dtype=float)
    if not np.all(np.isfinite(fitted)) or not np.all(np.isfinite(residuals)):
        raise ValueError(
            "factorial model produced non-finite fitted values or residuals"
        )
    residual_sd = float(np.std(residuals, ddof=1))

    return FactorialAnovaResult(
        method="statsmodels_ols_factorial_anova",
        anova_table=table,
        cell_summaries=_cell_summaries(vector, labels_a, labels_b, levels_a, levels_b),
        marginal_summaries=_marginal_summaries(
            vector, labels_a, labels_b, levels_a, levels_b
        ),
        design_rank=int(np.linalg.matrix_rank(full_matrix)),
        residual_degrees_of_freedom=residual_df,
        residual_diagnostics=ResidualDiagnostics(
            mean=float(np.mean(residuals)),
            standard_deviation=residual_sd,
            minimum=float(np.min(residuals)),
            maximum=float(np.max(residuals)),
            root_mean_square=float(math.sqrt(np.mean(residuals**2))),
        ),
        fitted=tuple(float(value) for value in fitted),
        residuals=tuple(float(value) for value in residuals),
        factor_a_levels=levels_a,
        factor_b_levels=levels_b,
        factor_a_reference=reference_a,
        factor_b_reference=reference_b,
        design_columns=tuple(full_names),
        include_interaction=include_interaction,
        sum_of_squares=sum_of_squares,
        coding=coding,
        alpha=level,
        n_received=int(vector.size),
        n_analyzed=int(vector.size),
        warnings=tuple(dict.fromkeys(warnings)),
    )


def repeated_measures_anova(
    values: Iterable[float],
    subject_ids: Iterable[str],
    within_levels: Iterable[str],
    *,
    alpha: float = 0.05,
    level_order: Iterable[str] | None = None,
    sphericity_correction: str = "auto",
) -> RepeatedMeasuresAnovaResult:
    vector = _bounded_finite_vector(values, name="values", minimum_size=3)
    subjects = _categorical_vector(subject_ids, name="subject_ids")
    observations = _categorical_vector(within_levels, name="within_levels")
    if vector.size != len(subjects) or vector.size != len(observations):
        raise ValueError(
            "values, subject_ids, and within_levels must have equal length"
        )
    level = significance_level(alpha)
    levels = _ordered_levels(
        observations, level_order, name="within_levels", minimum=2, maximum=20
    )
    subject_order = tuple(dict.fromkeys(subjects))
    if len(subject_order) < 3:
        raise ValueError("repeated-measures ANOVA requires at least 3 subjects")
    if sphericity_correction not in {"auto", "none", "greenhouse_geisser"}:
        raise ValueError(
            "sphericity_correction must be 'auto', 'none', or 'greenhouse_geisser'"
        )

    cell_values: dict[tuple[str, str], float] = {}
    for value, subject, within_level in zip(
        vector, subjects, observations, strict=True
    ):
        key = (subject, within_level)
        if key in cell_values:
            raise ValueError("duplicate subject/within-level observation")
        cell_values[key] = float(value)
    expected_size = len(subject_order) * len(levels)
    if len(cell_values) != expected_size or any(
        (subject, within_level) not in cell_values
        for subject in subject_order
        for within_level in levels
    ):
        raise ValueError(
            "every subject must have one complete observation at every level"
        )

    matrix = np.asarray(
        [
            [cell_values[(subject, within_level)] for within_level in levels]
            for subject in subject_order
        ],
        dtype=float,
    )
    subject_count, level_count = matrix.shape
    grand_mean = float(np.mean(matrix))
    level_means = np.mean(matrix, axis=0)
    subject_means = np.mean(matrix, axis=1)
    total_ss = float(np.sum((matrix - grand_mean) ** 2))
    level_ss = float(subject_count * np.sum((level_means - grand_mean) ** 2))
    subject_ss = float(level_count * np.sum((subject_means - grand_mean) ** 2))
    error_ss = total_ss - level_ss - subject_ss
    tolerance = _numeric_tolerance(vector)
    if error_ss < -tolerance:
        raise ValueError("repeated-measures sums of squares are numerically unstable")
    error_ss = max(0.0, error_ss)
    numerator_df = float(level_count - 1)
    denominator_df = float((subject_count - 1) * (level_count - 1))
    if error_ss <= tolerance:
        raise ValueError(
            "repeated-measures ANOVA is undefined with zero residual variance"
        )
    statistic = (level_ss / numerator_df) / (error_ss / denominator_df)
    statistic = _finite_statistic(statistic, name="repeated-measures F statistic")
    warnings: list[str] = []
    p_value = _finite_probability(
        stats.f.sf(statistic, numerator_df, denominator_df), warnings=warnings
    )
    partial_eta_squared = _bounded_effect(level_ss / (level_ss + error_ss))
    generalized_denominator = level_ss + error_ss + subject_ss
    generalized_eta_squared = _bounded_effect(level_ss / generalized_denominator)

    mauchly = None
    epsilon = None
    if level_count == 2:
        warnings.append("sphericity_not_applicable_for_two_levels")
    else:
        epsilon = _greenhouse_geisser_epsilon(matrix)
        mauchly = _mauchly_test(matrix, warnings=warnings)

    correction_used = "none"
    corrected_numerator_df = numerator_df
    corrected_denominator_df = denominator_df
    corrected_p_value = p_value
    if level_count > 2 and sphericity_correction == "greenhouse_geisser":
        correction_used = "greenhouse_geisser"
    elif (
        level_count > 2
        and sphericity_correction == "auto"
        and mauchly is not None
        and mauchly[3] < level
    ):
        correction_used = "greenhouse_geisser"
    elif level_count > 2 and sphericity_correction == "auto" and mauchly is None:
        correction_used = "greenhouse_geisser"
        warnings.append("mauchly_undefined_auto_used_greenhouse_geisser")
    if correction_used == "greenhouse_geisser":
        if epsilon is None:
            raise ValueError(
                "Greenhouse-Geisser correction is undefined for these data"
            )
        corrected_numerator_df = numerator_df * epsilon
        corrected_denominator_df = denominator_df * epsilon
        corrected_p_value = _finite_probability(
            stats.f.sf(statistic, corrected_numerator_df, corrected_denominator_df),
            warnings=warnings,
        )

    mauchly_statistic, mauchly_chi_square, mauchly_df, mauchly_p = (
        mauchly if mauchly is not None else (None, None, None, None)
    )
    return RepeatedMeasuresAnovaResult(
        method="one_factor_repeated_measures_anova",
        statistic=statistic,
        numerator_df=numerator_df,
        denominator_df=denominator_df,
        p_value=p_value,
        alpha=level,
        significant=bool(p_value < level),
        mauchly_statistic=mauchly_statistic,
        mauchly_chi_square=mauchly_chi_square,
        mauchly_degrees_of_freedom=mauchly_df,
        mauchly_p_value=mauchly_p,
        greenhouse_geisser_epsilon=epsilon,
        corrected_numerator_df=corrected_numerator_df,
        corrected_denominator_df=corrected_denominator_df,
        corrected_p_value=corrected_p_value,
        correction_requested=sphericity_correction,
        correction_used=correction_used,
        partial_eta_squared=partial_eta_squared,
        generalized_eta_squared=generalized_eta_squared,
        subject_count=subject_count,
        levels=levels,
        level_summaries=tuple(
            _group_summary(matrix[:, index], within_level, level)
            for index, within_level in enumerate(levels)
        ),
        n_received=int(vector.size),
        n_analyzed=int(vector.size),
        warnings=tuple(dict.fromkeys(warnings)),
    )


def _bounded_finite_vector(
    values: Iterable[float], *, name: str, minimum_size: int
) -> np.ndarray:
    vector = finite_vector(values, name=name, minimum_size=minimum_size)
    max_obs = effective_max_rows(_MAX_OBSERVATIONS)
    if vector.size > max_obs:
        raise ValueError(f"{name} must contain at most {max_obs} values")
    return vector


def _categorical_vector(values: Iterable[str], *, name: str) -> tuple[str, ...]:
    normalized = tuple(values)
    max_obs = effective_max_rows(_MAX_OBSERVATIONS)
    if len(normalized) > max_obs:
        raise ValueError(f"{name} must contain at most {max_obs} values")
    if any(not isinstance(value, str) or value == "" for value in normalized):
        raise ValueError(f"{name} must contain only nonempty strings")
    return normalized


def _ordered_levels(
    labels: tuple[str, ...],
    requested: Iterable[str] | None,
    *,
    name: str,
    minimum: int,
    maximum: int,
) -> tuple[str, ...]:
    observed = tuple(dict.fromkeys(labels))
    if not minimum <= len(observed) <= maximum:
        raise ValueError(
            f"{name} must contain between {minimum} and {maximum} observed levels"
        )
    if requested is None:
        return observed
    levels = tuple(requested)
    if any(not isinstance(value, str) or value == "" for value in levels):
        raise ValueError(f"{name} level_order must contain only nonempty strings")
    if len(set(levels)) != len(levels) or set(levels) != set(observed):
        raise ValueError(
            f"{name} level_order must contain every observed level exactly once"
        )
    return levels


def _reference_level(
    requested: str | None, levels: tuple[str, ...], *, name: str
) -> str:
    if requested is None:
        return levels[0]
    if not isinstance(requested, str) or requested not in levels:
        raise ValueError(f"{name} must name an observed factor level")
    return requested


def _group_summary(sample: np.ndarray, level: str, alpha: float) -> GroupSummary:
    n = int(sample.size)
    mean = float(np.mean(sample))
    standard_deviation = float(np.std(sample, ddof=1))
    standard_error = standard_deviation / math.sqrt(n)
    critical = float(stats.t.ppf(1.0 - alpha / 2.0, n - 1))
    if not math.isfinite(critical):
        raise ValueError("alpha produces a non-finite confidence critical value")
    return GroupSummary(
        level=level,
        n=n,
        mean=mean,
        standard_deviation=standard_deviation,
        standard_error=standard_error,
        confidence_lower=mean - critical * standard_error,
        confidence_upper=mean + critical * standard_error,
    )


def _pairwise_comparisons(
    samples: tuple[np.ndarray, ...],
    levels: tuple[str, ...],
    *,
    method: str,
    alpha: float,
    warnings: list[str],
) -> tuple[PairwiseComparison, ...]:
    group_count = len(samples)
    pooled_variance = 0.0
    denominator_df = 0.0
    if method == "tukey_hsd":
        denominator_df = float(
            sum(int(sample.size) for sample in samples) - group_count
        )
        pooled_ss = sum(
            float(np.sum((sample - float(np.mean(sample))) ** 2)) for sample in samples
        )
        pooled_variance = pooled_ss / denominator_df
        if pooled_variance <= 0.0:
            raise ValueError(
                "Tukey HSD is undefined with zero pooled within-group variance"
            )
    comparisons: list[PairwiseComparison] = []
    for first_index in range(group_count - 1):
        for second_index in range(first_index + 1, group_count):
            first = samples[first_index]
            second = samples[second_index]
            difference = float(np.mean(first) - np.mean(second))
            if method == "tukey_hsd":
                standard_error = math.sqrt(
                    pooled_variance * (1.0 / first.size + 1.0 / second.size)
                )
                pair_df = denominator_df
            else:
                first_term = float(np.var(first, ddof=1) / first.size)
                second_term = float(np.var(second, ddof=1) / second.size)
                variance_sum = first_term + second_term
                if variance_sum <= 0.0:
                    raise ValueError(
                        "Games-Howell is undefined for a zero-variance pair"
                    )
                standard_error = math.sqrt(variance_sum)
                pair_df = variance_sum**2 / (
                    first_term**2 / (first.size - 1)
                    + second_term**2 / (second.size - 1)
                )
            pair_df = _positive_finite(pair_df, name="pairwise degrees of freedom")
            critical = float(
                stats.studentized_range.ppf(1.0 - alpha, group_count, pair_df)
            )
            if not math.isfinite(critical):
                raise ValueError(
                    "alpha produces a non-finite simultaneous confidence critical value"
                )
            range_standard_error = standard_error / math.sqrt(2.0)
            q_statistic = abs(difference) / range_standard_error
            adjusted_p = _finite_probability(
                stats.studentized_range.sf(q_statistic, group_count, pair_df),
                warnings=warnings,
            )
            comparisons.append(
                PairwiseComparison(
                    first_level=levels[first_index],
                    second_level=levels[second_index],
                    mean_difference=difference,
                    standard_error=standard_error,
                    degrees_of_freedom=pair_df,
                    confidence_lower=difference - critical * range_standard_error,
                    confidence_upper=difference + critical * range_standard_error,
                    adjusted_p_value=adjusted_p,
                    reject=bool(adjusted_p < alpha),
                    correction_method=method,
                )
            )
    return tuple(comparisons)


def _factor_matrix(
    labels: tuple[str, ...],
    levels: tuple[str, ...],
    reference: str,
    *,
    prefix: str,
    coding: str,
) -> tuple[np.ndarray, tuple[str, ...]]:
    encoded_levels = tuple(level for level in levels if level != reference)
    columns: list[np.ndarray] = []
    names: list[str] = []
    labels_array = np.asarray(labels, dtype=object)
    for encoded_level in encoded_levels:
        if coding == "treatment":
            column = (labels_array == encoded_level).astype(float)
        else:
            column = np.where(
                labels_array == encoded_level,
                1.0,
                np.where(labels_array == reference, -1.0, 0.0),
            )
        columns.append(column)
        names.append(f"{prefix}[{encoded_level}]")
    return np.column_stack(columns), tuple(names)


def _interaction_matrix(
    matrix_a: np.ndarray,
    names_a: tuple[str, ...],
    matrix_b: np.ndarray,
    names_b: tuple[str, ...],
) -> tuple[np.ndarray, tuple[str, ...]]:
    columns = []
    names = []
    for index_a, name_a in enumerate(names_a):
        for index_b, name_b in enumerate(names_b):
            columns.append(matrix_a[:, index_a] * matrix_b[:, index_b])
            names.append(f"{name_a}:{name_b}")
    return np.column_stack(columns), tuple(names)


def _fit_full_rank(values: np.ndarray, matrix: np.ndarray, *, name: str):
    rank = int(np.linalg.matrix_rank(matrix))
    if rank != matrix.shape[1]:
        raise ValueError(f"{name} is rank deficient or contains aliased terms")
    return sm.OLS(values, matrix, missing="raise", hasconst=True).fit()


def _ss_difference(reduced_fit: object, full_fit: object, values: np.ndarray) -> float:
    reduced_ss = float(np.sum(np.asarray(reduced_fit.resid, dtype=float) ** 2))  # type: ignore[attr-defined]
    full_ss = float(np.sum(np.asarray(full_fit.resid, dtype=float) ** 2))  # type: ignore[attr-defined]
    difference = reduced_ss - full_ss
    tolerance = _numeric_tolerance(values)
    if difference < -tolerance:
        raise ValueError("factorial sums of squares are numerically unstable")
    return max(0.0, difference)


def _factorial_row(
    term: str,
    term_ss: float,
    term_df: int,
    *,
    residual_ss: float,
    residual_mean_square: float,
    alpha: float,
    warnings: list[str],
) -> AnovaTableRow:
    mean_square = term_ss / term_df
    statistic = _finite_statistic(
        mean_square / residual_mean_square, name=f"{term} F statistic"
    )
    residual_df = residual_ss / residual_mean_square
    p_value = _finite_probability(
        stats.f.sf(statistic, term_df, residual_df), warnings=warnings
    )
    effect = _bounded_effect(term_ss / (term_ss + residual_ss))
    return AnovaTableRow(
        term=term,
        degrees_of_freedom=float(term_df),
        sum_of_squares=term_ss,
        mean_square=mean_square,
        f_statistic=statistic,
        p_value=p_value,
        partial_eta_squared=effect,
        reject=bool(p_value < alpha),
    )


def _cell_summaries(
    values: np.ndarray,
    labels_a: tuple[str, ...],
    labels_b: tuple[str, ...],
    levels_a: tuple[str, ...],
    levels_b: tuple[str, ...],
) -> tuple[CellSummary, ...]:
    array_a = np.asarray(labels_a)
    array_b = np.asarray(labels_b)
    summaries = []
    for level_a in levels_a:
        for level_b in levels_b:
            sample = values[(array_a == level_a) & (array_b == level_b)]
            n = int(sample.size)
            std = float(np.std(sample, ddof=1)) if n >= 2 else None
            se = (std / math.sqrt(n)) if std is not None else None
            summaries.append(
                CellSummary(
                    factor_a_level=level_a,
                    factor_b_level=level_b,
                    n=n,
                    mean=float(np.mean(sample)),
                    std=std,
                    se=se,
                )
            )
    return tuple(summaries)


def _marginal_summaries(
    values: np.ndarray,
    labels_a: tuple[str, ...],
    labels_b: tuple[str, ...],
    levels_a: tuple[str, ...],
    levels_b: tuple[str, ...],
) -> tuple[MarginalSummary, ...]:
    summaries = []
    for factor, labels, levels in (
        ("factor_a", np.asarray(labels_a), levels_a),
        ("factor_b", np.asarray(labels_b), levels_b),
    ):
        for factor_level in levels:
            sample = values[labels == factor_level]
            n = int(sample.size)
            std = float(np.std(sample, ddof=1)) if n >= 2 else None
            se = (std / math.sqrt(n)) if std is not None else None
            summaries.append(
                MarginalSummary(
                    factor=factor,
                    level=factor_level,
                    n=n,
                    mean=float(np.mean(sample)),
                    std=std,
                    se=se,
                )
            )
    return tuple(summaries)


def _greenhouse_geisser_epsilon(matrix: np.ndarray) -> float:
    level_count = matrix.shape[1]
    covariance = np.cov(matrix, rowvar=False, ddof=1)
    centering = np.eye(level_count) - np.ones((level_count, level_count)) / level_count
    projected = centering @ covariance @ centering
    numerator = float(np.trace(projected) ** 2)
    denominator = float((level_count - 1) * np.trace(projected @ projected))
    if denominator <= 0.0 or not math.isfinite(numerator / denominator):
        raise ValueError("Greenhouse-Geisser epsilon is undefined for these data")
    epsilon = numerator / denominator
    return float(np.clip(epsilon, 1.0 / (level_count - 1), 1.0))


def _mauchly_test(
    matrix: np.ndarray, *, warnings: list[str]
) -> tuple[float, float, float, float] | None:
    subject_count, level_count = matrix.shape
    covariance = np.cov(matrix, rowvar=False, ddof=1)
    centering = np.eye(level_count) - np.ones((level_count, level_count)) / level_count
    eigenvalues = np.linalg.eigvalsh(centering @ covariance @ centering)
    dimension = level_count - 1
    tolerance = np.finfo(float).eps * max(1.0, float(np.max(eigenvalues))) * dimension
    nonzero = eigenvalues[eigenvalues > tolerance]
    if nonzero.size != dimension:
        warnings.append("mauchly_test_undefined_singular_covariance")
        return None
    mean_eigenvalue = float(np.mean(nonzero))
    statistic = float(np.prod(nonzero) / mean_eigenvalue**dimension)
    statistic = float(np.clip(statistic, np.finfo(float).tiny, 1.0))
    correction = 1.0 - (2.0 * dimension**2 + dimension + 2.0) / (
        6.0 * dimension * (subject_count - 1)
    )
    if correction <= 0.0:
        warnings.append("mauchly_test_undefined_insufficient_subjects")
        return None
    degrees_of_freedom = float(dimension * (dimension + 1) / 2.0 - 1.0)
    chi_square = float(-(subject_count - 1) * correction * math.log(statistic))
    first_tail = float(stats.chi2.sf(chi_square, degrees_of_freedom))
    second_tail = float(stats.chi2.sf(chi_square, degrees_of_freedom + 4.0))
    second_order_weight = (
        (dimension + 2)
        * (dimension - 1)
        * (dimension - 2)
        * (2 * dimension**3 + 6 * dimension**2 + 3 * level_count + 2)
        / (288 * ((subject_count - 1) * dimension * correction) ** 2)
    )
    p_value = _finite_probability(
        first_tail + second_order_weight * (second_tail - first_tail),
        warnings=warnings,
    )
    return statistic, chi_square, degrees_of_freedom, p_value


def _numeric_tolerance(values: np.ndarray) -> float:
    scale = max(1.0, float(np.max(np.abs(values))))
    return np.finfo(float).eps * scale**2 * max(1, int(values.size)) * 64.0


def _finite_statistic(value: object, *, name: str) -> float:
    result = float(value)  # type: ignore[arg-type]
    if not math.isfinite(result) or result < 0.0:
        raise ValueError(f"{name} is undefined or non-finite for the supplied data")
    return result


def _positive_finite(value: object, *, name: str) -> float:
    result = float(value)  # type: ignore[arg-type]
    if not math.isfinite(result) or result <= 0.0:
        raise ValueError(f"{name} must be positive and finite")
    return result


def _finite_probability(value: object, *, warnings: list[str]) -> float:
    result = float(value)  # type: ignore[arg-type]
    if not math.isfinite(result):
        raise ValueError("backend returned a non-finite p-value")
    if result <= 0.0:
        warnings.append("p_value_underflow")
        return float(np.nextafter(0.0, 1.0))
    return float(np.clip(result, 0.0, 1.0))


def _bounded_effect(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("effect size is non-finite")
    return float(np.clip(value, 0.0, 1.0))


__all__ = [
    "AnovaTableRow",
    "CellSummary",
    "FactorialAnovaResult",
    "GroupSummary",
    "MarginalSummary",
    "OneWayAnovaResult",
    "PairwiseComparison",
    "RepeatedMeasuresAnovaResult",
    "ResidualDiagnostics",
    "factorial_anova",
    "one_way_anova",
    "repeated_measures_anova",
]
