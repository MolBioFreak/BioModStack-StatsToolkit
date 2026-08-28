from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import math
from typing import Any, Literal

import numpy as np
import statsmodels
import statsmodels.api as sm
from statsmodels.stats.diagnostic import het_breuschpagan
from statsmodels.stats.outliers_influence import OLSInfluence, variance_inflation_factor
from statsmodels.stats.stattools import durbin_watson, jarque_bera

from bms_stats_toolkit.tools._validation import finite_vector, significance_level
from bms_stats_toolkit.tools.models.design_matrix import (
    CategoricalEncoding,
    DesignColumn,
    build_design_matrix,
)

CovarianceEstimator = Literal["nonrobust", "hc3"]
_SMALLEST_POSITIVE_FLOAT = float(np.nextafter(0.0, 1.0))


@dataclass(frozen=True, slots=True)
class CoefficientResult:
    term_id: str
    label: str
    estimate: float
    standard_error: float
    statistic: float
    degrees_of_freedom: float
    p_value: float
    confidence_interval: tuple[float, float]
    reject: bool
    reference_distribution: str


@dataclass(frozen=True, slots=True)
class VIFResult:
    term_id: str
    value: float


@dataclass(frozen=True, slots=True)
class DiagnosticTest:
    name: str
    status: str
    statistic: float | None
    p_value: float | None
    details: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True, slots=True)
class OLSDiagnostics:
    condition_number: float
    variance_inflation_factors: tuple[VIFResult, ...]
    durbin_watson: float
    jarque_bera: DiagnosticTest
    breusch_pagan: DiagnosticTest
    leverage_review_threshold: float
    cooks_distance_review_threshold: float
    interpretation: str = (
        "diagnostic statistics are advisory and do not prove assumptions hold"
    )


@dataclass(frozen=True, slots=True)
class MultipleOLSResult:
    n: int
    n_received: int
    n_analyzed: int
    design_rank: int
    residual_degrees_of_freedom: float
    r_squared: float
    adjusted_r_squared: float
    f_statistic: float | None
    f_p_value: float | None
    aic: float
    bic: float
    rmse: float
    coefficients: tuple[CoefficientResult, ...]
    design_columns: tuple[DesignColumn, ...]
    categorical_encodings: tuple[CategoricalEncoding, ...]
    fitted: tuple[float, ...]
    residuals: tuple[float, ...]
    standardized_residuals: tuple[float, ...]
    leverage: tuple[float, ...]
    cooks_distance: tuple[float, ...]
    diagnostics: OLSDiagnostics
    covariance: CovarianceEstimator
    alpha: float
    confidence_level: float
    sign_convention: str
    warnings: tuple[str, ...]
    backend_package: str = field(default="statsmodels", init=False)
    backend_version: str = field(default=statsmodels.__version__, init=False)
    method: str = field(default="statsmodels_multiple_ols", init=False)
    method_version: str = field(default="1.0.0", init=False)


def _finite(value: Any, *, name: str) -> float:
    array = np.asarray(value)
    if array.size != 1:
        raise ValueError(f"{name} must be a scalar")
    scalar = float(array.reshape(-1)[0])
    if not math.isfinite(scalar):
        raise ValueError(f"{name} is undefined for the supplied design")
    return scalar


def _optional_finite(value: Any) -> float | None:
    if value is None:
        return None
    array = np.asarray(value)
    if array.size != 1:
        return None
    scalar = float(array.reshape(-1)[0])
    return scalar if math.isfinite(scalar) else None


def _p_value(value: Any, warnings: list[str], *, name: str) -> float:
    scalar = _finite(value, name=name)
    if not 0.0 <= scalar <= 1.0:
        raise ValueError(f"{name} is outside the valid probability range")
    if scalar == 0.0:
        if "p_value_underflow" not in warnings:
            warnings.append("p_value_underflow")
        return _SMALLEST_POSITIVE_FLOAT
    return scalar


def _finite_tuple(values: Any, *, name: str) -> tuple[float, ...]:
    array = np.asarray(values, dtype=float).reshape(-1)
    if not np.all(np.isfinite(array)):
        raise ValueError(f"{name} is undefined for the supplied design")
    return tuple(float(value) for value in array)


def multiple_ols(
    response: Sequence[float],
    *,
    numeric_predictors: Sequence[Mapping[str, object]] | None = None,
    categorical_predictors: Sequence[Mapping[str, object]] | None = None,
    interactions: Sequence[Sequence[str]] = (),
    include_intercept: bool = True,
    alpha: float = 0.05,
    level_orders: Mapping[str, Sequence[str]] | None = None,
    reference_levels: Mapping[str, str] | None = None,
    covariance: CovarianceEstimator = "hc3",
) -> MultipleOLSResult:
    outcome = finite_vector(response, name="response", minimum_size=3)
    if float(np.ptp(outcome)) <= 0.0:
        raise ValueError("response must vary")
    level = significance_level(alpha)
    if covariance not in ("nonrobust", "hc3"):
        raise ValueError("covariance must be 'nonrobust' or 'hc3'")

    design = build_design_matrix(
        n_rows=int(outcome.size),
        numeric_predictors=numeric_predictors,
        categorical_predictors=categorical_predictors,
        interactions=interactions,
        include_intercept=include_intercept,
        level_orders=level_orders,
        reference_levels=reference_levels,
    )
    rank = int(np.linalg.matrix_rank(design.matrix))
    if rank != design.matrix.shape[1]:
        raise ValueError("fixed-effect design matrix must have full column rank")
    residual_df = int(outcome.size) - rank
    if residual_df <= 0:
        raise ValueError("model requires positive residual degrees of freedom")

    ordinary = sm.OLS(outcome, design.matrix).fit()
    residual_sum_squares = _finite(ordinary.ssr, name="residual sum of squares")
    scale = max(1.0, float(np.dot(outcome, outcome)))
    if residual_sum_squares <= np.finfo(float).eps * scale:
        raise ValueError("model diagnostics are undefined for a perfect residual fit")
    fitted = (
        ordinary
        if covariance == "nonrobust"
        else ordinary.get_robustcov_results(cov_type="HC3", use_t=True)
    )
    warnings: list[str] = []
    confidence = np.asarray(fitted.conf_int(alpha=level), dtype=float)
    coefficients: list[CoefficientResult] = []
    reference_distribution = "student_t" if covariance == "nonrobust" else "hc3_t"
    for index, column in enumerate(design.columns):
        p_value = _p_value(
            fitted.pvalues[index], warnings, name=f"p-value for {column.column_id}"
        )
        lower = _finite(
            confidence[index, 0], name=f"lower confidence limit for {column.column_id}"
        )
        upper = _finite(
            confidence[index, 1], name=f"upper confidence limit for {column.column_id}"
        )
        coefficients.append(
            CoefficientResult(
                term_id=column.column_id,
                label=column.label,
                estimate=_finite(
                    fitted.params[index], name=f"estimate for {column.column_id}"
                ),
                standard_error=_finite(
                    fitted.bse[index], name=f"standard error for {column.column_id}"
                ),
                statistic=_finite(
                    fitted.tvalues[index], name=f"statistic for {column.column_id}"
                ),
                degrees_of_freedom=float(fitted.df_resid),
                p_value=p_value,
                confidence_interval=(lower, upper),
                reject=bool(p_value < level),
                reference_distribution=reference_distribution,
            )
        )

    influence = OLSInfluence(ordinary)
    standardized = _finite_tuple(
        influence.resid_studentized_internal, name="standardized residuals"
    )
    leverage = _finite_tuple(influence.hat_matrix_diag, name="leverage")
    cooks_distance = _finite_tuple(influence.cooks_distance[0], name="Cook's distance")

    vif_values: list[VIFResult] = []
    non_intercept_count = sum(column.kind != "intercept" for column in design.columns)
    for index, column in enumerate(design.columns):
        if column.kind == "intercept":
            continue
        vif = (
            1.0
            if non_intercept_count == 1 and not include_intercept
            else variance_inflation_factor(design.matrix, index)
        )
        vif_values.append(
            VIFResult(
                term_id=column.column_id,
                value=_finite(vif, name=f"VIF for {column.column_id}"),
            )
        )

    jb_statistic, jb_p, skew, kurtosis = jarque_bera(ordinary.resid)
    jb_p_value = _p_value(jb_p, warnings, name="Jarque-Bera p-value")
    jarque_bera_result = DiagnosticTest(
        name="jarque_bera",
        status="computed",
        statistic=_finite(jb_statistic, name="Jarque-Bera statistic"),
        p_value=jb_p_value,
        details=(
            ("skew", _finite(skew, name="residual skew")),
            ("kurtosis", _finite(kurtosis, name="residual kurtosis")),
        ),
    )
    if include_intercept:
        lm_stat, lm_p, _, _ = het_breuschpagan(ordinary.resid, design.matrix)
        bp_result = DiagnosticTest(
            name="breusch_pagan",
            status="computed",
            statistic=_finite(lm_stat, name="Breusch-Pagan statistic"),
            p_value=_p_value(lm_p, warnings, name="Breusch-Pagan p-value"),
        )
    else:
        warnings.append("breusch_pagan_requires_intercept")
        bp_result = DiagnosticTest(
            name="breusch_pagan",
            status="not_computed_without_intercept",
            statistic=None,
            p_value=None,
        )

    f_statistic = _optional_finite(fitted.fvalue)
    f_p_value = _optional_finite(fitted.f_pvalue)
    if f_p_value == 0.0:
        warnings.append("p_value_underflow")
        f_p_value = _SMALLEST_POSITIVE_FLOAT
    n = int(outcome.size)
    diagnostics = OLSDiagnostics(
        condition_number=_finite(ordinary.condition_number, name="condition number"),
        variance_inflation_factors=tuple(vif_values),
        durbin_watson=_finite(
            durbin_watson(ordinary.resid), name="Durbin-Watson statistic"
        ),
        jarque_bera=jarque_bera_result,
        breusch_pagan=bp_result,
        leverage_review_threshold=float(2 * rank / n),
        cooks_distance_review_threshold=float(4 / n),
    )
    return MultipleOLSResult(
        n=n,
        n_received=n,
        n_analyzed=n,
        design_rank=rank,
        residual_degrees_of_freedom=float(fitted.df_resid),
        r_squared=_finite(ordinary.rsquared, name="R-squared"),
        adjusted_r_squared=_finite(ordinary.rsquared_adj, name="adjusted R-squared"),
        f_statistic=f_statistic,
        f_p_value=f_p_value,
        aic=_finite(ordinary.aic, name="AIC"),
        bic=_finite(ordinary.bic, name="BIC"),
        rmse=float(math.sqrt(residual_sum_squares / n)),
        coefficients=tuple(coefficients),
        design_columns=design.columns,
        categorical_encodings=design.categorical_encodings,
        fitted=_finite_tuple(ordinary.fittedvalues, name="fitted values"),
        residuals=_finite_tuple(ordinary.resid, name="residuals"),
        standardized_residuals=standardized,
        leverage=leverage,
        cooks_distance=cooks_distance,
        diagnostics=diagnostics,
        covariance=covariance,
        alpha=level,
        confidence_level=1.0 - level,
        sign_convention="coefficients follow returned design columns",
        warnings=tuple(dict.fromkeys(warnings)),
    )
