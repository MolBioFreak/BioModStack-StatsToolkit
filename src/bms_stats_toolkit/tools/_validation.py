from __future__ import annotations

from collections.abc import Iterable
import math

import numpy as np
from numpy.typing import NDArray


def finite_vector(
    values: Iterable[float], *, name: str, minimum_size: int = 2
) -> NDArray[np.float64]:
    raw_values = tuple(values)
    if any(isinstance(value, (bool, np.bool_)) for value in raw_values):
        raise ValueError(f"{name} must contain numeric values, not booleans")
    try:
        vector = np.asarray(raw_values, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must contain numeric values") from exc
    if vector.ndim != 1:
        raise ValueError(f"{name} must be a one-dimensional vector")
    if vector.size < minimum_size:
        raise ValueError(f"{name} must contain at least {minimum_size} values")
    if not np.all(np.isfinite(vector)):
        raise ValueError(f"{name} must contain only finite values")
    return vector.astype(np.float64, copy=False)


def finite_scalar(value: float, *, name: str) -> float:
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{name} must be a finite numeric value, not boolean")
    try:
        scalar = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite numeric value") from exc
    if not math.isfinite(scalar):
        raise ValueError(f"{name} must be a finite numeric value")
    return scalar


def significance_level(alpha: float) -> float:
    value = finite_scalar(alpha, name="alpha")
    if not 0.0 < value < 1.0:
        raise ValueError("alpha must be greater than 0 and less than 1")
    return value
