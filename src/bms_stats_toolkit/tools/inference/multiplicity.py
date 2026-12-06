from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from bms_stats_toolkit.tools._validation import (
    effective_max_rows,
    finite_vector,
    significance_level,
)


@dataclass(frozen=True, slots=True)
class PValueAdjustmentResult:
    original_p_values: tuple[float, ...]
    adjusted_p_values: tuple[float, ...]
    reject: tuple[bool, ...]
    method: str
    family_size: int
    alpha: float
    labels: tuple[str, ...] | None
    backend_package: str = "numpy"
    backend_version: str = np.__version__
    method_version: str = "1.0.0"


def adjust_p_values(
    p_values: Iterable[float],
    *,
    method: str,
    alpha: float = 0.05,
    labels: Iterable[str] | None = None,
) -> PValueAdjustmentResult:
    """Adjust one bounded family of p-values without changing its input order."""

    values = finite_vector(p_values, name="p_values", minimum_size=2)
    max_items = effective_max_rows(10_000)
    if values.size > max_items:
        raise ValueError(f"p_values must contain at most {max_items} values")
    if np.any((values < 0.0) | (values > 1.0)):
        raise ValueError("p_values must be between 0 and 1 inclusive")
    if method not in {"holm", "benjamini_hochberg", "bonferroni"}:
        raise ValueError("method must be 'holm', 'benjamini_hochberg', or 'bonferroni'")
    level = significance_level(alpha)
    normalized_labels = _labels(labels, expected_size=int(values.size))

    order = np.argsort(values, kind="stable")
    ordered = values[order]
    family_size = int(values.size)
    if method == "holm":
        scaled = ordered * np.arange(family_size, 0, -1, dtype=float)
        adjusted_ordered = np.maximum.accumulate(scaled)
    elif method == "bonferroni":
        adjusted_ordered = ordered * float(family_size)
    else:
        scaled = ordered * family_size / np.arange(1, family_size + 1, dtype=float)
        adjusted_ordered = np.minimum.accumulate(scaled[::-1])[::-1]
    adjusted_ordered = np.clip(adjusted_ordered, 0.0, 1.0)
    adjusted = np.empty_like(adjusted_ordered)
    adjusted[order] = adjusted_ordered

    return PValueAdjustmentResult(
        original_p_values=tuple(float(value) for value in values),
        adjusted_p_values=tuple(float(value) for value in adjusted),
        reject=tuple(bool(value <= level) for value in adjusted),
        method=method,
        family_size=family_size,
        alpha=level,
        labels=normalized_labels,
    )


def _labels(
    labels: Iterable[str] | None, *, expected_size: int
) -> tuple[str, ...] | None:
    if labels is None:
        return None
    normalized = tuple(labels)
    if len(normalized) != expected_size:
        raise ValueError("labels and p_values must have equal length")
    if any(not isinstance(label, str) for label in normalized):
        raise ValueError("labels must contain only strings")
    return normalized


__all__ = ["PValueAdjustmentResult", "adjust_p_values"]
