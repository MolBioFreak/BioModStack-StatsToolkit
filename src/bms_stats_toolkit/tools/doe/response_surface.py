from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import math

import numpy as np
import statsmodels.api as sm

from bms_stats_toolkit.tools._validation import finite_vector


@dataclass(frozen=True, slots=True)
class ResponseSurfaceResult:
    terms: tuple[str, ...]
    coefficients: Mapping[str, float]
    p_values: Mapping[str, float | None]
    r_squared: float
    adjusted_r_squared: float | None
    aic: float | None
    bic: float | None
    stationary_point: Mapping[str, float] | None
    stationary_point_status: str
    predicted_at_stationary_point: float | None
    fitted: tuple[float, ...]
    residuals: tuple[float, ...]
    n: int
    method: str = field(default="statsmodels_quadratic_ols", init=False)
    method_version: str = field(default="1.0.0", init=False)


def _optional_finite(value: object) -> float | None:
    if value is None:
        return None
    try:
        scalar = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return scalar if math.isfinite(scalar) else None


def _design_terms(
    matrix: np.ndarray, factor_names: tuple[str, ...]
) -> tuple[np.ndarray, tuple[str, ...]]:
    arrays = [np.ones(matrix.shape[0], dtype=float)]
    names = ["Intercept"]
    for index, name in enumerate(factor_names):
        arrays.append(matrix[:, index])
        names.append(name)
    for index, name in enumerate(factor_names):
        arrays.append(matrix[:, index] ** 2)
        names.append(f"{name}^2")
    for first in range(len(factor_names)):
        for second in range(first + 1, len(factor_names)):
            arrays.append(matrix[:, first] * matrix[:, second])
            names.append(f"{factor_names[first]}:{factor_names[second]}")
    return np.vstack(arrays).T, tuple(names)


def fit_quadratic_response_surface(
    design_rows: Sequence[Mapping[str, float]]
    | Mapping[str, Sequence[float] | np.ndarray]
    | np.ndarray,
    response: Sequence[float] | np.ndarray,
) -> ResponseSurfaceResult:
    if isinstance(design_rows, Mapping):
        factor_names = tuple(design_rows.keys())
        if not factor_names or any(
            not isinstance(name, str) or not name for name in factor_names
        ):
            raise ValueError("design matrix must contain named factors")
        cols: list[np.ndarray] = []
        for name in factor_names:
            col = design_rows[name]
            if len(col) != len(response):
                raise ValueError("design matrix rows must match response values")
            if isinstance(col, np.ndarray):
                if col.dtype == np.bool_:
                    raise ValueError(
                        "design matrix factors must be numeric, not booleans"
                    )
                if not np.issubdtype(col.dtype, np.number):
                    raise ValueError("design matrix factors must be numeric")
                cols.append(np.asarray(col, dtype=np.float64))
            else:
                raw = tuple(col)
                if any(isinstance(v, (bool, np.bool_)) for v in raw):
                    raise ValueError(
                        "design matrix factors must be numeric, not booleans"
                    )
                try:
                    cols.append(np.asarray(raw, dtype=float))
                except (TypeError, ValueError) as exc:
                    raise ValueError("design matrix factors must be numeric") from exc
        matrix = np.column_stack(cols)
    elif isinstance(design_rows, np.ndarray):
        if (
            design_rows.ndim != 2
            or design_rows.shape[0] != len(response)
            or design_rows.shape[0] == 0
        ):
            raise ValueError("design matrix rows must match response values")
        if design_rows.shape[1] < 1:
            raise ValueError("design matrix must contain named factors")
        if design_rows.dtype == np.bool_:
            raise ValueError("design matrix factors must be numeric, not booleans")
        if not np.issubdtype(design_rows.dtype, np.number):
            raise ValueError("design matrix factors must be numeric")
        factor_names = tuple(f"x{i + 1}" for i in range(design_rows.shape[1]))
        matrix = np.asarray(design_rows, dtype=np.float64)
    else:
        if not design_rows or len(design_rows) != len(response):
            raise ValueError("design matrix rows must match response values")
        factor_names = tuple(design_rows[0].keys())
        if not factor_names or any(
            not isinstance(name, str) or not name for name in factor_names
        ):
            raise ValueError("design matrix must contain named factors")
        for row in design_rows:
            if tuple(row.keys()) != factor_names:
                raise ValueError(
                    "all design rows must contain the same ordered factors"
                )
            if any(isinstance(row[name], (bool, np.bool_)) for name in factor_names):
                raise ValueError("design matrix factors must be numeric, not booleans")

        try:
            matrix = np.asarray(
                [[float(row[name]) for name in factor_names] for row in design_rows],
                dtype=float,
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("design matrix factors must be numeric") from exc
    if not np.all(np.isfinite(matrix)):
        raise ValueError("design matrix factors must contain only finite values")
    outcome = finite_vector(response, name="response", minimum_size=2)

    model_matrix, term_names = _design_terms(matrix, factor_names)
    if model_matrix.shape[0] < model_matrix.shape[1]:
        raise ValueError(
            f"quadratic response surface requires at least {model_matrix.shape[1]} rows"
        )
    if np.linalg.matrix_rank(model_matrix) < model_matrix.shape[1]:
        raise ValueError(
            "quadratic response surface design matrix must have full column rank"
        )

    model = sm.OLS(outcome, model_matrix).fit()
    coefficients = {
        name: float(value) for name, value in zip(term_names, model.params, strict=True)
    }
    p_values = {
        name: _optional_finite(value)
        for name, value in zip(term_names, model.pvalues, strict=True)
    }

    linear = np.asarray([coefficients[name] for name in factor_names], dtype=float)
    hessian = np.zeros((len(factor_names), len(factor_names)), dtype=float)
    for index, name in enumerate(factor_names):
        hessian[index, index] = 2.0 * coefficients[f"{name}^2"]
    for first in range(len(factor_names)):
        for second in range(first + 1, len(factor_names)):
            value = coefficients[f"{factor_names[first]}:{factor_names[second]}"]
            hessian[first, second] = value
            hessian[second, first] = value

    stationary_point: dict[str, float] | None
    predicted: float | None
    status = "estimated"
    try:
        stationary_vector = -np.linalg.solve(hessian, linear)
        if not np.all(np.isfinite(stationary_vector)):
            raise np.linalg.LinAlgError("non-finite stationary point")
        if np.any(np.abs(stationary_vector) > 2.0):
            status = "estimated_outside_coded_region"
        stationary_point = {
            name: float(stationary_vector[index])
            for index, name in enumerate(factor_names)
        }
        stationary_terms, _ = _design_terms(
            stationary_vector.reshape(1, -1), factor_names
        )
        predicted = float(stationary_terms[0] @ np.asarray(model.params, dtype=float))
    except np.linalg.LinAlgError:
        stationary_point = None
        predicted = None
        status = "not_estimable_singular_hessian"

    return ResponseSurfaceResult(
        terms=term_names,
        coefficients=coefficients,
        p_values=p_values,
        r_squared=float(model.rsquared),
        adjusted_r_squared=_optional_finite(model.rsquared_adj),
        aic=_optional_finite(model.aic),
        bic=_optional_finite(model.bic),
        stationary_point=stationary_point,
        stationary_point_status=status,
        predicted_at_stationary_point=predicted,
        fitted=tuple(float(value) for value in model.fittedvalues),
        residuals=tuple(float(value) for value in model.resid),
        n=int(model.nobs),
    )
