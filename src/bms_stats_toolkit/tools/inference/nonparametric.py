from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
import math

import numpy as np
from scipy import stats
from statsmodels.stats.multitest import multipletests

from bms_stats_toolkit.tools._validation import (
    effective_max_rows,
    finite_vector,
    significance_level,
)

_MAX_OBSERVATIONS = 10_000
_MAX_PLOT_PAIRS = 500
_VALID_ALTERNATIVES = {"two_sided", "less", "greater"}
_VALID_METHODS = {"auto", "exact", "asymptotic"}


@dataclass(frozen=True, slots=True)
class GroupRankSummary:
    level: str
    n: int
    median: float
    iqr: float
    mean_rank: float


@dataclass(frozen=True, slots=True)
class TwoGroupSummary:
    n: int
    median: float
    iqr: float


@dataclass(frozen=True, slots=True)
class MannWhitneyResult:
    statistic: float
    p_value: float
    alpha: float
    significant: bool
    rank_biserial_correlation: float
    cliffs_delta: float
    group1: TwoGroupSummary
    group2: TwoGroupSummary
    sample_sizes: tuple[int, int]
    method_used: str
    ties_present: bool
    alternative: str
    sign_convention: str
    warnings: tuple[str, ...]
    n_received: int
    n_analyzed: int
    method: str = field(default="scipy_mann_whitney_u", init=False)
    method_version: str = field(default="1.0.0", init=False)


@dataclass(frozen=True, slots=True)
class WilcoxonResult:
    statistic: float
    p_value: float
    alpha: float
    significant: bool
    positive_rank_sum: float
    negative_rank_sum: float
    rank_biserial_correlation: float
    matched_pair_count: int
    zero_difference_count: int
    median_paired_difference: float
    method_used: str
    zero_method: str
    ties_present: bool
    alternative: str
    sign_convention: str
    warnings: tuple[str, ...]
    n_received: int
    n_analyzed: int
    plot_pairs: list[dict[str, object]] | None = None
    plot_pairs_delta_convention: str = "after minus before"
    method: str = field(default="scipy_wilcoxon_signed_rank", init=False)
    method_version: str = field(default="1.0.0", init=False)


@dataclass(frozen=True, slots=True)
class DunnComparison:
    first_level: str
    second_level: str
    mean_rank_difference: float
    z_statistic: float
    p_value: float
    adjusted_p_value: float
    reject: bool
    correction: str = "holm"
    sign_convention: str = "first level minus second level"


@dataclass(frozen=True, slots=True)
class KruskalWallisResult:
    statistic: float
    degrees_of_freedom: int
    tie_correction: float
    p_value: float
    alpha: float
    significant: bool
    epsilon_squared: float
    levels: tuple[str, ...]
    groups: tuple[GroupRankSummary, ...]
    pairwise: tuple[DunnComparison, ...]
    post_hoc: str
    warnings: tuple[str, ...]
    n_received: int
    n_analyzed: int
    method: str = field(default="scipy_kruskal_wallis", init=False)
    method_version: str = field(default="1.0.0", init=False)


def _bounded_vector(values: Iterable[float], *, name: str) -> np.ndarray:
    vector = finite_vector(values, name=name, minimum_size=2)
    max_obs = effective_max_rows(_MAX_OBSERVATIONS)
    if vector.size > max_obs:
        raise ValueError(f"{name} must contain at most {max_obs} values")
    return vector


def _alternative(value: str) -> tuple[str, str]:
    if value not in _VALID_ALTERNATIVES:
        raise ValueError("alternative must be one of: two_sided, less, greater")
    return value, "two-sided" if value == "two_sided" else value


def _method(value: str) -> str:
    if value not in _VALID_METHODS:
        raise ValueError("method must be one of: auto, exact, asymptotic")
    return value


def _ties_present(values: np.ndarray) -> bool:
    return bool(np.unique(values).size != values.size)


def _truthful_p_value(value: float, warnings: list[str]) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("rank-test p-value is undefined for the supplied data")
    if result == 0.0:
        warnings.append(
            "p-value underflowed in the backend and is reported as the smallest "
            "positive finite float"
        )
        return float(np.nextafter(0.0, 1.0))
    return result


def _two_group_summary(values: np.ndarray) -> TwoGroupSummary:
    return TwoGroupSummary(
        n=int(values.size),
        median=float(np.median(values)),
        iqr=float(stats.iqr(values)),
    )


def mann_whitney_u(
    group1: Iterable[float],
    group2: Iterable[float],
    *,
    alternative: str = "two_sided",
    method: str = "auto",
    alpha: float = 0.05,
) -> MannWhitneyResult:
    first = _bounded_vector(group1, name="group1")
    second = _bounded_vector(group2, name="group2")
    requested_method = _method(method)
    declared_alternative, scipy_alternative = _alternative(alternative)
    level = significance_level(alpha)
    ties = _ties_present(np.concatenate((first, second)))
    warnings: list[str] = []

    if requested_method == "exact" and ties:
        raise ValueError(
            "exact Mann-Whitney calculation is invalid when ties are present"
        )
    if requested_method == "auto":
        if min(first.size, second.size) <= 8 and not ties:
            method_used = "exact"
            warnings.append(
                "auto selected exact because the smaller sample has at most 8 "
                "observations and no ties are present"
            )
        else:
            method_used = "asymptotic"
            reason = (
                "ties are present" if ties else "both samples exceed 8 observations"
            )
            warnings.append(f"auto selected asymptotic because {reason}")
    else:
        method_used = requested_method
    if ties:
        warnings.append("pooled observations contain tied ranks")

    result = stats.mannwhitneyu(
        first,
        second,
        alternative=scipy_alternative,
        method=method_used,
    )
    statistic = float(result.statistic)
    p_value = _truthful_p_value(float(result.pvalue), warnings)
    effect = 2.0 * statistic / float(first.size * second.size) - 1.0
    n_total = int(first.size + second.size)
    return MannWhitneyResult(
        statistic=statistic,
        p_value=p_value,
        alpha=level,
        significant=bool(p_value < level),
        rank_biserial_correlation=effect,
        cliffs_delta=effect,
        group1=_two_group_summary(first),
        group2=_two_group_summary(second),
        sample_sizes=(int(first.size), int(second.size)),
        method_used=method_used,
        ties_present=ties,
        alternative=declared_alternative,
        sign_convention="group1 minus group2",
        warnings=tuple(warnings),
        n_received=n_total,
        n_analyzed=n_total,
    )


def _signed_rank_sums(
    differences: np.ndarray, *, zero_method: str
) -> tuple[float, float]:
    if zero_method == "wilcox":
        ranked_differences = differences[differences != 0.0]
        ranks = stats.rankdata(np.abs(ranked_differences))
        positive = float(np.sum(ranks[ranked_differences > 0.0]))
        negative = float(np.sum(ranks[ranked_differences < 0.0]))
        return positive, negative

    ranks = stats.rankdata(np.abs(differences))
    positive = float(np.sum(ranks[differences > 0.0]))
    negative = float(np.sum(ranks[differences < 0.0]))
    return positive, negative


def _parse_pair_labels(
    pair_labels: Sequence[str] | np.ndarray | None, *, expected_length: int
) -> list[str] | None:
    if pair_labels is None:
        return None
    if isinstance(pair_labels, np.ndarray):
        if pair_labels.ndim != 1:
            raise ValueError("pair_labels must be a 1D sequence of nonempty strings")
        items = pair_labels.tolist()
    elif isinstance(pair_labels, Sequence) and not isinstance(
        pair_labels, (str, bytes)
    ):
        items = list(pair_labels)
    else:
        raise ValueError("pair_labels must be a sequence of nonempty strings")
    if len(items) != expected_length:
        raise ValueError("pair_labels must have equal length to before and after")
    parsed: list[str] = []
    for item in items:
        if not isinstance(item, str) or item == "":
            raise ValueError("pair_labels must contain nonempty string labels")
        parsed.append(item)
    return parsed


def wilcoxon_signed_rank(
    before: Iterable[float],
    after: Iterable[float],
    *,
    alternative: str = "two_sided",
    zero_method: str = "wilcox",
    method: str = "auto",
    alpha: float = 0.05,
    pair_labels: Sequence[str] | np.ndarray | None = None,
    before_label: str | None = None,
    after_label: str | None = None,
) -> WilcoxonResult:
    _ = (before_label, after_label)
    first = _bounded_vector(before, name="before")
    second = _bounded_vector(after, name="after")
    if first.size != second.size:
        raise ValueError("before and after must have equal length")
    parsed_pair_labels = _parse_pair_labels(
        pair_labels, expected_length=int(first.size)
    )
    if zero_method not in {"wilcox", "pratt"}:
        raise ValueError("zero_method must be one of: wilcox, pratt")
    requested_method = _method(method)
    declared_alternative, scipy_alternative = _alternative(alternative)
    level = significance_level(alpha)

    differences = first - second
    zero_count = int(np.count_nonzero(differences == 0.0))
    nonzero_absolute = np.abs(differences[differences != 0.0])
    if nonzero_absolute.size == 0:
        raise ValueError(
            "all paired differences are zero; signed-rank inference is undefined"
        )
    ties = _ties_present(nonzero_absolute)
    warnings: list[str] = []
    if requested_method == "exact" and zero_count:
        raise ValueError("exact Wilcoxon calculation is invalid with zero differences")
    if requested_method == "exact" and ties:
        raise ValueError(
            "exact Wilcoxon calculation is invalid with tied absolute differences"
        )

    if requested_method == "auto":
        if first.size <= 50 and zero_count == 0 and not ties:
            method_used = "exact"
            warnings.append(
                "auto selected exact because there are at most 50 pairs and no "
                "zeros or tied absolute differences"
            )
        else:
            method_used = "asymptotic"
            reasons = []
            if first.size > 50:
                reasons.append("there are more than 50 pairs")
            if zero_count:
                reasons.append("zero differences are present")
            if ties:
                reasons.append("tied absolute differences are present")
            warnings.append(f"auto selected asymptotic because {' and '.join(reasons)}")
    else:
        method_used = requested_method
    if zero_count:
        warnings.append(f"{zero_count} paired difference(s) are zero")
    if ties:
        warnings.append("nonzero absolute paired differences contain tied ranks")

    result = stats.wilcoxon(
        differences,
        zero_method=zero_method,
        correction=False,
        alternative=scipy_alternative,
        method=method_used,
    )
    positive, negative = _signed_rank_sums(differences, zero_method=zero_method)
    rank_total = positive + negative
    if rank_total <= 0.0:
        raise ValueError("signed-rank effect is undefined for the supplied differences")
    p_value = _truthful_p_value(float(result.pvalue), warnings)
    n_pairs = int(first.size)
    if n_pairs <= _MAX_PLOT_PAIRS:
        pair_indices = range(n_pairs)
    else:
        pair_indices = [
            int(idx)
            for idx in np.linspace(0, n_pairs - 1, _MAX_PLOT_PAIRS, dtype=np.int64)
        ]
    plot_pairs: list[dict[str, object]] = [
        {
            "label": (
                parsed_pair_labels[idx]
                if parsed_pair_labels is not None
                else f"Pair {idx + 1}"
            ),
            "before": float(first[idx]),
            "after": float(second[idx]),
            "delta": float(second[idx] - first[idx]),
        }
        for idx in pair_indices
    ]
    return WilcoxonResult(
        statistic=float(result.statistic),
        p_value=p_value,
        alpha=level,
        significant=bool(p_value < level),
        positive_rank_sum=positive,
        negative_rank_sum=negative,
        rank_biserial_correlation=(positive - negative) / rank_total,
        matched_pair_count=n_pairs,
        zero_difference_count=zero_count,
        median_paired_difference=float(np.median(differences)),
        method_used=method_used,
        zero_method=zero_method,
        ties_present=ties,
        alternative=declared_alternative,
        sign_convention="before minus after",
        warnings=tuple(warnings),
        n_received=n_pairs,
        n_analyzed=n_pairs,
        plot_pairs=plot_pairs,
        plot_pairs_delta_convention="after minus before",
    )


def _ordered_levels(
    groups: Sequence[object], level_order: Sequence[str] | None
) -> tuple[str, ...]:
    if any(not isinstance(group, str) or not group for group in groups):
        raise ValueError("groups must contain nonempty string labels")
    observed = tuple(dict.fromkeys(groups))
    if level_order is None:
        return observed  # type: ignore[return-value]
    supplied = tuple(level_order)
    if (
        len(supplied) != len(set(supplied))
        or any(not isinstance(level, str) or not level for level in supplied)
        or set(supplied) != set(observed)
    ):
        raise ValueError("level_order must contain every observed group exactly once")
    return supplied


def kruskal_wallis(
    values: Iterable[float],
    groups: Sequence[str],
    *,
    alpha: float = 0.05,
    level_order: Sequence[str] | None = None,
    post_hoc: str = "dunn_holm",
) -> KruskalWallisResult:
    outcome = _bounded_vector(values, name="values")
    group_values = tuple(groups)
    if outcome.size != len(group_values):
        raise ValueError("values and groups must have the same length")
    levels = _ordered_levels(group_values, level_order)
    if not 2 <= len(levels) <= 100:
        raise ValueError("groups must contain between 2 and 100 observed levels")
    if post_hoc not in {"none", "dunn_holm"}:
        raise ValueError("post_hoc must be one of: none, dunn_holm")
    level = significance_level(alpha)
    if float(np.ptp(outcome)) <= 0.0:
        raise ValueError("values must vary for Kruskal-Wallis inference")

    masks = [np.asarray([group == name for group in group_values]) for name in levels]
    samples = [outcome[mask] for mask in masks]
    if any(sample.size < 2 for sample in samples):
        raise ValueError("every group must contain at least two observations")

    pooled_ranks = stats.rankdata(outcome)
    _, tie_counts = np.unique(outcome, return_counts=True)
    tie_sum = float(np.sum(tie_counts**3 - tie_counts))
    n_total = int(outcome.size)
    tie_correction = 1.0 - tie_sum / float(n_total**3 - n_total)
    if tie_correction <= 0.0:
        raise ValueError(
            "Kruskal-Wallis inference is undefined when every value is tied"
        )

    result = stats.kruskal(*samples)
    statistic = float(result.statistic)
    warnings: list[str] = []
    if tie_sum > 0.0:
        warnings.append(
            "pooled observations contain tied ranks; tie correction was applied"
        )
    p_value = _truthful_p_value(float(result.pvalue), warnings)
    group_summaries = tuple(
        GroupRankSummary(
            level=name,
            n=int(sample.size),
            median=float(np.median(sample)),
            iqr=float(stats.iqr(sample)),
            mean_rank=float(np.mean(pooled_ranks[mask])),
        )
        for name, sample, mask in zip(levels, samples, masks, strict=True)
    )

    comparisons: list[DunnComparison] = []
    if post_hoc == "dunn_holm":
        rank_variance = n_total * (n_total + 1.0) / 12.0 - tie_sum / (
            12.0 * (n_total - 1.0)
        )
        raw_rows: list[tuple[int, int, float, float, float]] = []
        for first_index in range(len(levels)):
            for second_index in range(first_index + 1, len(levels)):
                first_summary = group_summaries[first_index]
                second_summary = group_summaries[second_index]
                difference = first_summary.mean_rank - second_summary.mean_rank
                standard_error = math.sqrt(
                    rank_variance * (1.0 / first_summary.n + 1.0 / second_summary.n)
                )
                z_value = difference / standard_error
                raw_p = float(2.0 * stats.norm.sf(abs(z_value)))
                raw_rows.append((first_index, second_index, difference, z_value, raw_p))
        reject, adjusted, _, _ = multipletests(
            [row[4] for row in raw_rows], alpha=level, method="holm"
        )
        comparisons = [
            DunnComparison(
                first_level=levels[row[0]],
                second_level=levels[row[1]],
                mean_rank_difference=row[2],
                z_statistic=row[3],
                p_value=row[4],
                adjusted_p_value=float(adjusted[index]),
                reject=bool(reject[index]),
            )
            for index, row in enumerate(raw_rows)
        ]

    degrees_of_freedom = len(levels) - 1
    epsilon_squared = max(
        0.0,
        (statistic - len(levels) + 1.0) / (n_total - len(levels)),
    )
    return KruskalWallisResult(
        statistic=statistic,
        degrees_of_freedom=degrees_of_freedom,
        tie_correction=tie_correction,
        p_value=p_value,
        alpha=level,
        significant=bool(p_value < level),
        epsilon_squared=epsilon_squared,
        levels=levels,
        groups=group_summaries,
        pairwise=tuple(comparisons),
        post_hoc=post_hoc,
        warnings=tuple(warnings),
        n_received=n_total,
        n_analyzed=n_total,
    )
