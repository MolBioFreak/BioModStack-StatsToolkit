from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from scipy import stats

from bms_stats_toolkit.tools.inference.resampling import (
    bootstrap_interval,
    permutation_test,
)


def test_independent_permutation_uses_exact_enumeration_and_matches_counts() -> None:
    sample1 = [4.0, 5.0, 7.0]
    sample2 = [1.0, 2.0, 6.0]

    result = permutation_test(
        sample1,
        sample2,
        statistic="mean_difference",
        n_resamples=7,
        seed=999,
    )
    pooled = np.asarray(sample1 + sample2)
    null = []
    for indices in itertools.combinations(range(pooled.size), len(sample1)):
        first_indices = np.asarray(indices)
        second_indices = np.asarray(
            [index for index in range(pooled.size) if index not in indices]
        )
        null.append(
            float(np.mean(pooled[first_indices]) - np.mean(pooled[second_indices]))
        )
    observed = float(np.mean(sample1) - np.mean(sample2))
    expected_p = sum(abs(value) >= abs(observed) for value in null) / len(null)

    assert result.observed_statistic == pytest.approx(observed)
    assert result.p_value == pytest.approx(expected_p)
    assert result.mode == "exact"
    assert result.resample_count == math.comb(6, 3)
    assert result.requested_resamples == 7
    assert result.monte_carlo_standard_error is None
    assert result.seed == 999
    assert result.bit_generator == "PCG64"
    assert result.effect_direction == "sample1 minus sample2"
    assert sum(result.distribution.histogram_counts) == result.resample_count
    assert len(result.distribution.histogram_counts) <= 30
    assert not hasattr(result, "null_distribution")


def test_independent_permutation_two_sided_tail_matches_scipy_for_unequal_sizes() -> (
    None
):
    result = permutation_test(
        [1.0, 2.0],
        [4.0, 5.0, 6.0],
        statistic="mean_difference",
        alternative="two_sided",
    )
    oracle = stats.permutation_test(
        (np.asarray([1.0, 2.0]), np.asarray([4.0, 5.0, 6.0])),
        lambda first, second: float(np.mean(first) - np.mean(second)),
        n_resamples=np.inf,
        alternative="two-sided",
        vectorized=False,
    )

    assert result.mode == "exact"
    assert result.p_value == pytest.approx(oracle.pvalue)


def test_paired_permutation_exact_sign_flips_match_independent_enumeration() -> None:
    sample1 = [5.0, 7.0, 11.0, 13.0]
    sample2 = [4.0, 9.0, 8.0, 10.0]
    differences = np.asarray(sample1) - np.asarray(sample2)

    result = permutation_test(
        sample1,
        sample2,
        paired=True,
        statistic="median_difference",
        alternative="greater",
        n_resamples=5,
    )
    null = [
        float(np.median(differences * np.asarray(signs)))
        for signs in itertools.product((-1.0, 1.0), repeat=len(differences))
    ]
    observed = float(np.median(differences))

    assert result.mode == "exact"
    assert result.resample_count == 2 ** len(differences)
    assert result.p_value == pytest.approx(
        sum(value >= observed for value in null) / len(null)
    )


def test_monte_carlo_permutation_is_seed_replayable_and_truthfully_labeled() -> None:
    sample1 = list(np.linspace(1.0, 10.0, 20))
    sample2 = list(np.linspace(2.0, 12.0, 20))

    first = permutation_test(
        sample1,
        sample2,
        statistic="mean_difference",
        n_resamples=999,
        seed=1234,
    )
    replay = permutation_test(
        sample1,
        sample2,
        statistic="mean_difference",
        n_resamples=999,
        seed=1234,
    )

    assert first == replay
    assert first.mode == "monte_carlo"
    assert first.resample_count == 999
    assert first.monte_carlo_standard_error == pytest.approx(
        math.sqrt(first.p_value * (1.0 - first.p_value) / 999)
    )
    assert any("Monte Carlo" in warning for warning in first.warnings)


def test_bootstrap_percentile_matches_scipy_with_same_pcg64_stream() -> None:
    sample = [1.0, 2.0, 4.0, 8.0, 16.0]

    result = bootstrap_interval(
        sample,
        statistic="mean",
        interval_method="percentile",
        n_resamples=2_000,
        seed=17,
        alpha=0.1,
    )
    oracle = stats.bootstrap(
        (np.asarray(sample),),
        np.mean,
        n_resamples=2_000,
        confidence_level=0.9,
        method="percentile",
        rng=np.random.Generator(np.random.PCG64(17)),
    )

    assert result.point_estimate == pytest.approx(np.mean(sample))
    assert result.confidence_interval == pytest.approx(
        (oracle.confidence_interval.low, oracle.confidence_interval.high)
    )
    assert result.bootstrap_standard_error == pytest.approx(oracle.standard_error)
    assert result.interval_method == "percentile"
    assert result.confidence_level == pytest.approx(0.9)
    assert result.resample_count == 2_000
    assert result.seed == 17
    assert result.bit_generator == "PCG64"
    assert len(result.distribution.histogram_counts) <= 30
    assert sum(result.distribution.histogram_counts) == 2_000
    assert not hasattr(result, "bootstrap_distribution")


def test_paired_bootstrap_resamples_pairs_and_reports_difference_direction() -> None:
    first = [10.0, 12.0, 15.0, 20.0, 22.0]
    second = [8.0, 13.0, 14.0, 18.0, 19.0]

    result = bootstrap_interval(
        first,
        second,
        paired=True,
        statistic="mean_difference",
        interval_method="basic",
        n_resamples=999,
        seed=2,
    )

    assert result.point_estimate == pytest.approx(np.mean(np.asarray(first) - second))
    assert result.effect_direction == "sample1 minus sample2"
    assert result.interval_method == "basic"
    assert result.n_received == result.n_analyzed == 10


def test_paired_bootstrap_median_uses_within_pair_differences() -> None:
    first = [14.0, -10.0, -16.0, -8.0, -4.0]
    second = [13.0, -2.0, -17.0, -7.0, 4.0]
    differences = np.asarray(first) - np.asarray(second)

    result = bootstrap_interval(
        first,
        second,
        paired=True,
        statistic="median_difference",
        interval_method="percentile",
        n_resamples=999,
        seed=41,
    )
    oracle = stats.bootstrap(
        (differences,),
        np.median,
        n_resamples=999,
        confidence_level=0.95,
        method="percentile",
        rng=np.random.Generator(np.random.PCG64(41)),
    )

    assert result.point_estimate == pytest.approx(np.median(differences))
    assert result.confidence_interval == pytest.approx(
        (oracle.confidence_interval.low, oracle.confidence_interval.high)
    )
    assert result.bootstrap_standard_error == pytest.approx(oracle.standard_error)


def test_bca_degeneracy_fails_without_silent_fallback() -> None:
    with pytest.raises(ValueError, match="BCa.*undefined"):
        bootstrap_interval(
            [3.0, 3.0, 3.0, 3.0],
            statistic="mean",
            interval_method="bca",
            n_resamples=100,
        )


def test_resampling_rejects_invalid_shapes_statistics_and_nonfinite_data() -> None:
    with pytest.raises(ValueError, match="finite"):
        permutation_test(
            [1.0, float("nan")],
            [2.0, 3.0],
            statistic="mean_difference",
        )
    with pytest.raises(ValueError, match="equal length"):
        bootstrap_interval(
            [1.0, 2.0],
            [1.0, 2.0, 3.0],
            paired=True,
            statistic="mean_difference",
        )
    with pytest.raises(ValueError, match="one-sample"):
        permutation_test([1.0, 2.0], statistic="mean_difference")
    with pytest.raises(ValueError, match="two-sample"):
        bootstrap_interval([1.0, 2.0], [3.0, 4.0], statistic="median")
    with pytest.raises(ValueError, match="paired requires sample2"):
        permutation_test([1.0, 2.0], paired=True, statistic="mean")


@pytest.mark.parametrize("parameter", [True, 0, -1, 50_001])
def test_resampling_rejects_invalid_resample_counts(parameter: int) -> None:
    with pytest.raises(ValueError, match="n_resamples"):
        bootstrap_interval(
            [1.0, 2.0, 3.0],
            statistic="mean",
            interval_method="percentile",
            n_resamples=parameter,
        )


def test_resampling_enforces_rows_times_resamples_admission_cap() -> None:
    with pytest.raises(ValueError, match="10,000,000"):
        permutation_test(
            list(np.arange(201.0)),
            list(np.arange(201.0, 402.0)),
            statistic="mean_difference",
            n_resamples=50_000,
        )
