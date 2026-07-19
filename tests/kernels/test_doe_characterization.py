from __future__ import annotations

import pytest

from bms_stats_toolkit.tools.doe.designs import generate_design
from bms_stats_toolkit.tools.doe.response_surface import fit_quadratic_response_surface


def test_full_factorial_characterizes_legacy_pydoe3_order_and_center_points() -> None:
    result = generate_design("full_factorial", n_factors=2, center_points=1)

    assert result.method == "pydoe3_ff2n"
    assert result.method_version == "1.0.0"
    assert result.factor_names == ("X1", "X2")
    assert result.matrix == (
        (-1.0, -1.0),
        (-1.0, 1.0),
        (1.0, -1.0),
        (1.0, 1.0),
        (0.0, 0.0),
    )
    assert result.n_runs == 5
    assert result.requested_center_points == 1


def test_fractional_factorial_characterizes_legacy_product_generator() -> None:
    result = generate_design("fractional_factorial", n_factors=3, center_points=1)

    assert result.method == "pydoe3_ff2n_product_generator"
    assert result.matrix == (
        (-1.0, -1.0, 1.0),
        (-1.0, 1.0, -1.0),
        (1.0, -1.0, -1.0),
        (1.0, 1.0, 1.0),
        (0.0, 0.0, 0.0),
    )


def test_other_retained_design_families_have_characterized_run_counts() -> None:
    central = generate_design("central_composite", n_factors=2, center_points=2)
    box = generate_design("box_behnken", n_factors=3, center_points=2)
    plackett = generate_design("plackett_burman", n_factors=3, center_points=2)

    assert central.method == "pydoe3_ccdesign_orthogonal_circumscribed"
    assert central.n_runs == 12
    assert central.matrix[-2:] == ((0.0, 0.0), (0.0, 0.0))
    assert box.method == "pydoe3_bbdesign"
    assert box.n_runs == 14
    assert box.matrix[-2:] == ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    assert plackett.method == "pydoe3_pbdesign"
    assert plackett.n_runs == 6
    assert plackett.matrix[-2:] == ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))


def test_quadratic_response_surface_characterizes_legacy_statsmodels_kernel() -> None:
    rows = [{"X1": x1, "X2": x2} for x1 in (-1.0, 0.0, 1.0) for x2 in (-1.0, 0.0, 1.0)]
    response = [
        5.0
        + 2.0 * row["X1"]
        - 3.0 * row["X2"]
        + 1.5 * row["X1"] ** 2
        + 0.5 * row["X2"] ** 2
        + 0.75 * row["X1"] * row["X2"]
        for row in rows
    ]

    result = fit_quadratic_response_surface(rows, response)

    assert result.method == "statsmodels_quadratic_ols"
    assert result.method_version == "1.0.0"
    assert result.terms == ("Intercept", "X1", "X2", "X1^2", "X2^2", "X1:X2")
    assert result.coefficients == pytest.approx(
        {
            "Intercept": 5.0,
            "X1": 2.0,
            "X2": -3.0,
            "X1^2": 1.5,
            "X2^2": 0.5,
            "X1:X2": 0.75,
        }
    )
    assert result.r_squared == pytest.approx(1.0)
    assert result.n == 9


def test_doe_kernels_reject_unsupported_or_malformed_inputs() -> None:
    with pytest.raises(ValueError, match="design_type"):
        generate_design("unknown", n_factors=2)
    with pytest.raises(ValueError, match="between 1 and 8"):
        generate_design("full_factorial", n_factors=9)
    with pytest.raises(ValueError, match="at least three"):
        generate_design("box_behnken", n_factors=2)
    with pytest.raises(ValueError, match="rows must match"):
        fit_quadratic_response_surface([{"X1": -1.0}, {"X1": 1.0}], [1.0])
    with pytest.raises(ValueError, match="same ordered factors"):
        fit_quadratic_response_surface([{"X1": -1.0}, {"X2": 1.0}], [1.0, 2.0])
    with pytest.raises(ValueError, match="at most 100"):
        generate_design("full_factorial", n_factors=2, center_points=101)


def test_response_surface_reports_unclipped_stationary_point_outside_coded_region() -> (
    None
):
    rows = [{"X1": value} for value in (-2.0, -1.0, 0.0, 1.0, 2.0)]
    response = [1.0 + 10.0 * row["X1"] + row["X1"] ** 2 for row in rows]

    result = fit_quadratic_response_surface(rows, response)

    assert result.stationary_point == pytest.approx({"X1": -5.0})
    assert result.stationary_point_status == "estimated_outside_coded_region"


def test_response_surface_rejects_boolean_factor_values() -> None:
    rows = [{"X1": value} for value in (True, -1.0, 0.0, 1.0, 2.0)]
    with pytest.raises(ValueError, match="numeric"):
        fit_quadratic_response_surface(rows, [1.0, 2.0, 3.0, 4.0, 5.0])
