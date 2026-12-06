from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
import itertools
import math
import warnings as python_warnings

import numpy as np
from scipy import stats

from bms_stats_toolkit.tools._validation import (
    effective_max_rows,
    finite_vector,
    significance_level,
)

_MAX_OBSERVATIONS = 10_000
_MAX_RESAMPLES = 50_000
_MAX_RESAMPLING_WORK = 10_000_000
_EXACT_STATE_THRESHOLD = 50_000
_VALID_ALTERNATIVES = {"two_sided", "less", "greater"}
_VALID_STATISTICS = {"mean", "median", "mean_difference", "median_difference"}
_VALID_INTERVAL_METHODS = {"bca", "percentile", "basic"}
_QUANTILE_PROBABILITIES = (0.0, 0.025, 0.25, 0.5, 0.75, 0.975, 1.0)


@dataclass(frozen=True, slots=True)
class DistributionSummary:
    quantile_probabilities: tuple[float, ...]
    quantile_values: tuple[float, ...]
    histogram_edges: tuple[float, ...]
    histogram_counts: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PermutationTestResult:
    observed_statistic: float
    p_value: float
    alpha: float
    significant: bool
    alternative: str
    statistic_name: str
    paired: bool
    mode: str
    requested_resamples: int
    resample_count: int
    seed: int
    bit_generator: str
    monte_carlo_standard_error: float | None
    effect_direction: str
    distribution: DistributionSummary
    warnings: tuple[str, ...]
    n_received: int
    n_analyzed: int
    method: str = field(default="deterministic_permutation_test", init=False)
    method_version: str = field(default="1.0.0", init=False)


@dataclass(frozen=True, slots=True)
class BootstrapIntervalResult:
    point_estimate: float
    confidence_interval: tuple[float, float]
    confidence_level: float
    alpha: float
    statistic_name: str
    paired: bool
    interval_method: str
    resample_count: int
    seed: int
    bit_generator: str
    bootstrap_standard_error: float
    effect_direction: str
    distribution: DistributionSummary
    warnings: tuple[str, ...]
    n_received: int
    n_analyzed: int
    method: str = field(default="scipy_bootstrap_interval", init=False)
    method_version: str = field(default="1.0.0", init=False)


def _bounded_vector(values: Iterable[float], *, name: str) -> np.ndarray:
    vector = finite_vector(values, name=name, minimum_size=2)
    max_obs = effective_max_rows(_MAX_OBSERVATIONS)
    if vector.size > max_obs:
        raise ValueError(f"{name} must contain at most {max_obs} values")
    return vector


def _integer_parameter(value: int, *, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"{name} must be an integer")
    result = int(value)
    if not minimum <= result <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return result


def _seed(value: int) -> int:
    return _integer_parameter(value, name="seed", minimum=0, maximum=2**128 - 1)


def _resamples(value: int) -> int:
    return _integer_parameter(
        value,
        name="n_resamples",
        minimum=2,
        maximum=_MAX_RESAMPLES,
    )


def _validate_shape(
    sample1: Iterable[float],
    sample2: Iterable[float] | None,
    *,
    paired: bool,
    statistic: str,
) -> tuple[np.ndarray, np.ndarray | None]:
    if not isinstance(paired, bool):
        raise ValueError("paired must be a boolean")
    if statistic not in _VALID_STATISTICS:
        raise ValueError(
            "statistic must be one of: mean, median, mean_difference, median_difference"
        )
    first = _bounded_vector(sample1, name="sample1")
    if sample2 is None:
        if paired:
            raise ValueError("paired requires sample2")
        if statistic not in {"mean", "median"}:
            raise ValueError("one-sample resampling requires statistic mean or median")
        return first, None

    second = _bounded_vector(sample2, name="sample2")
    if statistic not in {"mean_difference", "median_difference"}:
        raise ValueError(
            "two-sample resampling requires statistic mean_difference or "
            "median_difference"
        )
    if paired and first.size != second.size:
        raise ValueError("paired samples must have equal length")
    return first, second


def _statistic(values: np.ndarray, statistic: str) -> float:
    if statistic in {"mean", "mean_difference"}:
        return float(np.mean(values))
    return float(np.median(values))


def _observed(
    first: np.ndarray,
    second: np.ndarray | None,
    statistic: str,
    *,
    paired: bool,
) -> float:
    if second is None:
        return _statistic(first, statistic)
    if paired:
        return _statistic(first - second, statistic)
    return _statistic(first, statistic) - _statistic(second, statistic)


def _state_space(first_size: int, second_size: int | None, paired: bool) -> int:
    if second_size is None or paired:
        if first_size > int(math.log2(_EXACT_STATE_THRESHOLD)):
            return _EXACT_STATE_THRESHOLD + 1
        return 2**first_size
    return math.comb(first_size + second_size, first_size)


def _admit_work(rows: int, n_resamples: int, *, exact: bool) -> None:
    if not exact and rows * n_resamples > _MAX_RESAMPLING_WORK:
        raise ValueError(
            "rows × n_resamples must not exceed 10,000,000 for Monte Carlo resampling"
        )


def _exact_null_distribution(
    first: np.ndarray,
    second: np.ndarray | None,
    *,
    paired: bool,
    statistic: str,
) -> np.ndarray:
    if second is None:
        return np.asarray(
            [
                _statistic(first * np.asarray(signs, dtype=float), statistic)
                for signs in itertools.product((-1.0, 1.0), repeat=first.size)
            ],
            dtype=float,
        )
    if paired:
        differences = first - second
        return np.asarray(
            [
                _statistic(differences * np.asarray(signs, dtype=float), statistic)
                for signs in itertools.product((-1.0, 1.0), repeat=first.size)
            ],
            dtype=float,
        )

    pooled = np.concatenate((first, second))
    all_indices = np.arange(pooled.size)
    null_values = []
    for selected in itertools.combinations(range(pooled.size), first.size):
        selected_array = np.fromiter(selected, dtype=int)
        mask = np.ones(pooled.size, dtype=bool)
        mask[selected_array] = False
        null_values.append(
            _statistic(pooled[selected_array], statistic)
            - _statistic(pooled[all_indices[mask]], statistic)
        )
    return np.asarray(null_values, dtype=float)


def _monte_carlo_null_distribution(
    first: np.ndarray,
    second: np.ndarray | None,
    *,
    paired: bool,
    statistic: str,
    n_resamples: int,
    rng: np.random.Generator,
) -> np.ndarray:
    null_values = np.empty(n_resamples, dtype=float)
    if second is None or paired:
        values = first if second is None else first - second
        for index in range(n_resamples):
            signs = rng.integers(0, 2, size=values.size, dtype=np.int8) * 2 - 1
            null_values[index] = _statistic(values * signs, statistic)
        return null_values

    pooled = np.concatenate((first, second))
    first_size = first.size
    for index in range(n_resamples):
        permuted = rng.permutation(pooled)
        null_values[index] = _statistic(permuted[:first_size], statistic) - _statistic(
            permuted[first_size:], statistic
        )
    return null_values


def _permutation_p_value(
    null_distribution: np.ndarray,
    observed: float,
    alternative: str,
    *,
    exact: bool,
) -> float:
    tolerance = max(1.0, abs(observed)) * 1e-14
    adjustment = 0 if exact else 1
    denominator = null_distribution.size + adjustment
    less = (
        int(np.count_nonzero(null_distribution <= observed + tolerance)) + adjustment
    ) / denominator
    greater = (
        int(np.count_nonzero(null_distribution >= observed - tolerance)) + adjustment
    ) / denominator
    if alternative == "greater":
        return greater
    if alternative == "less":
        return less
    return min(1.0, 2.0 * min(less, greater))


def _distribution_summary(values: np.ndarray) -> DistributionSummary:
    if values.ndim != 1 or values.size == 0 or not np.all(np.isfinite(values)):
        raise ValueError("resampled statistics must form a nonempty finite vector")
    bin_count = min(30, max(1, int(math.ceil(math.sqrt(values.size)))))
    counts, edges = np.histogram(values, bins=bin_count)
    quantiles = np.quantile(values, _QUANTILE_PROBABILITIES)
    return DistributionSummary(
        quantile_probabilities=_QUANTILE_PROBABILITIES,
        quantile_values=tuple(float(value) for value in quantiles),
        histogram_edges=tuple(float(value) for value in edges),
        histogram_counts=tuple(int(value) for value in counts),
    )


def permutation_test(
    sample1: Iterable[float],
    sample2: Iterable[float] | None = None,
    *,
    paired: bool = False,
    statistic: str = "mean",
    alternative: str = "two_sided",
    n_resamples: int = 9_999,
    seed: int = 0,
    alpha: float = 0.05,
) -> PermutationTestResult:
    first, second = _validate_shape(
        sample1,
        sample2,
        paired=paired,
        statistic=statistic,
    )
    if alternative not in _VALID_ALTERNATIVES:
        raise ValueError("alternative must be one of: two_sided, less, greater")
    requested_resamples = _resamples(n_resamples)
    persisted_seed = _seed(seed)
    level = significance_level(alpha)
    state_space = _state_space(
        int(first.size), None if second is None else int(second.size), paired
    )
    exact = state_space <= _EXACT_STATE_THRESHOLD
    rows = int(first.size + (0 if second is None else second.size))
    _admit_work(rows, requested_resamples, exact=exact)

    observed = _observed(first, second, statistic, paired=paired)
    result_warnings: list[str] = []
    if exact:
        mode = "exact"
        null_distribution = _exact_null_distribution(
            first,
            second,
            paired=paired,
            statistic=statistic,
        )
        p_value = _permutation_p_value(
            null_distribution, observed, alternative, exact=True
        )
        monte_carlo_standard_error = None
    else:
        mode = "monte_carlo"
        rng = np.random.Generator(np.random.PCG64(persisted_seed))
        null_distribution = _monte_carlo_null_distribution(
            first,
            second,
            paired=paired,
            statistic=statistic,
            n_resamples=requested_resamples,
            rng=rng,
        )
        p_value = _permutation_p_value(
            null_distribution, observed, alternative, exact=False
        )
        monte_carlo_standard_error = math.sqrt(
            p_value * (1.0 - p_value) / requested_resamples
        )
        result_warnings.append(
            "p-value is a deterministic-seed Monte Carlo estimate with a plus-one "
            "correction, not exact enumeration"
        )

    n_analyzed = rows
    return PermutationTestResult(
        observed_statistic=observed,
        p_value=float(p_value),
        alpha=level,
        significant=bool(p_value < level),
        alternative=alternative,
        statistic_name=statistic,
        paired=paired,
        mode=mode,
        requested_resamples=requested_resamples,
        resample_count=int(null_distribution.size),
        seed=persisted_seed,
        bit_generator="PCG64",
        monte_carlo_standard_error=monte_carlo_standard_error,
        effect_direction=(
            "sample1 relative to zero" if second is None else "sample1 minus sample2"
        ),
        distribution=_distribution_summary(null_distribution),
        warnings=tuple(result_warnings),
        n_received=rows,
        n_analyzed=n_analyzed,
    )


def bootstrap_interval(
    sample1: Iterable[float],
    sample2: Iterable[float] | None = None,
    *,
    paired: bool = False,
    statistic: str = "mean",
    interval_method: str = "bca",
    n_resamples: int = 9_999,
    seed: int = 0,
    alpha: float = 0.05,
) -> BootstrapIntervalResult:
    first, second = _validate_shape(
        sample1,
        sample2,
        paired=paired,
        statistic=statistic,
    )
    if interval_method not in _VALID_INTERVAL_METHODS:
        raise ValueError("interval_method must be one of: bca, percentile, basic")
    resample_count = _resamples(n_resamples)
    persisted_seed = _seed(seed)
    level = significance_level(alpha)
    rows = int(first.size + (0 if second is None else second.size))
    _admit_work(rows, resample_count, exact=False)
    rng = np.random.Generator(np.random.PCG64(persisted_seed))

    if second is None:
        data = (first,)

        def statistic_function(values: np.ndarray) -> float:
            return _statistic(values, statistic)

    else:
        data = (first, second)
        if paired:

            def statistic_function(  # type: ignore[no-redef]
                first_values: np.ndarray, second_values: np.ndarray
            ) -> float:
                return _statistic(first_values - second_values, statistic)

        else:

            def statistic_function(  # type: ignore[no-redef]
                first_values: np.ndarray, second_values: np.ndarray
            ) -> float:
                return _statistic(first_values, statistic) - _statistic(
                    second_values, statistic
                )

    caught_warnings: list[str] = []
    with python_warnings.catch_warnings(record=True) as captured:
        python_warnings.simplefilter("always")
        bootstrap_result = stats.bootstrap(
            data,
            statistic_function,
            n_resamples=resample_count,
            paired=paired,
            vectorized=False,
            confidence_level=1.0 - level,
            alternative="two-sided",
            method="BCa" if interval_method == "bca" else interval_method,
            rng=rng,
        )
    caught_warnings.extend(str(item.message) for item in captured)

    lower = float(bootstrap_result.confidence_interval.low)
    upper = float(bootstrap_result.confidence_interval.high)
    distribution = np.asarray(bootstrap_result.bootstrap_distribution, dtype=float)
    standard_error = float(bootstrap_result.standard_error)
    if not (
        math.isfinite(lower)
        and math.isfinite(upper)
        and math.isfinite(standard_error)
        and np.all(np.isfinite(distribution))
    ):
        if interval_method == "bca":
            raise ValueError(
                "BCa interval is undefined because bias-correction or jackknife "
                "acceleration quantities are degenerate"
            )
        raise ValueError("bootstrap interval is undefined for the supplied data")

    return BootstrapIntervalResult(
        point_estimate=_observed(first, second, statistic, paired=paired),
        confidence_interval=(lower, upper),
        confidence_level=1.0 - level,
        alpha=level,
        statistic_name=statistic,
        paired=paired,
        interval_method=interval_method,
        resample_count=resample_count,
        seed=persisted_seed,
        bit_generator="PCG64",
        bootstrap_standard_error=standard_error,
        effect_direction=(
            "sample1 relative to zero" if second is None else "sample1 minus sample2"
        ),
        distribution=_distribution_summary(distribution),
        warnings=tuple(caught_warnings),
        n_received=rows,
        n_analyzed=rows,
    )
