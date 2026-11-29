from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
import math

import numpy as np
from numpy.typing import NDArray
import pyarrow as pa

_COLUMNAR_MAX_ROWS: ContextVar[int | None] = ContextVar(
    "bms_columnar_max_rows", default=None
)


@contextmanager
def columnar_row_limit(max_rows: int | None) -> Iterator[None]:
    token = _COLUMNAR_MAX_ROWS.set(max_rows)
    try:
        yield
    finally:
        _COLUMNAR_MAX_ROWS.reset(token)


def effective_max_rows(inline_limit: int) -> int:
    columnar = _COLUMNAR_MAX_ROWS.get()
    if columnar is not None:
        return max(inline_limit, columnar)
    return inline_limit


def finite_vector(
    values: Iterable[float], *, name: str, minimum_size: int = 2
) -> NDArray[np.float64]:
    if isinstance(values, (pa.Array, pa.ChunkedArray)):
        if pa.types.is_boolean(values.type):
            raise ValueError(f"{name} must contain numeric values, not booleans")
        if not (
            pa.types.is_integer(values.type)
            or pa.types.is_floating(values.type)
            or pa.types.is_decimal(values.type)
        ):
            raise ValueError(f"{name} must contain numeric values")
        if values.null_count > 0:
            raise ValueError(f"{name} must contain only finite values")
        values = values.to_numpy(zero_copy_only=False)
    if isinstance(values, np.ndarray):
        if values.dtype == np.bool_ or np.issubdtype(values.dtype, np.bool_):
            raise ValueError(f"{name} must contain numeric values, not booleans")
        if values.ndim != 1:
            raise ValueError(f"{name} must be a one-dimensional vector")
        if values.size < minimum_size:
            raise ValueError(f"{name} must contain at least {minimum_size} values")
        if np.issubdtype(values.dtype, np.number):
            vector = np.asarray(values, dtype=np.float64)
            if not np.all(np.isfinite(vector)):
                raise ValueError(f"{name} must contain only finite values")
            return vector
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
