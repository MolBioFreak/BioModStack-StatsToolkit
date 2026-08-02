from __future__ import annotations

import numpy as np
import pytest
import statsmodels.api as sm
from statsmodels.robust import norms

from bms_stats_toolkit.tools.models.robust_linear import robust_linear


def test_huber_robust_linear_matches_statsmodels_and_downweights_outlier() -> None:
    x = np.arange(12.0)
    noise = np.asarray(
        [0.1, -0.2, 0.2, -0.1, 0.0, 0.15, -0.1, 0.1, -0.2, 0.2, 0.0, 0.1]
    )
    response = 1.5 + 2.25 * x + noise
    response[-1] += 30.0
    numeric_rows = [{"dose": float(value)} for value in x]

    result = robust_linear(
        response,
        numeric_predictors=numeric_rows,
        estimator="huber_t",
        scale_estimator="mad",
        max_iterations=200,
    )
    design = sm.add_constant(x, has_constant="add")
    oracle = sm.RLM(response, design, M=norms.HuberT(t=1.345)).fit(
        maxiter=200,
        tol=1e-8,
        scale_est="mad",
        cov="H1",
        conv="weights",
    )

    assert result.design_columns == ("Intercept", "dose")
    assert [
        coefficient.estimate for coefficient in result.coefficients
    ] == pytest.approx(oracle.params)
    assert [
        coefficient.standard_error for coefficient in result.coefficients
    ] == pytest.approx(oracle.bse)
    assert result.scale == pytest.approx(oracle.scale)
    assert result.weights == pytest.approx(oracle.weights)
    assert result.weights[-1] < 0.1
    assert result.downweighted_observation_count >= 1
    assert result.converged is True
    assert result.iterations < 200
    assert result.n_received == result.n_analyzed == 12
    assert result.estimator == "huber_t"
    assert result.tuning_constant == pytest.approx(1.345)
    assert any(
        "review" in warning and "removal" in warning for warning in result.warnings
    )


def test_tukey_robust_linear_builds_categorical_interaction_design_without_formula() -> (
    None
):
    dose = [0.0, 1.0, 2.0, 3.0] * 3
    treatment = ["control"] * 4 + ["drug"] * 4 + ["control"] * 4
    response = [
        1.1,
        2.9,
        5.2,
        6.8,
        2.2,
        5.1,
        7.7,
        10.8,
        0.9,
        3.2,
        4.8,
        7.1,
    ]

    result = robust_linear(
        response,
        numeric_predictors=[{"dose": value} for value in dose],
        categorical_predictors=[{"treatment": value} for value in treatment],
        interactions=[("dose", "treatment")],
        estimator="tukey_biweight",
        scale_estimator="huber",
        tuning_constant=4.685,
    )

    assert result.design_columns == (
        "Intercept",
        "dose",
        "treatment[drug]",
        "dose:treatment[drug]",
    )
    assert result.categorical_levels == {"treatment": ("control", "drug")}
    assert result.reference_levels == {"treatment": "control"}
    assert result.design_rank == 4
    assert len(result.coefficients) == 4
    assert len(result.fitted) == len(result.residuals) == len(result.weights) == 12
    assert all(np.isfinite(result.fitted))
    assert all(0.0 <= weight <= 1.0 for weight in result.weights)
    assert result.scale_estimator == "huber"


def test_robust_linear_honors_explicit_categorical_order_and_reference() -> None:
    result = robust_linear(
        [1.0, 2.0, 4.0, 5.0, 7.0, 8.0],
        categorical_predictors=[
            {"batch": value} for value in ["b", "a", "c", "b", "a", "c"]
        ],
        categorical_level_order={"batch": ["c", "b", "a"]},
        reference_levels={"batch": "b"},
    )

    assert result.categorical_levels == {"batch": ("c", "b", "a")}
    assert result.reference_levels == {"batch": "b"}
    assert result.design_columns == ("Intercept", "batch[c]", "batch[a]")


def test_robust_linear_rejects_nonconvergence_instead_of_returning_fit() -> None:
    with pytest.raises(ValueError, match="did not converge"):
        robust_linear(
            [1.0, 2.2, 2.8, 4.1, 5.2, 20.0],
            numeric_predictors=[{"x": float(value)} for value in range(6)],
            max_iterations=1,
        )


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({}, "at least one predictor"),
        ({"numeric_predictors": [{"x": 1.0}] * 6}, "vary"),
        (
            {
                "numeric_predictors": [
                    {"x": float(index), "duplicate": float(index)} for index in range(6)
                ]
            },
            "full column rank",
        ),
        (
            {"numeric_predictors": [{"x": float(index)} for index in range(5)]},
            "row count",
        ),
        (
            {
                "numeric_predictors": [
                    {"x": float(index)} if index != 3 else {"other": 3.0}
                    for index in range(6)
                ]
            },
            "same ordered keys",
        ),
    ],
)
def test_robust_linear_rejects_unidentified_or_malformed_designs(
    kwargs: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        robust_linear([1.0, 2.0, 3.2, 4.1, 5.2, 6.1], **kwargs)


def test_robust_linear_rejects_nonfinite_boolean_and_invalid_options() -> None:
    rows = [{"x": float(value)} for value in range(6)]
    with pytest.raises(ValueError, match="finite"):
        robust_linear([1.0, 2.0, float("nan"), 4.0, 5.0, 6.0], numeric_predictors=rows)
    with pytest.raises(ValueError, match="numeric"):
        robust_linear(
            [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
            numeric_predictors=[{"x": True}] + rows[1:],
        )
    with pytest.raises(ValueError, match="tuning_constant"):
        robust_linear(
            [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
            numeric_predictors=rows,
            estimator="huber_t",
            tuning_constant=20.0,
        )
    with pytest.raises(ValueError, match="max_iterations"):
        robust_linear(
            [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
            numeric_predictors=rows,
            max_iterations=True,
        )


def test_robust_linear_enforces_design_column_cap() -> None:
    numeric_rows = [
        {f"x{column}": float(row ** (column + 1)) for column in range(32)}
        for row in range(40)
    ]
    with pytest.raises(ValueError, match="at most 32 design columns"):
        robust_linear(
            [float(row) + (row % 3) * 0.1 for row in range(40)],
            numeric_predictors=numeric_rows,
        )
