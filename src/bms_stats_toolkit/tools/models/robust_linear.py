from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import math
import warnings as python_warnings

import numpy as np
import statsmodels.api as sm
from statsmodels.robust import norms, scale

from bms_stats_toolkit.tools._validation import (
    effective_max_rows,
    finite_scalar,
    finite_vector,
    significance_level,
)

_MAX_OBSERVATIONS = 10_000
_MAX_DESIGN_COLUMNS = 32
_MAX_CATEGORICAL_FACTORS = 8
_MAX_LEVELS_PER_FACTOR = 100
_MAX_ITERATIONS = 1_000
_CONVERGENCE_TOLERANCE = 1e-8
_TUNING_BOUNDS = {
    "huber_t": (0.5, 5.0, 1.345),
    "tukey_biweight": (1.0, 10.0, 4.685),
}


@dataclass(frozen=True, slots=True)
class RobustCoefficient:
    term: str
    estimate: float
    standard_error: float
    statistic: float
    p_value: float
    confidence_interval: tuple[float, float]
    reject: bool
    reference_distribution: str = "standard_normal_asymptotic"


@dataclass(frozen=True, slots=True)
class RobustLinearResult:
    coefficients: tuple[RobustCoefficient, ...]
    scale: float
    converged: bool
    iterations: int
    weights: tuple[float, ...]
    fitted: tuple[float, ...]
    residuals: tuple[float, ...]
    downweighted_observation_count: int
    design_columns: tuple[str, ...]
    design_rank: int
    categorical_levels: Mapping[str, tuple[str, ...]]
    reference_levels: Mapping[str, str]
    estimator: str
    scale_estimator: str
    tuning_constant: float
    covariance_estimator: str
    alpha: float
    warnings: tuple[str, ...]
    n_received: int
    n_analyzed: int
    method: str = field(default="statsmodels_robust_linear_model", init=False)
    method_version: str = field(default="1.0.0", init=False)


def _ordered_keys(
    rows: Sequence[Mapping[str, object]] | Mapping[str, object] | None,
    *,
    role: str,
    expected_rows: int,
) -> tuple[str, ...]:
    if rows is None or len(rows) == 0:
        return ()
    if isinstance(rows, Mapping):
        first_keys = tuple(rows.keys())
        if not first_keys or any(
            not isinstance(key, str) or not key for key in first_keys
        ):
            raise ValueError(f"{role} must contain named predictor columns")
        for col in rows.values():
            if (
                isinstance(col, (str, bytes))
                or not hasattr(col, "__len__")
                or len(col) != expected_rows
            ):
                raise ValueError(f"{role} row count must match response")
        return first_keys
    if len(rows) != expected_rows:
        raise ValueError(f"{role} row count must match response")
    first_keys = tuple(rows[0].keys())
    if not first_keys or any(not isinstance(key, str) or not key for key in first_keys):
        raise ValueError(f"{role} must contain named predictor columns")
    if len(first_keys) != len(set(first_keys)):
        raise ValueError(f"{role} predictor names must be unique")
    if any(tuple(row.keys()) != first_keys for row in rows):
        raise ValueError(f"all {role} rows must contain the same ordered keys")
    return first_keys


def _numeric_matrix(
    rows: Sequence[Mapping[str, object]] | Mapping[str, object] | None,
    keys: tuple[str, ...],
) -> np.ndarray:
    if not keys:
        return np.empty((0, 0), dtype=float)
    assert rows is not None
    if isinstance(rows, Mapping):
        cols: list[np.ndarray] = []
        for key in keys:
            col = rows[key]
            if isinstance(col, np.ndarray):
                if col.dtype == np.bool_:
                    raise ValueError(
                        "numeric predictors must contain numeric values, not booleans"
                    )
                if not np.issubdtype(col.dtype, np.number):
                    raise ValueError("numeric predictors must contain numeric values")
                arr = np.asarray(col, dtype=np.float64)
            else:
                raw = tuple(col)  # type: ignore[arg-type]
                if any(isinstance(v, (bool, np.bool_)) for v in raw):
                    raise ValueError(
                        "numeric predictors must contain numeric values, not booleans"
                    )
                try:
                    arr = np.asarray(raw, dtype=float)
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        "numeric predictors must contain numeric values"
                    ) from exc
            cols.append(arr)
        matrix = np.column_stack(cols)
    else:
        if any(isinstance(row[key], (bool, np.bool_)) for row in rows for key in keys):
            raise ValueError(
                "numeric predictors must contain numeric values, not booleans"
            )
        try:
            matrix = np.asarray(
                [[float(row[key]) for key in keys] for row in rows], dtype=float
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("numeric predictors must contain numeric values") from exc
    if not np.all(np.isfinite(matrix)):
        raise ValueError("numeric predictors must contain only finite values")
    for index, key in enumerate(keys):
        if float(np.ptp(matrix[:, index])) <= 0.0:
            raise ValueError(f"numeric predictor {key!r} must vary")
    return matrix


def _categorical_columns(
    rows: Sequence[Mapping[str, object]] | Mapping[str, object] | None,
    keys: tuple[str, ...],
    *,
    level_order: Mapping[str, Sequence[str]] | None,
    reference_levels: Mapping[str, str] | None,
) -> tuple[
    dict[str, list[tuple[str, np.ndarray]]],
    dict[str, tuple[str, ...]],
    dict[str, str],
]:
    if len(keys) > _MAX_CATEGORICAL_FACTORS:
        raise ValueError(
            f"categorical predictors must contain at most {_MAX_CATEGORICAL_FACTORS} factors"
        )
    supplied_orders = {} if level_order is None else dict(level_order)
    supplied_references = {} if reference_levels is None else dict(reference_levels)
    if set(supplied_orders) - set(keys):
        raise ValueError("categorical_level_order contains an unknown predictor")
    if set(supplied_references) - set(keys):
        raise ValueError("reference_levels contains an unknown predictor")
    if not keys:
        return {}, {}, {}
    assert rows is not None

    encoded: dict[str, list[tuple[str, np.ndarray]]] = {}
    ordered_levels: dict[str, tuple[str, ...]] = {}
    resolved_references: dict[str, str] = {}
    for key in keys:
        if isinstance(rows, Mapping):
            col = rows[key]
            raw_values = (
                tuple(col.tolist()) if isinstance(col, np.ndarray) else tuple(col)
            )  # type: ignore[arg-type]
        else:
            raw_values = tuple(row[key] for row in rows)
        if any(not isinstance(value, str) or not value for value in raw_values):
            raise ValueError(
                f"categorical predictor {key!r} must contain nonempty string labels"
            )
        observed = tuple(dict.fromkeys(raw_values))
        if not 2 <= len(observed) <= _MAX_LEVELS_PER_FACTOR:
            raise ValueError(
                f"categorical predictor {key!r} must contain between 2 and "
                f"{_MAX_LEVELS_PER_FACTOR} observed levels"
            )
        if key in supplied_orders:
            levels = tuple(supplied_orders[key])
            if (
                len(levels) != len(set(levels))
                or any(not isinstance(value, str) or not value for value in levels)
                or set(levels) != set(observed)
            ):
                raise ValueError(
                    f"categorical_level_order[{key!r}] must contain every "
                    "observed level exactly once"
                )
        else:
            levels = observed  # type: ignore[assignment]
        reference = supplied_references.get(key, levels[0])
        if reference not in levels:
            raise ValueError(f"reference_levels[{key!r}] is not an observed level")
        ordered_levels[key] = levels  # type: ignore[assignment]
        resolved_references[key] = reference
        encoded[key] = [
            (
                f"{key}[{level}]",
                np.asarray([value == level for value in raw_values], dtype=float),
            )
            for level in levels
            if level != reference
        ]
    return encoded, ordered_levels, resolved_references


def _interaction_terms(
    interactions: Sequence[Sequence[str]],
    predictor_columns: Mapping[str, list[tuple[str, np.ndarray]]],
) -> list[tuple[str, np.ndarray]]:
    generated: list[tuple[str, np.ndarray]] = []
    seen: set[frozenset[str]] = set()
    for interaction in interactions:
        terms = tuple(interaction)
        if len(terms) != 2 or any(not isinstance(term, str) for term in terms):
            raise ValueError(
                "each interaction must contain exactly two predictor names"
            )
        first, second = terms
        if first == second:
            raise ValueError("interaction terms must reference two distinct predictors")
        if first not in predictor_columns or second not in predictor_columns:
            raise ValueError("interaction references an unknown predictor")
        identity = frozenset(terms)
        if identity in seen:
            raise ValueError("duplicate interaction requested")
        seen.add(identity)
        for first_name, first_values in predictor_columns[first]:
            for second_name, second_values in predictor_columns[second]:
                generated.append(
                    (f"{first_name}:{second_name}", first_values * second_values)
                )
    return generated


def _design_matrix(
    n_rows: int,
    numeric_rows: Sequence[Mapping[str, object]] | None,
    categorical_rows: Sequence[Mapping[str, object]] | None,
    *,
    interactions: Sequence[Sequence[str]],
    include_intercept: bool,
    categorical_level_order: Mapping[str, Sequence[str]] | None,
    reference_levels: Mapping[str, str] | None,
) -> tuple[
    np.ndarray,
    tuple[str, ...],
    dict[str, tuple[str, ...]],
    dict[str, str],
]:
    if not isinstance(include_intercept, bool):
        raise ValueError("include_intercept must be a boolean")
    numeric_keys = _ordered_keys(
        numeric_rows, role="numeric_predictors", expected_rows=n_rows
    )
    categorical_keys = _ordered_keys(
        categorical_rows, role="categorical_predictors", expected_rows=n_rows
    )
    if not numeric_keys and not categorical_keys:
        raise ValueError("at least one predictor is required")
    if set(numeric_keys) & set(categorical_keys):
        raise ValueError("numeric and categorical predictor names must be distinct")

    numeric_matrix = _numeric_matrix(numeric_rows, numeric_keys)
    categorical, levels, references = _categorical_columns(
        categorical_rows,
        categorical_keys,
        level_order=categorical_level_order,
        reference_levels=reference_levels,
    )
    predictor_columns: dict[str, list[tuple[str, np.ndarray]]] = {
        key: [(key, numeric_matrix[:, index])] for index, key in enumerate(numeric_keys)
    }
    predictor_columns.update(categorical)

    columns: list[tuple[str, np.ndarray]] = []
    if include_intercept:
        columns.append(("Intercept", np.ones(n_rows, dtype=float)))
    for key in numeric_keys + categorical_keys:
        columns.extend(predictor_columns[key])
    columns.extend(_interaction_terms(interactions, predictor_columns))
    if len(columns) > _MAX_DESIGN_COLUMNS:
        raise ValueError(
            f"models may contain at most {_MAX_DESIGN_COLUMNS} design columns"
        )
    if not columns:
        raise ValueError("design matrix must contain at least one column")
    matrix = np.column_stack([column for _, column in columns])
    if n_rows <= matrix.shape[1]:
        raise ValueError(
            "robust regression requires positive residual degrees of freedom"
        )
    if np.linalg.matrix_rank(matrix) < matrix.shape[1]:
        raise ValueError("robust regression design matrix must have full column rank")
    return matrix, tuple(name for name, _ in columns), levels, references


def _max_iterations(value: int) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValueError("max_iterations must be an integer")
    result = int(value)
    if not 1 <= result <= _MAX_ITERATIONS:
        raise ValueError(f"max_iterations must be between 1 and {_MAX_ITERATIONS}")
    return result


def _norm_and_tuning(
    estimator: str, tuning_constant: float | None
) -> tuple[object, float]:
    if estimator not in _TUNING_BOUNDS:
        raise ValueError("estimator must be one of: huber_t, tukey_biweight")
    lower, upper, default = _TUNING_BOUNDS[estimator]
    tuning = (
        default
        if tuning_constant is None
        else finite_scalar(tuning_constant, name="tuning_constant")
    )
    if not lower <= tuning <= upper:
        raise ValueError(
            f"tuning_constant for {estimator} must be between {lower} and {upper}"
        )
    if estimator == "huber_t":
        return norms.HuberT(t=tuning), tuning
    return norms.TukeyBiweight(c=tuning), tuning


def _converged(fit_history: Mapping[str, object]) -> bool:
    weight_history = fit_history.get("weights")
    if not isinstance(weight_history, list) or len(weight_history) < 2:
        return False
    try:
        previous = np.asarray(weight_history[-2], dtype=float)
        current = np.asarray(weight_history[-1], dtype=float)
    except (TypeError, ValueError):
        return False
    return bool(
        previous.shape == current.shape
        and np.all(np.isfinite(previous))
        and np.all(np.isfinite(current))
        and np.all(np.abs(current - previous) <= _CONVERGENCE_TOLERANCE)
    )


def _finite_array(values: object, *, name: str) -> np.ndarray:
    array = np.asarray(values, dtype=float)
    if not np.all(np.isfinite(array)):
        raise ValueError(f"robust regression produced non-finite {name}")
    return array


def robust_linear(
    response: Sequence[float],
    *,
    numeric_predictors: Sequence[Mapping[str, object]] | None = None,
    categorical_predictors: Sequence[Mapping[str, object]] | None = None,
    interactions: Sequence[Sequence[str]] = (),
    include_intercept: bool = True,
    categorical_level_order: Mapping[str, Sequence[str]] | None = None,
    reference_levels: Mapping[str, str] | None = None,
    estimator: str = "huber_t",
    scale_estimator: str = "mad",
    tuning_constant: float | None = None,
    alpha: float = 0.05,
    max_iterations: int = 200,
) -> RobustLinearResult:
    outcome = finite_vector(response, name="response", minimum_size=3)
    max_obs = effective_max_rows(_MAX_OBSERVATIONS)
    if outcome.size > max_obs:
        raise ValueError(f"response must contain at most {max_obs} values")
    if float(np.ptp(outcome)) <= 0.0:
        raise ValueError("response must vary")
    level = significance_level(alpha)
    iteration_cap = _max_iterations(max_iterations)
    robust_norm, tuning = _norm_and_tuning(estimator, tuning_constant)
    if scale_estimator not in {"mad", "huber"}:
        raise ValueError("scale_estimator must be one of: mad, huber")
    resolved_scale: object = "mad" if scale_estimator == "mad" else scale.HuberScale()
    matrix, design_columns, levels, references = _design_matrix(
        int(outcome.size),
        numeric_predictors,
        categorical_predictors,
        interactions=interactions,
        include_intercept=include_intercept,
        categorical_level_order=categorical_level_order,
        reference_levels=reference_levels,
    )

    caught_warnings: list[str] = []
    try:
        with python_warnings.catch_warnings(record=True) as captured:
            python_warnings.simplefilter("always")
            model = sm.RLM(outcome, matrix, M=robust_norm)
            fitted_model = model.fit(
                maxiter=iteration_cap,
                tol=_CONVERGENCE_TOLERANCE,
                scale_est=resolved_scale,
                cov="H1",
                conv="weights",
            )
        caught_warnings.extend(str(item.message) for item in captured)
    except (ValueError, ZeroDivisionError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"robust regression fit failed: {exc}") from exc

    iterations = int(fitted_model.fit_history.get("iteration", iteration_cap))
    scale_value = float(fitted_model.scale)
    converged = _converged(fitted_model.fit_history)
    if not converged:
        raise ValueError(
            f"robust regression did not converge within {iteration_cap} iterations"
        )
    if not math.isfinite(scale_value) or scale_value <= 0.0:
        raise ValueError("robust regression scale is undefined or zero")

    estimates = _finite_array(fitted_model.params, name="coefficient estimates")
    standard_errors = _finite_array(fitted_model.bse, name="standard errors")
    statistics = _finite_array(fitted_model.tvalues, name="statistics")
    p_values = _finite_array(fitted_model.pvalues, name="p-values")
    intervals = _finite_array(
        fitted_model.conf_int(alpha=level), name="confidence intervals"
    )
    fitted = _finite_array(fitted_model.fittedvalues, name="fitted values")
    residuals = _finite_array(fitted_model.resid, name="residuals")
    weights = _finite_array(fitted_model.weights, name="observation weights")
    if np.any(weights < 0.0) or np.any(weights > 1.0 + 1e-12):
        raise ValueError("robust regression produced weights outside [0, 1]")
    weights = np.clip(weights, 0.0, 1.0)

    for index, value in enumerate(p_values):
        if value == 0.0:
            p_values[index] = np.nextafter(0.0, 1.0)
            caught_warnings.append(
                f"p-value for {design_columns[index]} underflowed and is reported "
                "as the smallest positive finite float"
            )
    coefficients = tuple(
        RobustCoefficient(
            term=term,
            estimate=float(estimates[index]),
            standard_error=float(standard_errors[index]),
            statistic=float(statistics[index]),
            p_value=float(p_values[index]),
            confidence_interval=(
                float(intervals[index, 0]),
                float(intervals[index, 1]),
            ),
            reject=bool(p_values[index] < level),
        )
        for index, term in enumerate(design_columns)
    )
    downweighted = int(np.count_nonzero(weights < 1.0 - 1e-12))
    if downweighted:
        caught_warnings.append(
            f"{downweighted} observation(s) received weight below 1; low weights "
            "identify observations for scientific review and do not authorize removal"
        )

    return RobustLinearResult(
        coefficients=coefficients,
        scale=scale_value,
        converged=True,
        iterations=iterations,
        weights=tuple(float(value) for value in weights),
        fitted=tuple(float(value) for value in fitted),
        residuals=tuple(float(value) for value in residuals),
        downweighted_observation_count=downweighted,
        design_columns=design_columns,
        design_rank=int(np.linalg.matrix_rank(matrix)),
        categorical_levels=levels,
        reference_levels=references,
        estimator=estimator,
        scale_estimator=scale_estimator,
        tuning_constant=tuning,
        covariance_estimator="H1",
        alpha=level,
        warnings=tuple(caught_warnings),
        n_received=int(outcome.size),
        n_analyzed=int(outcome.size),
    )
