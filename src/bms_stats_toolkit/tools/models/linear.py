from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
import math
from typing import Any

import numpy as np
import statsmodels.api as sm

from bms_stats_toolkit.tools._validation import finite_vector


@dataclass(frozen=True, slots=True)
class SimpleOLSResult:
    intercept: float
    slope: float
    r_squared: float
    adjusted_r_squared: float
    slope_p_value: float | None
    intercept_p_value: float | None
    slope_standard_error: float | None
    f_statistic: float | None
    f_p_value: float | None
    aic: float | None
    bic: float | None
    fitted: tuple[float, ...]
    residuals: tuple[float, ...]
    n: int
    method: str = field(default="statsmodels_ols", init=False)
    method_version: str = field(default="1.0.0", init=False)


def _optional_finite(value: Any) -> float | None:
    if value is None:
        return None
    scalar = float(value)
    return scalar if math.isfinite(scalar) else None


def simple_ols(x_values: Iterable[float], y_values: Iterable[float]) -> SimpleOLSResult:
    x = finite_vector(x_values, name="x_values", minimum_size=3)
    y = finite_vector(y_values, name="y_values", minimum_size=3)
    if x.size != y.size:
        raise ValueError("x_values and y_values must have equal length")
    if float(np.ptp(x)) <= 0.0:
        raise ValueError("x_values must vary")
    if float(np.ptp(y)) <= 0.0:
        raise ValueError("y_values must vary")

    design = sm.add_constant(x, has_constant="add")
    model = sm.OLS(y, design).fit()
    return SimpleOLSResult(
        intercept=float(model.params[0]),
        slope=float(model.params[1]),
        r_squared=float(model.rsquared),
        adjusted_r_squared=float(model.rsquared_adj),
        slope_p_value=_optional_finite(model.pvalues[1]),
        intercept_p_value=_optional_finite(model.pvalues[0]),
        slope_standard_error=_optional_finite(model.bse[1]),
        f_statistic=_optional_finite(model.fvalue),
        f_p_value=_optional_finite(model.f_pvalue),
        aic=_optional_finite(model.aic),
        bic=_optional_finite(model.bic),
        fitted=tuple(float(value) for value in model.fittedvalues),
        residuals=tuple(float(value) for value in model.resid),
        n=int(model.nobs),
    )
