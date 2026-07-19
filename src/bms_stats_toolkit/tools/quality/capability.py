from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from bms_stats_toolkit.tools._validation import finite_scalar, finite_vector


@dataclass(frozen=True, slots=True)
class CapabilityResult:
    method: str
    mean: float
    within_sigma: float
    overall_sigma: float
    cp: float | None
    cpu: float | None
    cpl: float | None
    cpk: float | None
    pp: float | None
    ppu: float | None
    ppl: float | None
    ppk: float | None
    target: float
    nonconforming_count: int
    ppm_total: float
    is_capable: bool
    is_centered: bool
    n: int
    warnings: tuple[str, ...]
    method_version: str = "1.0.0"


def _indices(
    mean: float, sigma: float, lower: float, upper: float
) -> tuple[float | None, float | None, float | None, float | None]:
    if sigma <= 0.0:
        return None, None, None, None
    overall = (upper - lower) / (6.0 * sigma)
    upper_index = (upper - mean) / (3.0 * sigma)
    lower_index = (mean - lower) / (3.0 * sigma)
    return overall, upper_index, lower_index, min(upper_index, lower_index)


def process_capability(
    values: Iterable[float],
    lower_specification: float,
    upper_specification: float,
    *,
    target: float | None = None,
    subgroup_size: int = 1,
) -> CapabilityResult:
    vector = finite_vector(values, name="values", minimum_size=2)
    lower = finite_scalar(lower_specification, name="lower_specification")
    upper = finite_scalar(upper_specification, name="upper_specification")
    if upper <= lower:
        raise ValueError("upper_specification must be greater than lower_specification")
    target_value = (
        (lower + upper) / 2.0
        if target is None
        else finite_scalar(target, name="target")
    )
    if (
        isinstance(subgroup_size, bool)
        or not isinstance(subgroup_size, int)
        or subgroup_size < 1
    ):
        raise ValueError("subgroup_size must be a positive integer")

    mean = float(np.mean(vector))
    overall_sigma = float(np.std(vector, ddof=1))
    if subgroup_size == 1:
        moving_ranges = np.abs(np.diff(vector))
        within_sigma = float(np.mean(moving_ranges) / 1.128)
        method = "individuals_capability_with_moving_range_within_sigma"
        warnings = ("moving_range_d2_1_128",)
    else:
        subgroup_sigmas = [
            float(np.std(vector[start : start + subgroup_size], ddof=1))
            for start in range(0, vector.size, subgroup_size)
            if vector[start : start + subgroup_size].size > 1
        ]
        within_sigma = (
            float(np.mean(subgroup_sigmas)) if subgroup_sigmas else overall_sigma
        )
        method = "subgroup_capability_with_unweighted_subgroup_sample_sigma"
        warnings = ("unweighted_subgroup_sample_standard_deviations",)

    cp, cpu, cpl, cpk = _indices(mean, within_sigma, lower, upper)
    pp, ppu, ppl, ppk = _indices(mean, overall_sigma, lower, upper)
    nonconforming = int(np.count_nonzero((vector < lower) | (vector > upper)))
    centered_tolerance = max(within_sigma, (upper - lower) * 0.05)
    extra_warnings: tuple[str, ...] = ()
    if within_sigma <= 0.0 or overall_sigma <= 0.0:
        extra_warnings = ("zero_variation_indices_undefined",)

    return CapabilityResult(
        method=method,
        mean=mean,
        within_sigma=within_sigma,
        overall_sigma=overall_sigma,
        cp=cp,
        cpu=cpu,
        cpl=cpl,
        cpk=cpk,
        pp=pp,
        ppu=ppu,
        ppl=ppl,
        ppk=ppk,
        target=target_value,
        nonconforming_count=nonconforming,
        ppm_total=nonconforming / int(vector.size) * 1_000_000.0,
        is_capable=bool(cpk is not None and cpk >= 1.33),
        is_centered=bool(abs(mean - target_value) <= centered_tolerance),
        n=int(vector.size),
        warnings=warnings + extra_warnings,
    )


def individuals_capability(
    values: Iterable[float],
    lower_specification: float,
    upper_specification: float,
    *,
    target: float | None = None,
) -> CapabilityResult:
    return process_capability(
        values,
        lower_specification,
        upper_specification,
        target=target,
        subgroup_size=1,
    )
