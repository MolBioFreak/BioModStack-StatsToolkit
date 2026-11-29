"""Continuous and discrete distribution comparison and divergence metrics."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import math

import numpy as np
import scipy
from scipy import stats
from scipy.spatial.distance import jensenshannon

from bms_stats_toolkit.tools._validation import (
    effective_max_rows,
    finite_vector,
    significance_level,
)


@dataclass(frozen=True, slots=True)
class DistributionComparisonResult:
    mode: str
    ks_statistic: float | None
    ks_p_value: float | None
    wasserstein_distance: float | None
    energy_distance: float | None
    js_divergence: float
    js_distance: float
    kl_a_to_b: float | None
    total_variation_distance: float
    log_base: str
    alpha: float
    histogram_edges: list[float] | None = None
    histogram_a: list[int] | None = None
    histogram_b: list[int] | None = None
    backend_package: str = "scipy"
    backend_version: str = scipy.__version__
    method_version: str = "1.0.0"


def distribution_comparison(
    *,
    mode: str = "continuous",
    sample_a: Iterable[float] | None = None,
    sample_b: Iterable[float] | None = None,
    counts_a: Iterable[float] | None = None,
    counts_b: Iterable[float] | None = None,
    histogram_bins: int = 20,
    log_base: str = "bits",
    alpha: float = 0.05,
) -> DistributionComparisonResult:
    if mode not in {"continuous", "discrete"}:
        raise ValueError("mode must be 'continuous' or 'discrete'")
    if log_base not in {"bits", "nats"}:
        raise ValueError("log_base must be 'bits' or 'nats'")
    level = significance_level(alpha)
    base = 2.0 if log_base == "bits" else math.e

    if mode == "continuous":
        if sample_a is None or sample_b is None:
            raise ValueError("continuous mode requires sample_a and sample_b")
        if (
            isinstance(histogram_bins, bool)
            or not isinstance(histogram_bins, int)
            or not (2 <= histogram_bins <= 200)
        ):
            raise ValueError("histogram_bins must be an integer between 2 and 200")
        a = finite_vector(sample_a, name="sample_a", minimum_size=2)
        b = finite_vector(sample_b, name="sample_b", minimum_size=2)
        max_rows = effective_max_rows(10_000)
        if a.size > max_rows or b.size > max_rows:
            raise ValueError(f"samples must contain at most {max_rows} values")
        ks = stats.ks_2samp(a, b)
        wasserstein = float(stats.wasserstein_distance(a, b))
        energy = float(stats.energy_distance(a, b))
        lo = float(min(np.min(a), np.min(b)))
        hi = float(max(np.max(a), np.max(b)))
        if hi == lo:
            edges = np.linspace(lo - 0.5, hi + 0.5, histogram_bins + 1)
            ha, _ = np.histogram(a, bins=edges)
            hb, _ = np.histogram(b, bins=edges)
            js_dist = 0.0
            js_div = 0.0
            kl_ab: float | None = 0.0
            tvd = 0.0
        else:
            edges = np.linspace(lo, hi, histogram_bins + 1)
            ha, _ = np.histogram(a, bins=edges)
            hb, _ = np.histogram(b, bins=edges)
            pa = ha.astype(np.float64) + 1e-12
            pb = hb.astype(np.float64) + 1e-12
            pa /= pa.sum()
            pb /= pb.sum()
            js_dist = float(jensenshannon(pa, pb, base=base))
            if not math.isfinite(js_dist):
                js_dist = 0.0
            js_div = float(js_dist * js_dist)
            kl_ab = float(stats.entropy(pa, pb, base=base))
            tvd = float(0.5 * np.sum(np.abs(pa - pb)))
        return DistributionComparisonResult(
            mode=mode,
            ks_statistic=float(ks.statistic),
            ks_p_value=float(ks.pvalue),
            wasserstein_distance=wasserstein,
            energy_distance=energy,
            js_divergence=js_div,
            js_distance=js_dist,
            kl_a_to_b=kl_ab,
            total_variation_distance=tvd,
            log_base=log_base,
            alpha=level,
            histogram_edges=[float(x) for x in edges],
            histogram_a=[int(x) for x in ha],
            histogram_b=[int(x) for x in hb],
        )

    if counts_a is None or counts_b is None:
        raise ValueError("discrete mode requires counts_a and counts_b")
    ca = finite_vector(counts_a, name="counts_a", minimum_size=2)
    cb = finite_vector(counts_b, name="counts_b", minimum_size=2)
    if ca.size != cb.size:
        raise ValueError("counts_a and counts_b must have equal length")
    if np.any(ca < 0.0) or np.any(cb < 0.0):
        raise ValueError("counts_a and counts_b must be non-negative")
    sum_a, sum_b = float(ca.sum()), float(cb.sum())
    if sum_a <= 0.0 or sum_b <= 0.0:
        raise ValueError("counts_a and counts_b must have positive sum")
    pa = ca / sum_a
    pb = cb / sum_b
    js_dist = float(jensenshannon(pa, pb, base=base))
    if not math.isfinite(js_dist):
        js_dist = 0.0
    js_div = float(js_dist * js_dist)
    tvd = float(0.5 * np.sum(np.abs(pa - pb)))
    if np.all((pa == 0.0) | (pb > 0.0)):
        kl_val = float(stats.entropy(pa, pb, base=base))
        kl_ab = kl_val if math.isfinite(kl_val) else None
    else:
        kl_ab = None
    return DistributionComparisonResult(
        mode=mode,
        ks_statistic=None,
        ks_p_value=None,
        wasserstein_distance=None,
        energy_distance=None,
        js_divergence=js_div,
        js_distance=js_dist,
        kl_a_to_b=kl_ab,
        total_variation_distance=tvd,
        log_base=log_base,
        alpha=level,
    )


__all__ = ["DistributionComparisonResult", "distribution_comparison"]
