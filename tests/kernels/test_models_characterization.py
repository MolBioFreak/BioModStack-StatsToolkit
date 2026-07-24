from __future__ import annotations

import pytest

from bms_stats_toolkit.tools.models.linear import simple_ols


def test_simple_ols_characterizes_legacy_statsmodels_kernel_without_presentation() -> (
    None
):
    result = simple_ols([1.0, 2.0, 3.0, 4.0, 5.0], [2.0, 4.0, 5.0, 4.0, 5.0])

    assert result.method == "statsmodels_ols"
    assert result.method_version == "1.0.0"
    assert result.intercept == pytest.approx(2.2)
    assert result.slope == pytest.approx(0.6)
    assert result.r_squared == pytest.approx(0.6)
    assert result.adjusted_r_squared == pytest.approx(0.4666666666666667)
    assert result.slope_standard_error == pytest.approx(0.282842712474619)
    assert result.fitted == pytest.approx((2.8, 3.4, 4.0, 4.6, 5.2))
    assert result.residuals == pytest.approx((-0.8, 0.6, 1.0, -0.6, -0.2))
    assert result.n == 5


def test_simple_ols_rejects_nonfinite_mismatched_short_or_constant_predictors() -> None:
    with pytest.raises(ValueError, match="equal length"):
        simple_ols([1.0, 2.0, 3.0], [1.0, 2.0, 3.0, 4.0])
    with pytest.raises(ValueError, match="at least"):
        simple_ols([1.0, 2.0], [1.0, 2.0])
    with pytest.raises(ValueError, match="finite"):
        simple_ols([1.0, 2.0, float("inf")], [1.0, 2.0, 3.0])
    with pytest.raises(ValueError, match="vary"):
        simple_ols([1.0, 1.0, 1.0], [1.0, 2.0, 3.0])


def test_simple_ols_rejects_boolean_numeric_coercion() -> None:
    with pytest.raises(ValueError, match="numeric"):
        simple_ols([True, 2.0, 3.0], [1.0, 2.0, 3.0])
