from __future__ import annotations

import pytest

from bms_stats_toolkit.tools.inference.t_tests import one_sample_t, paired_t, welch_t


def test_one_sample_t_characterizes_legacy_scipy_behavior() -> None:
    result = one_sample_t([1.0, 2.0, 3.0, 4.0, 5.0], population_mean=3.0, alpha=0.05)

    assert result.method == "scipy_one_sample_t"
    assert result.method_version == "1.0.0"
    assert result.statistic == pytest.approx(0.0, abs=1e-15)
    assert result.p_value == pytest.approx(1.0)
    assert result.alpha == 0.05
    assert result.significant is False
    assert result.estimates == pytest.approx(
        {"sample_mean": 3.0, "population_mean": 3.0}
    )
    assert result.sample_sizes == (5,)
    assert result.effect_size == pytest.approx(0.0, abs=1e-15)
    assert result.effect_size_method == "cohen_dz_one_sample"


def test_welch_t_characterizes_legacy_scipy_behavior() -> None:
    result = welch_t([1.0, 2.0, 3.0], [4.0, 5.0, 6.0], alpha=0.05)

    assert result.method == "scipy_welch_t"
    assert result.method_version == "1.0.0"
    assert result.statistic == pytest.approx(-3.6742346141747673)
    assert result.p_value == pytest.approx(0.021311641128756727)
    assert result.significant is True
    assert result.estimates == pytest.approx({"mean_group1": 2.0, "mean_group2": 5.0})
    assert result.sample_sizes == (3, 3)
    assert result.effect_size == pytest.approx(-3.0)
    assert result.effect_size_method == "cohen_d_pooled_standard_deviation"


def test_paired_t_characterizes_legacy_scipy_behavior() -> None:
    result = paired_t([10.0, 12.0, 15.0, 19.0], [9.0, 13.0, 14.0, 16.0], alpha=0.05)

    assert result.method == "scipy_paired_t"
    assert result.method_version == "1.0.0"
    assert result.statistic == pytest.approx(1.224744871391589)
    assert result.p_value == pytest.approx(0.3080680092503572)
    assert result.significant is False
    assert result.estimates == pytest.approx(
        {"mean_before": 14.0, "mean_after": 13.0, "mean_difference": 1.0}
    )
    assert result.sample_sizes == (4,)
    assert result.effect_size == pytest.approx(0.6123724356957945)
    assert result.effect_size_method == "cohen_dz_paired"


@pytest.mark.parametrize("alpha", [0.0, 1.0, -0.1, 1.1, float("nan")])
def test_t_tests_reject_invalid_alpha(alpha: float) -> None:
    with pytest.raises(ValueError, match="alpha"):
        one_sample_t([1.0, 2.0], population_mean=1.5, alpha=alpha)


def test_t_tests_reject_nonfinite_short_or_mismatched_vectors() -> None:
    with pytest.raises(ValueError, match="finite"):
        welch_t([1.0, float("nan")], [2.0, 3.0])
    with pytest.raises(ValueError, match="at least"):
        one_sample_t([1.0], population_mean=0.0)
    with pytest.raises(ValueError, match="equal length"):
        paired_t([1.0, 2.0], [1.0, 2.0, 3.0])


def test_t_tests_reject_boolean_numeric_coercion() -> None:
    with pytest.raises(ValueError, match="numeric"):
        one_sample_t([True, 2.0], population_mean=1.0)
    with pytest.raises(ValueError, match="numeric"):
        one_sample_t([1.0, 2.0], population_mean=True)
