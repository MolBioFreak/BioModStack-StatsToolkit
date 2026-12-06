from __future__ import annotations

from dataclasses import asdict
import math

import numpy as np
import pytest
from scipy import stats
from statsmodels.stats.anova import AnovaRM
from statsmodels.stats.oneway import anova_oneway

from bms_stats_toolkit.tools.inference.anova import (
    factorial_anova,
    one_way_anova,
    repeated_measures_anova,
)
from bms_stats_toolkit.tools.inference.multiplicity import adjust_p_values


def _assert_finite_tree(value: object) -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        assert math.isfinite(value)
        return
    if isinstance(value, dict):
        for child in value.values():
            _assert_finite_tree(child)
        return
    if isinstance(value, (list, tuple)):
        for child in value:
            _assert_finite_tree(child)
        return
    raise AssertionError(f"unexpected result value type: {type(value)!r}")


def test_adjust_p_values_matches_declared_holm_and_bh_examples() -> None:
    holm = adjust_p_values(
        [0.01, 0.04, 0.03, 0.002], method="holm", labels=["a", "b", "c", "d"]
    )
    bh = adjust_p_values([0.01, 0.04, 0.03, 0.002], method="benjamini_hochberg")

    assert holm.original_p_values == (0.01, 0.04, 0.03, 0.002)
    assert holm.adjusted_p_values == pytest.approx((0.03, 0.06, 0.06, 0.008))
    assert holm.reject == (True, False, False, True)
    assert holm.labels == ("a", "b", "c", "d")
    assert holm.family_size == 4
    assert holm.method == "holm"
    assert bh.adjusted_p_values == pytest.approx((0.02, 0.04, 0.04, 0.008))
    assert bh.reject == (True, True, True, True)
    assert bh.method == "benjamini_hochberg"


@pytest.mark.parametrize(
    ("p_values", "method", "labels", "message"),
    [
        ([0.1], "holm", None, "at least 2"),
        ([0.1, float("nan")], "holm", None, "finite"),
        ([0.1, 1.1], "holm", None, "between 0 and 1"),
        ([True, 0.2], "holm", None, "numeric"),
        ([0.1, 0.2], "sidak", None, "method"),
        ([0.1, 0.2], "holm", ["only-one"], "equal length"),
        ([0.1, 0.2], "holm", ["ok", 2], "strings"),
    ],
)
def test_adjust_p_values_rejects_invalid_families(
    p_values: list[object], method: str, labels: list[object] | None, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        adjust_p_values(p_values, method=method, labels=labels)  # type: ignore[arg-type]


def test_one_way_equal_anova_and_tukey_match_backend_oracles() -> None:
    values = [4.2, 5.1, 4.8, 5.0, 6.3, 6.8, 7.1, 6.6, 8.0, 7.7, 8.4, 8.2]
    groups = ["control"] * 4 + ["low"] * 4 + ["high"] * 4

    result = one_way_anova(
        values,
        groups,
        variance_model="equal",
        post_hoc="tukey_hsd",
        level_order=["control", "low", "high"],
    )
    oracle = stats.f_oneway(values[:4], values[4:8], values[8:])

    assert result.method == "scipy_one_way_anova"
    assert result.backend_package == "scipy"
    assert result.variance_model == "equal"
    assert result.statistic == pytest.approx(oracle.statistic)
    assert result.p_value == pytest.approx(oracle.pvalue)
    assert result.numerator_df == 2
    assert result.denominator_df == 9
    assert result.levels == ("control", "low", "high")
    assert [summary.n for summary in result.group_summaries] == [4, 4, 4]
    assert result.eta_squared == pytest.approx(0.9525494727719197)
    assert result.omega_squared == pytest.approx(0.9370644442847906)
    assert result.post_hoc_method == "tukey_hsd"
    assert [(row.first_level, row.second_level) for row in result.pairwise] == [
        ("control", "low"),
        ("control", "high"),
        ("low", "high"),
    ]
    assert [row.mean_difference for row in result.pairwise] == pytest.approx(
        [-1.925, -3.3, -1.375]
    )
    assert all(row.correction_method == "tukey_hsd" for row in result.pairwise)
    _assert_finite_tree(asdict(result))


def test_one_way_welch_and_games_howell_match_backend_and_independent_pair() -> None:
    values = [1.0, 1.5, 2.0, 2.5, 4.0, 6.0, 8.0, 3.0, 3.2, 3.4, 3.6, 3.8]
    groups = ["a"] * 4 + ["b"] * 3 + ["c"] * 5

    result = one_way_anova(values, groups, variance_model="welch", post_hoc="auto")
    samples = (values[:4], values[4:7], values[7:])
    oracle = anova_oneway(samples, use_var="unequal", welch_correction=True)

    assert result.method == "statsmodels_welch_anova"
    assert result.backend_package == "statsmodels"
    assert result.statistic == pytest.approx(oracle.statistic)
    assert result.p_value == pytest.approx(oracle.pvalue)
    assert result.numerator_df == pytest.approx(oracle.df_num)
    assert result.denominator_df == pytest.approx(oracle.df_denom)
    assert result.eta_squared is None
    assert result.omega_squared is None
    assert "welch_effect_size_not_reported" in result.warnings
    assert result.post_hoc_method == "games_howell"

    pair = result.pairwise[0]
    first = np.asarray(samples[0])
    second = np.asarray(samples[1])
    first_term = np.var(first, ddof=1) / first.size
    second_term = np.var(second, ddof=1) / second.size
    standard_error = math.sqrt(first_term + second_term)
    pair_df = (first_term + second_term) ** 2 / (
        first_term**2 / (first.size - 1) + second_term**2 / (second.size - 1)
    )
    q_statistic = (
        math.sqrt(2.0) * abs(np.mean(first) - np.mean(second)) / standard_error
    )
    adjusted_p = stats.studentized_range.sf(q_statistic, 3, pair_df)
    critical = stats.studentized_range.ppf(0.95, 3, pair_df)

    assert pair.mean_difference == pytest.approx(np.mean(first) - np.mean(second))
    assert pair.standard_error == pytest.approx(standard_error)
    assert pair.degrees_of_freedom == pytest.approx(pair_df)
    assert pair.adjusted_p_value == pytest.approx(adjusted_p)
    assert pair.confidence_lower == pytest.approx(
        pair.mean_difference - critical * standard_error / math.sqrt(2.0)
    )
    assert pair.confidence_upper == pytest.approx(
        pair.mean_difference + critical * standard_error / math.sqrt(2.0)
    )
    _assert_finite_tree(asdict(result))


def test_one_way_rejects_malformed_groups_and_incompatible_post_hoc() -> None:
    with pytest.raises(ValueError, match="equal length"):
        one_way_anova([1.0, 2.0, 3.0], ["a", "a"])
    with pytest.raises(ValueError, match="at least 2 observations"):
        one_way_anova([1.0, 2.0, 3.0], ["a", "a", "b"])
    with pytest.raises(ValueError, match="finite"):
        one_way_anova([1.0, float("nan"), 3.0, 4.0], ["a", "a", "b", "b"])
    with pytest.raises(ValueError, match="Tukey"):
        one_way_anova(
            [1.0, 2.0, 3.0, 5.0],
            ["a", "a", "b", "b"],
            variance_model="welch",
            post_hoc="tukey_hsd",
        )
    with pytest.raises(ValueError, match="exactly once"):
        one_way_anova(
            [1.0, 2.0, 3.0, 5.0],
            ["a", "a", "b", "b"],
            level_order=["a", "a"],
        )


def test_one_way_rejects_degenerate_within_group_variance_before_backend_warnings() -> (
    None
):
    with pytest.raises(ValueError, match="within-group variance"):
        one_way_anova(
            [1.0, 1.0, 2.0, 2.0],
            ["a", "a", "b", "b"],
            variance_model="equal",
            post_hoc="none",
        )
    with pytest.raises(ValueError, match="positive variance"):
        one_way_anova(
            [1.0, 1.0, 2.0, 3.0],
            ["a", "a", "b", "b"],
            variance_model="welch",
            post_hoc="none",
        )


def test_factorial_anova_balanced_design_matches_closed_form_sums_of_squares() -> None:
    values = [8.0, 9.0, 12.0, 13.0, 10.0, 11.0, 18.0, 19.0]
    factor_a = ["a0", "a0", "a0", "a0", "a1", "a1", "a1", "a1"]
    factor_b = ["b0", "b0", "b1", "b1", "b0", "b0", "b1", "b1"]

    result = factorial_anova(
        values,
        factor_a,
        factor_b,
        sum_of_squares="type_2",
        factor_a_level_order=["a0", "a1"],
        factor_b_level_order=["b0", "b1"],
    )
    rows = {row.term: row for row in result.anova_table}

    assert result.method == "statsmodels_ols_factorial_anova"
    assert result.coding == "treatment"
    assert result.design_rank == 4
    assert result.residual_degrees_of_freedom == 4
    assert rows["factor_a"].sum_of_squares == pytest.approx(32.0)
    assert rows["factor_b"].sum_of_squares == pytest.approx(72.0)
    assert rows["factor_a:factor_b"].sum_of_squares == pytest.approx(8.0)
    assert rows["residual"].sum_of_squares == pytest.approx(2.0)
    assert rows["factor_a"].f_statistic == pytest.approx(64.0)
    assert rows["factor_b"].f_statistic == pytest.approx(144.0)
    assert rows["factor_a:factor_b"].f_statistic == pytest.approx(16.0)
    assert len(result.cell_summaries) == 4
    assert len(result.fitted) == len(values)
    assert len(result.residuals) == len(values)
    _assert_finite_tree(asdict(result))


def test_factorial_type_three_matches_sum_contrast_oracle_without_raw_formula() -> None:
    result = factorial_anova(
        [8.0, 9.0, 10.0, 12.0, 13.0, 10.0, 11.0, 12.0, 18.0, 19.0, 20.0],
        ["a0"] * 5 + ["a1"] * 6,
        ["b0"] * 3 + ["b1"] * 2 + ["b0"] * 3 + ["b1"] * 3,
        sum_of_squares="type_3",
    )
    rows = {row.term: row for row in result.anova_table}

    assert result.coding == "sum_to_zero"
    assert result.sum_of_squares == "type_3"
    assert result.include_interaction is True
    assert result.factor_a_reference == "a0"
    assert result.factor_b_reference == "b0"
    assert rows["factor_a"].sum_of_squares == pytest.approx(48.1666666666667)
    assert rows["factor_b"].sum_of_squares == pytest.approx(88.1666666666667)
    assert rows["factor_a:factor_b"].sum_of_squares == pytest.approx(13.5)
    assert rows["residual"].sum_of_squares == pytest.approx(6.5)


def test_factorial_anova_rejects_empty_cells_rank_or_contract_violations() -> None:
    with pytest.raises(ValueError, match="empty cell"):
        factorial_anova(
            [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
            ["a", "a", "b", "b", "b", "b"],
            ["x", "x", "x", "x", "y", "y"],
        )
    with pytest.raises(ValueError, match="Type III"):
        factorial_anova(
            [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 9.0],
            ["a", "a", "a", "a", "b", "b", "b", "b"],
            ["x", "x", "y", "y", "x", "x", "y", "y"],
            include_interaction=False,
            sum_of_squares="type_3",
        )
    with pytest.raises(ValueError, match="residual degrees of freedom|saturated"):
        factorial_anova(
            [1.0, 2.0, 3.0, 4.0],
            ["a", "a", "b", "b"],
            ["x", "y", "x", "y"],
        )


def test_factorial_anova_reports_cell_and_marginal_std_se_and_handles_singleton_cells() -> (
    None
):
    values = [8.0, 10.0, 12.0, 14.0, 16.0, 20.0, 22.0]
    factor_a = ["a0", "a0", "a0", "a1", "a1", "a1", "a1"]
    factor_b = ["b0", "b0", "b1", "b0", "b0", "b1", "b1"]

    result = factorial_anova(values, factor_a, factor_b, sum_of_squares="type_2")
    cells = {
        (cell.factor_a_level, cell.factor_b_level): cell
        for cell in result.cell_summaries
    }
    marginals = {(row.factor, row.level): row for row in result.marginal_summaries}

    assert cells[("a0", "b0")].n == 2
    assert cells[("a0", "b0")].std == pytest.approx(math.sqrt(2.0))
    assert cells[("a0", "b0")].se == pytest.approx(1.0)
    # Singleton cell (a0, b1) has n=1 so sample SD/SE must be None
    assert cells[("a0", "b1")].n == 1
    assert cells[("a0", "b1")].mean == pytest.approx(12.0)
    assert cells[("a0", "b1")].std is None
    assert cells[("a0", "b1")].se is None

    expected_a0 = np.asarray([8.0, 10.0, 12.0])
    assert marginals[("factor_a", "a0")].n == 3
    assert marginals[("factor_a", "a0")].std == pytest.approx(
        float(np.std(expected_a0, ddof=1))
    )
    assert marginals[("factor_a", "a0")].se == pytest.approx(
        float(np.std(expected_a0, ddof=1)) / math.sqrt(3.0)
    )
    _assert_finite_tree(asdict(result))


def test_factorial_anova_supports_up_to_64_design_columns_and_rejects_above() -> None:
    rng = np.random.default_rng(123)
    # 6 x 6 design = 36 columns (exceeds old 32 cap, within new 64 cap)
    vals_36: list[float] = []
    fa_36: list[str] = []
    fb_36: list[str] = []
    for i in range(6):
        for j in range(6):
            for _rep in range(2):
                vals_36.append(
                    float(2.0 * i - 1.5 * j + 0.5 * i * j + rng.normal(0, 0.2))
                )
                fa_36.append(f"A{i}")
                fb_36.append(f"B{j}")
    res_36 = factorial_anova(vals_36, fa_36, fb_36, include_interaction=True)
    assert res_36.design_rank == 36
    assert res_36.residual_degrees_of_freedom == 36
    assert len(res_36.cell_summaries) == 36
    assert all(
        cell.std is not None and cell.se is not None for cell in res_36.cell_summaries
    )

    # 8 x 8 design = 64 columns (exact boundary)
    vals_64: list[float] = []
    fa_64: list[str] = []
    fb_64: list[str] = []
    for i in range(8):
        for j in range(8):
            for _rep in range(2):
                vals_64.append(float(i + 2.0 * j + rng.normal(0, 0.3)))
                fa_64.append(f"A{i}")
                fb_64.append(f"B{j}")
    res_64 = factorial_anova(vals_64, fa_64, fb_64, include_interaction=True)
    assert res_64.design_rank == 64
    assert res_64.residual_degrees_of_freedom == 64
    _assert_finite_tree(asdict(res_64))

    # 9 x 8 design = 72 columns (exceeds 64 cap)
    vals_72: list[float] = []
    fa_72: list[str] = []
    fb_72: list[str] = []
    for i in range(9):
        for j in range(8):
            for _rep in range(2):
                vals_72.append(float(i + j + rng.normal(0, 0.2)))
                fa_72.append(f"A{i}")
                fb_72.append(f"B{j}")
    with pytest.raises(ValueError, match="exceeds 64 generated design columns"):
        factorial_anova(vals_72, fa_72, fb_72, include_interaction=True)


def test_repeated_measures_anova_matches_statsmodels_oracle_and_reports_effects() -> (
    None
):
    values = [10.0, 12.0, 15.0, 9.0, 12.0, 14.0, 11.0, 13.0, 17.0, 8.0, 11.0, 13.0]
    subjects = ["s1"] * 3 + ["s2"] * 3 + ["s3"] * 3 + ["s4"] * 3
    levels = ["baseline", "mid", "final"] * 4

    result = repeated_measures_anova(
        values,
        subjects,
        levels,
        level_order=["baseline", "mid", "final"],
        sphericity_correction="auto",
    )
    import pandas as pd

    frame = pd.DataFrame({"value": values, "subject": subjects, "level": levels})
    oracle = (
        AnovaRM(frame, "value", "subject", within=["level"]).fit().anova_table.iloc[0]
    )

    assert result.method == "one_factor_repeated_measures_anova"
    assert result.statistic == pytest.approx(oracle["F Value"])
    assert result.numerator_df == pytest.approx(oracle["Num DF"])
    assert result.denominator_df == pytest.approx(oracle["Den DF"])
    assert result.p_value == pytest.approx(oracle["Pr > F"])
    assert result.subject_count == 4
    assert result.levels == ("baseline", "mid", "final")
    assert result.partial_eta_squared == pytest.approx(0.9735294117647061)
    assert result.generalized_eta_squared == pytest.approx(0.7779083431257346)
    assert result.greenhouse_geisser_epsilon is not None
    assert 0.5 <= result.greenhouse_geisser_epsilon <= 1.0
    assert result.corrected_p_value is not None
    assert result.correction_used in {"none", "greenhouse_geisser"}
    _assert_finite_tree(asdict(result))


def test_repeated_two_levels_marks_sphericity_not_applicable() -> None:
    result = repeated_measures_anova(
        [1.0, 2.0, 2.0, 4.0, 4.0, 7.0],
        ["s1", "s1", "s2", "s2", "s3", "s3"],
        ["before", "after"] * 3,
    )

    assert result.mauchly_statistic is None
    assert result.mauchly_p_value is None
    assert result.greenhouse_geisser_epsilon is None
    assert result.corrected_p_value == pytest.approx(result.p_value)
    assert result.correction_used == "none"
    assert "sphericity_not_applicable_for_two_levels" in result.warnings


def test_repeated_mauchly_uses_rank_tolerance_and_second_order_p_value() -> None:
    matrix = np.asarray(
        [
            [2.0, 3.0, 5.0, 8.0],
            [3.0, 4.0, 4.0, 7.0],
            [4.0, 5.0, 8.0, 9.0],
            [2.0, 6.0, 7.0, 10.0],
            [5.0, 6.0, 6.0, 11.0],
            [3.0, 7.0, 9.0, 12.0],
            [6.0, 8.0, 10.0, 13.0],
            [4.0, 9.0, 11.0, 15.0],
        ]
    )
    result = repeated_measures_anova(
        matrix.ravel(),
        [f"s{subject}" for subject in range(8) for _ in range(4)],
        ["a", "b", "c", "d"] * 8,
        sphericity_correction="none",
    )

    assert result.mauchly_statistic == pytest.approx(0.1954399121264162)
    assert result.mauchly_chi_square == pytest.approx(9.341540948341946)
    assert result.mauchly_degrees_of_freedom == 5
    assert result.mauchly_p_value == pytest.approx(0.1006510837275852)


def test_repeated_measures_rejects_duplicates_incomplete_or_nonfinite_rows() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        repeated_measures_anova(
            [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
            ["s1", "s1", "s2", "s2", "s3", "s3"],
            ["a", "a", "a", "b", "a", "b"],
        )
    with pytest.raises(ValueError, match="complete"):
        repeated_measures_anova(
            [1.0, 2.0, 3.0, 4.0, 5.0],
            ["s1", "s1", "s2", "s2", "s3"],
            ["a", "b", "a", "b", "a"],
        )
    with pytest.raises(ValueError, match="finite"):
        repeated_measures_anova(
            [1.0, 2.0, 3.0, 4.0, 5.0, float("nan")],
            ["s1", "s1", "s2", "s2", "s3", "s3"],
            ["a", "b"] * 3,
        )
