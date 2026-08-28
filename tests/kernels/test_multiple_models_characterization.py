from __future__ import annotations

from dataclasses import asdict
import json
import math

import numpy as np
import pytest
import statsmodels.api as sm

from bms_stats_toolkit.tools.models.design_matrix import build_design_matrix
from bms_stats_toolkit.tools.models.mixed_linear import (
    MixedModelFitError,
    linear_mixed_effects,
)
from bms_stats_toolkit.tools.models.multiple_linear import multiple_ols


def _assert_finite_json(value: object) -> None:
    encoded = json.dumps(value, allow_nan=False)
    assert encoded


def _regression_fixture() -> tuple[
    list[float], list[dict[str, float]], list[dict[str, str]]
]:
    dose = [0.0, 1.0, 2.0, 3.0] * 3
    batch = ["B"] * 4 + ["A"] * 4 + ["C"] * 4
    noise = [0.1, -0.2, 0.15, -0.05, -0.1, 0.2, -0.15, 0.05, 0.2, -0.1, 0.05, -0.2]
    response = [
        4.0
        + 1.5 * x
        + (1.0 if level == "A" else -0.5 if level == "C" else 0.0)
        + (0.4 * x if level == "A" else -0.25 * x if level == "C" else 0.0)
        + error
        for x, level, error in zip(dose, batch, noise, strict=True)
    ]
    return (
        response,
        [{"dose": value} for value in dose],
        [{"batch": value} for value in batch],
    )


def test_design_matrix_is_deterministic_treatment_coded_and_bounded() -> None:
    numeric = [
        {"zeta": 1.0, "alpha": 4.0},
        {"alpha": 5.0, "zeta": 2.0},
        {"zeta": 3.0, "alpha": 6.0},
    ]
    categorical = [{"plate": value} for value in ("p2", "p1", "p3")]

    design = build_design_matrix(
        n_rows=3,
        numeric_predictors=numeric,
        categorical_predictors=categorical,
        interactions=(("zeta", "plate"),),
        level_orders={"plate": ("p3", "p2", "p1")},
        reference_levels={"plate": "p2"},
    )

    assert design.column_ids == (
        "intercept",
        "numeric:alpha",
        "numeric:zeta",
        "categorical:plate[p3]",
        "categorical:plate[p1]",
        "interaction:numeric:zeta*categorical:plate[p3]",
        "interaction:numeric:zeta*categorical:plate[p1]",
    )
    assert design.categorical_encodings[0].levels == ("p3", "p2", "p1")
    assert design.categorical_encodings[0].reference_level == "p2"
    assert design.matrix == pytest.approx(
        np.asarray(
            [
                [1.0, 4.0, 1.0, 0.0, 0.0, 0.0, 0.0],
                [1.0, 5.0, 2.0, 0.0, 1.0, 0.0, 2.0],
                [1.0, 6.0, 3.0, 1.0, 0.0, 3.0, 0.0],
            ]
        )
    )


def test_multiple_ols_matches_statsmodels_hc3_oracle_with_interaction() -> None:
    response, numeric, categorical = _regression_fixture()
    design = build_design_matrix(
        n_rows=len(response),
        numeric_predictors=numeric,
        categorical_predictors=categorical,
        interactions=(("dose", "batch"),),
    )
    oracle = sm.OLS(np.asarray(response), design.matrix).fit(cov_type="HC3", use_t=True)

    result = multiple_ols(
        response,
        numeric_predictors=numeric,
        categorical_predictors=categorical,
        interactions=(("dose", "batch"),),
    )

    assert result.method == "statsmodels_multiple_ols"
    assert result.method_version == "1.0.0"
    assert result.covariance == "hc3"
    assert result.n == len(response)
    assert result.n_received == result.n_analyzed == len(response)
    assert result.design_rank == len(result.design_columns)
    assert result.residual_degrees_of_freedom == pytest.approx(oracle.df_resid)
    assert [item.estimate for item in result.coefficients] == pytest.approx(
        oracle.params
    )
    assert [item.standard_error for item in result.coefficients] == pytest.approx(
        oracle.bse
    )
    assert result.fitted == pytest.approx(oracle.fittedvalues)
    assert result.residuals == pytest.approx(oracle.resid)
    assert len(result.standardized_residuals) == len(response)
    assert len(result.leverage) == len(response)
    assert len(result.cooks_distance) == len(response)
    assert result.diagnostics.breusch_pagan.status == "computed"
    assert result.sign_convention == "coefficients follow returned design columns"
    _assert_finite_json(asdict(result))


def test_multiple_ols_supports_declared_nonrobust_no_intercept_model() -> None:
    result = multiple_ols(
        [2.1, 4.2, 5.9, 8.1, 10.2],
        numeric_predictors=[{"x": value} for value in (1, 2, 3, 4, 5)],
        include_intercept=False,
        covariance="nonrobust",
    )

    assert result.covariance == "nonrobust"
    assert result.design_columns[0].column_id == "numeric:x"
    assert result.diagnostics.breusch_pagan.status == "not_computed_without_intercept"
    assert result.f_statistic is not None
    _assert_finite_json(asdict(result))


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({}, "at least one"),
        (
            {
                "numeric_predictors": [
                    {"x": 1.0},
                    {"x": 1.0},
                    {"x": 1.0},
                    {"x": 1.0},
                ]
            },
            "constant",
        ),
        (
            {
                "numeric_predictors": [
                    {"x": 1.0},
                    {"x": 2.0},
                    {"x": 3.0},
                    {"x": 4.0},
                ],
                "interactions": (("x", "missing"),),
            },
            "interaction",
        ),
        (
            {
                "numeric_predictors": [
                    {"x": 1.0, "twice_x": 2.0},
                    {"x": 2.0, "twice_x": 4.0},
                    {"x": 3.0, "twice_x": 6.0},
                    {"x": 4.0, "twice_x": 8.0},
                ]
            },
            "full column rank",
        ),
    ],
)
def test_multiple_ols_rejects_invalid_or_unidentified_designs(
    kwargs: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        multiple_ols([1.0, 2.1, 2.9, 4.2], **kwargs)


def test_multiple_ols_rejects_nonfinite_inputs_without_row_deletion() -> None:
    with pytest.raises(ValueError, match="finite"):
        multiple_ols(
            [1.0, 2.0, math.nan, 4.0],
            numeric_predictors=[{"x": value} for value in range(4)],
        )


def _mixed_intercept_fixture() -> tuple[list[float], list[dict[str, float]], list[str]]:
    group_effects = (-2.0, -1.4, -0.8, -0.2, 0.3, 0.9, 1.5, 2.1)
    within = (-2.0, -1.0, 0.0, 1.0, 2.0)
    errors = (0.12, -0.18, 0.04, 0.15, -0.09)
    response: list[float] = []
    predictors: list[dict[str, float]] = []
    groups: list[str] = []
    for group_index, group_effect in enumerate(group_effects):
        for position, x_value in enumerate(within):
            error = errors[(position + group_index) % len(errors)]
            response.append(10.0 + 0.8 * x_value + group_effect + error)
            predictors.append({"time": x_value})
            groups.append(f"subject-{group_index + 1}")
    return response, predictors, groups


def test_linear_mixed_effects_matches_statsmodels_random_intercept_oracle() -> None:
    response, predictors, groups = _mixed_intercept_fixture()
    fixed_design = build_design_matrix(
        n_rows=len(response), numeric_predictors=predictors
    )

    result = linear_mixed_effects(
        response,
        numeric_predictors=predictors,
        group_ids=groups,
        fit_method="ml",
        covariance_structure="independent",
    )
    oracle = sm.MixedLM(
        np.asarray(response),
        fixed_design.matrix,
        groups=np.asarray(groups),
        exog_re=np.ones((len(response), 1)),
    ).fit(reml=False, method=result.optimizer, maxiter=200, disp=False)

    assert result.method == "statsmodels_gaussian_mixedlm"
    assert result.method_version == "1.0.0"
    assert result.converged is True
    assert result.singular is False
    assert result.n_received == result.n_analyzed == len(response)
    assert result.group_count == 8
    assert [
        coefficient.estimate for coefficient in result.fixed_effects
    ] == pytest.approx(oracle.fe_params, rel=1e-6, abs=1e-7)
    assert result.residual_variance == pytest.approx(oracle.scale, rel=1e-6)
    assert result.random_covariance[0].covariance == pytest.approx(
        oracle.cov_re[0, 0], rel=1e-6
    )
    assert result.intraclass_correlation is not None
    assert 0.0 < result.marginal_r_squared < result.conditional_r_squared < 1.0
    assert len(result.group_random_effects) == result.group_count
    assert len(result.fitted) == len(response)
    assert result.diagnostics.singularity_tolerance > 0.0
    _assert_finite_json(asdict(result))


def test_linear_mixed_effects_supports_bounded_independent_random_slope() -> None:
    response, predictors, groups = _mixed_intercept_fixture()
    group_slopes = (-0.35, 0.3, -0.25, 0.2, -0.15, 0.1, -0.05, 0.4)
    response = [
        value + group_slopes[index // 5] * predictors[index]["time"]
        for index, value in enumerate(response)
    ]

    result = linear_mixed_effects(
        response,
        numeric_predictors=predictors,
        group_ids=groups,
        random_slope_predictors=predictors,
        fit_method="ml",
        covariance_structure="independent",
        max_iterations=500,
    )

    assert result.random_effect_terms == ("random_intercept", "random_slope:time")
    off_diagonal = [
        component
        for component in result.random_covariance
        if component.term_a != component.term_b
    ]
    assert len(off_diagonal) == 1
    assert off_diagonal[0].covariance == 0.0
    assert off_diagonal[0].correlation == 0.0
    assert result.intraclass_correlation is None
    assert "intraclass_correlation_not_defined_with_random_slopes" in result.warnings
    _assert_finite_json(asdict(result))

    unstructured = linear_mixed_effects(
        response,
        numeric_predictors=predictors,
        group_ids=groups,
        random_slope_predictors=predictors,
        fit_method="ml",
        covariance_structure="unstructured",
        max_iterations=500,
    )
    unstructured_cross_component = next(
        component
        for component in unstructured.random_covariance
        if component.term_a != component.term_b
    )
    assert unstructured_cross_component.covariance != 0.0
    assert -1.0 < unstructured_cross_component.correlation < 1.0
    _assert_finite_json(asdict(unstructured))


def test_models_package_exports_new_kernel_entrypoints() -> None:
    from bms_stats_toolkit.tools import models

    assert models.multiple_ols is multiple_ols
    assert models.linear_mixed_effects is linear_mixed_effects


def test_linear_mixed_effects_rejects_invalid_grouping_and_slope_bounds() -> None:
    response = [1.0, 1.8, 3.2, 3.9, 5.1, 6.2]
    predictors = [{"x": float(index)} for index in range(len(response))]
    with pytest.raises(ValueError, match="at least 3 groups"):
        linear_mixed_effects(
            response,
            numeric_predictors=predictors,
            group_ids=["a", "a", "a", "b", "b", "b"],
        )
    with pytest.raises(ValueError, match="maximum of 4"):
        linear_mixed_effects(
            response,
            numeric_predictors=predictors,
            group_ids=["a", "a", "b", "b", "c", "c"],
            random_slope_predictors=[
                {f"x{column}": float(index + column) for column in range(5)}
                for index in range(len(response))
            ],
        )
    with pytest.raises(ValueError, match="1 and 1000"):
        linear_mixed_effects(
            response,
            numeric_predictors=predictors,
            group_ids=["a", "a", "b", "b", "c", "c"],
            max_iterations=1001,
        )


def test_linear_mixed_effects_rejects_singular_fit_with_bounded_diagnostics() -> None:
    groups = [group for group in ("a", "b", "c", "d") for _ in range(4)]
    predictors = [{"x": float(index % 4)} for index in range(16)]
    response = [
        2.0 + 1.5 * row["x"] + (0.1, -0.1, 0.1, -0.1)[index % 4]
        for index, row in enumerate(predictors)
    ]

    with pytest.raises(MixedModelFitError) as caught:
        linear_mixed_effects(
            response,
            numeric_predictors=predictors,
            group_ids=groups,
            fit_method="ml",
        )

    assert (
        "singular" in str(caught.value).lower()
        or "converge" in str(caught.value).lower()
    )
    _assert_finite_json(caught.value.diagnostics)
