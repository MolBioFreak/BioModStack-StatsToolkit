from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np

from bms_stats_toolkit.tools._validation import finite_vector


@dataclass(frozen=True, slots=True)
class IndividualsLimitsResult:
    center_line: float
    sample_sigma: float
    upper_limit: float
    lower_limit: float
    violations: tuple[int, ...]
    n: int
    warnings: tuple[str, ...]
    method: str = field(
        default="individuals_limits_with_sample_standard_deviation",
        init=False,
    )
    method_version: str = field(default="1.0.0", init=False)


def individuals_limits(values: Iterable[float]) -> IndividualsLimitsResult:
    """Reproduce the retained legacy individuals limits formula.

    The formula uses the overall sample standard deviation rather than a moving-range
    estimate. The warning makes that choice explicit; no subgroup argument is accepted.
    """

    vector = finite_vector(values, name="values", minimum_size=2)
    center = float(np.mean(vector))
    sigma = float(np.std(vector, ddof=1))
    upper = center + 3.0 * sigma
    lower = center - 3.0 * sigma
    violations = tuple(
        int(index)
        for index in np.flatnonzero((vector > upper) | (vector < lower)).tolist()
    )
    return IndividualsLimitsResult(
        center_line=center,
        sample_sigma=sigma,
        upper_limit=upper,
        lower_limit=lower,
        violations=violations,
        n=int(vector.size),
        warnings=("overall_sample_standard_deviation",),
    )
