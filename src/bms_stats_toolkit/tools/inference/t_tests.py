from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import math

import numpy as np
from scipy import stats

from bms_stats_toolkit.tools._validation import (
    finite_scalar,
    finite_vector,
    significance_level,
)


@dataclass(frozen=True, slots=True)
class TTestResult:
    method: str
    statistic: float
    p_value: float
    alpha: float
    significant: bool
    estimates: Mapping[str, float]
    sample_sizes: tuple[int, ...]
    effect_size: float
    effect_size_method: str
    method_version: str = "1.0.0"


def _finite_test_output(statistic: float, p_value: float) -> tuple[float, float]:
    statistic_value = float(statistic)
    p_value_value = float(p_value)
    if not math.isfinite(statistic_value) or not math.isfinite(p_value_value):
        raise ValueError("t-test is undefined for the supplied zero-variance data")
    return statistic_value, p_value_value


def one_sample_t(
    values: Iterable[float],
    *,
    population_mean: float,
    alpha: float = 0.05,
) -> TTestResult:
    vector = finite_vector(values, name="values", minimum_size=2)
    reference = finite_scalar(population_mean, name="population_mean")
    level = significance_level(alpha)
    sample_sigma = float(np.std(vector, ddof=1))
    if sample_sigma <= 0.0:
        raise ValueError("t-test is undefined for zero-variance data")
    result = stats.ttest_1samp(vector, reference)
    statistic, p_value = _finite_test_output(result.statistic, result.pvalue)
    sample_mean = float(np.mean(vector))
    return TTestResult(
        method="scipy_one_sample_t",
        statistic=statistic,
        p_value=p_value,
        alpha=level,
        significant=bool(p_value < level),
        estimates={"sample_mean": sample_mean, "population_mean": reference},
        sample_sizes=(int(vector.size),),
        effect_size=(sample_mean - reference) / sample_sigma,
        effect_size_method="cohen_dz_one_sample",
    )


def welch_t(
    group1: Iterable[float],
    group2: Iterable[float],
    *,
    alpha: float = 0.05,
) -> TTestResult:
    first = finite_vector(group1, name="group1", minimum_size=2)
    second = finite_vector(group2, name="group2", minimum_size=2)
    level = significance_level(alpha)
    first_variance = float(np.var(first, ddof=1))
    second_variance = float(np.var(second, ddof=1))
    pooled_denominator = int(first.size + second.size - 2)
    pooled_sigma = math.sqrt(
        (
            (int(first.size) - 1) * first_variance
            + (int(second.size) - 1) * second_variance
        )
        / pooled_denominator
    )
    if pooled_sigma <= 0.0:
        raise ValueError("t-test is undefined for zero-variance data")
    result = stats.ttest_ind(first, second, equal_var=False)
    statistic, p_value = _finite_test_output(result.statistic, result.pvalue)
    mean1 = float(np.mean(first))
    mean2 = float(np.mean(second))
    return TTestResult(
        method="scipy_welch_t",
        statistic=statistic,
        p_value=p_value,
        alpha=level,
        significant=bool(p_value < level),
        estimates={"mean_group1": mean1, "mean_group2": mean2},
        sample_sizes=(int(first.size), int(second.size)),
        effect_size=(mean1 - mean2) / pooled_sigma,
        effect_size_method="cohen_d_pooled_standard_deviation",
    )


def paired_t(
    before: Iterable[float],
    after: Iterable[float],
    *,
    alpha: float = 0.05,
    before_label: str | None = None,
    after_label: str | None = None,
) -> TTestResult:
    _ = (before_label, after_label)
    first = finite_vector(before, name="before", minimum_size=2)
    second = finite_vector(after, name="after", minimum_size=2)
    if first.size != second.size:
        raise ValueError("before and after must have equal length")
    level = significance_level(alpha)
    differences = first - second
    difference_sigma = float(np.std(differences, ddof=1))
    if difference_sigma <= 0.0:
        raise ValueError("t-test is undefined for zero-variance paired differences")
    result = stats.ttest_rel(first, second)
    statistic, p_value = _finite_test_output(result.statistic, result.pvalue)
    mean_before = float(np.mean(first))
    mean_after = float(np.mean(second))
    mean_difference = float(np.mean(differences))
    return TTestResult(
        method="scipy_paired_t",
        statistic=statistic,
        p_value=p_value,
        alpha=level,
        significant=bool(p_value < level),
        estimates={
            "mean_before": mean_before,
            "mean_after": mean_after,
            "mean_difference": mean_difference,
        },
        sample_sizes=(int(first.size),),
        effect_size=mean_difference / difference_sigma,
        effect_size_method="cohen_dz_paired",
    )
