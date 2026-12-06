from __future__ import annotations

import math

import numpy as np
import pytest
from scipy import stats
from statsmodels.stats.multitest import multipletests

from bms_stats_toolkit.tools.inference.nonparametric import (
    kruskal_wallis,
    mann_whitney_u,
    wilcoxon_signed_rank,
)


def test_mann_whitney_matches_scipy_and_reports_directional_effects() -> None:
    group1 = [8.0, 9.0, 11.0, 14.0]
    group2 = [1.0, 3.0, 5.0, 7.0, 10.0]

    result = mann_whitney_u(group1, group2, method="exact")
    oracle = stats.mannwhitneyu(group1, group2, alternative="two-sided", method="exact")
    expected_effect = 2.0 * float(oracle.statistic) / (len(group1) * len(group2)) - 1.0

    assert result.statistic == pytest.approx(oracle.statistic)
    assert result.p_value == pytest.approx(oracle.pvalue)
    assert result.rank_biserial_correlation == pytest.approx(expected_effect)
    assert result.cliffs_delta == pytest.approx(expected_effect)
    assert result.method_used == "exact"
    assert result.sample_sizes == (4, 5)
    assert result.n_received == result.n_analyzed == 9
    assert result.sign_convention == "group1 minus group2"
    assert result.group1.median == pytest.approx(10.0)
    assert result.group2.median == pytest.approx(5.0)


def test_mann_whitney_auto_truthfully_selects_asymptotic_for_ties() -> None:
    result = mann_whitney_u([1.0, 2.0, 2.0], [2.0, 3.0, 4.0], method="auto")
    oracle = stats.mannwhitneyu(
        [1.0, 2.0, 2.0],
        [2.0, 3.0, 4.0],
        alternative="two-sided",
        method="asymptotic",
    )

    assert result.method_used == "asymptotic"
    assert result.p_value == pytest.approx(oracle.pvalue)
    assert result.ties_present is True
    assert any("ties" in warning for warning in result.warnings)

    with pytest.raises(ValueError, match="exact.*ties"):
        mann_whitney_u([1.0, 2.0, 2.0], [3.0, 4.0], method="exact")


def test_wilcoxon_matches_scipy_and_reconstructs_signed_rank_effect() -> None:
    before = [12.0, 15.0, 18.0, 21.0, 25.0, 29.0]
    after = [11.0, 17.0, 15.0, 17.0, 20.0, 23.0]
    differences = np.asarray(before) - np.asarray(after)

    result = wilcoxon_signed_rank(before, after, method="exact")
    oracle = stats.wilcoxon(
        differences,
        alternative="two-sided",
        zero_method="wilcox",
        method="exact",
    )
    ranks = stats.rankdata(np.abs(differences))
    positive = float(np.sum(ranks[differences > 0]))
    negative = float(np.sum(ranks[differences < 0]))

    assert result.statistic == pytest.approx(oracle.statistic)
    assert result.p_value == pytest.approx(oracle.pvalue)
    assert result.positive_rank_sum == pytest.approx(positive)
    assert result.negative_rank_sum == pytest.approx(negative)
    assert result.rank_biserial_correlation == pytest.approx(
        (positive - negative) / (positive + negative)
    )
    assert result.matched_pair_count == 6
    assert result.zero_difference_count == 0
    assert result.sign_convention == "before minus after"
    assert result.plot_pairs_delta_convention == "after minus before"
    assert result.plot_pairs is not None
    assert len(result.plot_pairs) == 6
    assert result.plot_pairs[0] == {
        "label": "Pair 1",
        "before": 12.0,
        "after": 11.0,
        "delta": -1.0,
    }


def test_wilcoxon_pair_labels_and_bounded_plot_pairs_preserve_sign_convention() -> None:
    before = [10.0, 12.0, 15.0, 18.0, 20.0]
    after = [13.0, 11.0, 19.0, 23.0, 26.0]
    labels = ["U1", "U2", "U3", "U4", "U5"]

    labeled = wilcoxon_signed_rank(before, after, pair_labels=labels, method="exact")
    assert labeled.sign_convention == "before minus after"
    assert labeled.median_paired_difference == pytest.approx(
        float(np.median(np.asarray(before) - np.asarray(after)))
    )
    assert labeled.plot_pairs_delta_convention == "after minus before"
    assert labeled.plot_pairs is not None
    assert [row["label"] for row in labeled.plot_pairs] == labels
    assert [row["delta"] for row in labeled.plot_pairs] == pytest.approx(
        [a - b for b, a in zip(before, after, strict=True)]
    )

    # Bounded sampling when n_pairs > 500
    n_large = 720
    rng = np.random.default_rng(7)
    b_large = rng.normal(10.0, 2.0, size=n_large).tolist()
    a_large = (np.asarray(b_large) + rng.normal(1.2, 0.5, size=n_large)).tolist()
    l_large = [f"item_{idx}" for idx in range(n_large)]
    bounded = wilcoxon_signed_rank(b_large, a_large, pair_labels=l_large)
    assert bounded.matched_pair_count == n_large
    assert bounded.plot_pairs is not None
    assert len(bounded.plot_pairs) == 500
    assert bounded.plot_pairs[0]["label"] == "item_0"
    assert bounded.plot_pairs[-1]["label"] == f"item_{n_large - 1}"

    with pytest.raises(ValueError, match="equal length"):
        wilcoxon_signed_rank(before, after, pair_labels=["U1", "U2"])
    with pytest.raises(ValueError, match="nonempty string"):
        wilcoxon_signed_rank(before, after, pair_labels=["U1", "", "U3", "U4", "U5"])


def test_wilcoxon_handles_pratt_zeros_but_rejects_invalid_exact_and_all_zero() -> None:
    result = wilcoxon_signed_rank(
        [1.0, 4.0, 7.0, 10.0],
        [1.0, 2.0, 8.0, 6.0],
        zero_method="pratt",
        method="auto",
    )

    assert result.zero_difference_count == 1
    assert result.method_used == "asymptotic"
    assert any("zero" in warning for warning in result.warnings)

    with pytest.raises(ValueError, match="exact.*zero"):
        wilcoxon_signed_rank([1.0, 4.0, 7.0], [1.0, 2.0, 8.0], method="exact")
    with pytest.raises(ValueError, match="all paired differences are zero"):
        wilcoxon_signed_rank([1.0, 2.0], [1.0, 2.0])


def test_kruskal_wallis_and_dunn_holm_match_independent_equations() -> None:
    values = [1.0, 2.0, 2.0, 3.0, 4.0, 5.0, 7.0, 8.0, 9.0]
    groups = ["control"] * 3 + ["low"] * 3 + ["high"] * 3

    result = kruskal_wallis(values, groups, post_hoc="dunn_holm")
    oracle = stats.kruskal(values[:3], values[3:6], values[6:])

    assert result.statistic == pytest.approx(oracle.statistic)
    assert result.p_value == pytest.approx(oracle.pvalue)
    assert result.degrees_of_freedom == 2
    assert result.levels == ("control", "low", "high")
    assert result.n_received == result.n_analyzed == len(values)

    ranks = stats.rankdata(values)
    _, tie_counts = np.unique(values, return_counts=True)
    tie_sum = float(np.sum(tie_counts**3 - tie_counts))
    n = len(values)
    variance = n * (n + 1.0) / 12.0 - tie_sum / (12.0 * (n - 1.0))
    raw_p_values: list[float] = []
    for first, second in ((0, 1), (0, 2), (1, 2)):
        first_ranks = ranks[first * 3 : first * 3 + 3]
        second_ranks = ranks[second * 3 : second * 3 + 3]
        z_value = (
            float(np.mean(first_ranks)) - float(np.mean(second_ranks))
        ) / math.sqrt(variance * (1.0 / 3.0 + 1.0 / 3.0))
        raw_p_values.append(float(2.0 * stats.norm.sf(abs(z_value))))
    _, adjusted, _, _ = multipletests(raw_p_values, alpha=0.05, method="holm")

    assert [pair.p_value for pair in result.pairwise] == pytest.approx(raw_p_values)
    assert [pair.adjusted_p_value for pair in result.pairwise] == pytest.approx(
        adjusted
    )
    assert all(pair.correction == "holm" for pair in result.pairwise)


def test_kruskal_respects_explicit_level_order() -> None:
    result = kruskal_wallis(
        [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
        ["a", "a", "b", "b", "c", "c"],
        level_order=["c", "a", "b"],
        post_hoc="none",
    )

    assert result.levels == ("c", "a", "b")
    assert tuple(summary.level for summary in result.groups) == result.levels
    assert result.pairwise == ()


@pytest.mark.parametrize(
    "call",
    [
        lambda: mann_whitney_u([1.0, float("nan")], [2.0, 3.0]),
        lambda: wilcoxon_signed_rank([1.0, 2.0], [1.0, float("inf")]),
        lambda: kruskal_wallis([1.0, 2.0, 3.0, 4.0], ["a", "a", "b", "b"], alpha=True),
    ],
)
def test_nonparametric_kernels_reject_nonfinite_or_boolean_inputs(call: object) -> None:
    with pytest.raises(ValueError):
        call()  # type: ignore[operator]


def test_nonparametric_kernels_reject_malformed_shapes_and_degenerate_data() -> None:
    with pytest.raises(ValueError, match="equal length"):
        wilcoxon_signed_rank([1.0, 2.0], [1.0, 2.0, 3.0])
    with pytest.raises(ValueError, match="same length"):
        kruskal_wallis([1.0, 2.0, 3.0, 4.0], ["a", "a", "b"])
    with pytest.raises(ValueError, match="at least two observations"):
        kruskal_wallis([1.0, 2.0, 3.0], ["a", "b", "b"])
    with pytest.raises(ValueError, match="vary"):
        kruskal_wallis([1.0, 1.0, 1.0, 1.0], ["a", "a", "b", "b"])
    with pytest.raises(ValueError, match="level_order"):
        kruskal_wallis(
            [1.0, 2.0, 3.0, 4.0],
            ["a", "a", "b", "b"],
            level_order=["a", "c"],
        )
