"""MD time-series convergence, autocorrelation, block averaging, and equilibration diagnostics."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from typing import Any

import numpy as np
from scipy import stats

from bms_stats_toolkit.tools._validation import (
    effective_max_rows,
    finite_vector,
    significance_level,
)


@dataclass(frozen=True, slots=True)
class ConvergenceDiagnosticsResult:
    n: int
    mean: float
    std: float
    naive_sem: float
    block_sem: float
    tau_int: float
    statistical_inefficiency: float
    effective_sample_size: float
    acf_lags: list[float]
    block_curve: list[dict[str, Any]]
    geweke_z: float
    geweke_p_value: float
    changepoint_index: int
    changepoint_time: float
    pre_mean: float
    post_mean: float
    equilibrated_after_index: int
    drift_slope: float
    drift_intercept: float
    drift_r_squared: float
    drift_p_value: float
    converged: bool
    alpha: float
    method_version: str = "1.0.0"


def _fft_acf(centered: np.ndarray, max_lag: int) -> np.ndarray:
    n = centered.size
    var = float(np.dot(centered, centered)) / n
    if var <= 0.0:
        out = np.zeros(max_lag + 1, dtype=float)
        out[0] = 1.0
        return out
    n_fft = 1 << (2 * n - 1).bit_length()
    spec = np.fft.rfft(centered, n=n_fft)
    acov = np.fft.irfft(spec * np.conjugate(spec), n=n_fft)[: max_lag + 1]
    denom = np.arange(n, n - max_lag - 1, -1, dtype=float)
    acf = (acov / denom) / var
    acf[0] = 1.0
    return np.clip(acf, -1.0, 1.0)


def _spectral_variance_of_mean(segment: np.ndarray) -> float:
    m = segment.size
    if m < 2:
        return 0.0
    centered = segment - float(np.mean(segment))
    s2 = float(np.var(centered, ddof=1))
    if s2 <= 0.0:
        return 0.0
    max_lag = min(m // 4, 200)
    if max_lag < 1:
        return s2 / m
    acf = _fft_acf(centered, max_lag)
    tau = 0.0
    for k in range(1, max_lag + 1):
        if acf[k] <= 0.0:
            break
        tau += float(acf[k]) * (1.0 - k / m)
    g = max(1.0, 1.0 + 2.0 * tau)
    return (s2 / m) * g


def convergence_diagnostics(
    values: Sequence[float],
    *,
    times: Sequence[float] | None = None,
    max_lag: int | None = None,
    geweke_first_frac: float = 0.1,
    geweke_last_frac: float = 0.5,
    alpha: float = 0.05,
) -> ConvergenceDiagnosticsResult:
    """Compute autocorrelation time, Flyvbjerg-Petersen block SEM, Geweke z, changepoint, and drift."""
    arr = finite_vector(values, name="values", minimum_size=12)
    n = int(arr.size)
    max_rows = effective_max_rows(50_000)
    if n > max_rows:
        raise ValueError(f"values must contain at most {max_rows} items")
    level = significance_level(alpha)

    if not (0.0 < geweke_first_frac < 0.5) or not (0.0 < geweke_last_frac < 0.8):
        raise ValueError(
            "geweke_first_frac and geweke_last_frac must be valid fractions"
        )
    if geweke_first_frac + geweke_last_frac >= 1.0:
        raise ValueError("geweke_first_frac + geweke_last_frac must be less than 1.0")

    if times is not None:
        t_arr = finite_vector(times, name="times", minimum_size=n)
        if t_arr.size != n:
            raise ValueError("times must have the same length as values")
        if np.any(np.diff(t_arr) < 0.0):
            raise ValueError("times must be non-decreasing")
    else:
        t_arr = np.arange(n, dtype=float)

    if max_lag is None:
        lag_cap = min(n // 4, 500)
    else:
        if (
            isinstance(max_lag, bool)
            or not isinstance(max_lag, int)
            or max_lag < 1
            or max_lag >= n
        ):
            raise ValueError("max_lag must be an integer between 1 and len(values) - 1")
        lag_cap = max_lag

    mean = float(np.mean(arr))
    std = float(np.std(arr, ddof=1))
    naive_sem = float(std / math.sqrt(n))

    centered = arr - mean
    acf = _fft_acf(centered, lag_cap)
    tau_int = 0.0
    for k in range(1, lag_cap + 1):
        if acf[k] <= 0.0:
            break
        tau_int += float(acf[k]) * (1.0 - k / n)
    g = max(1.0, 1.0 + 2.0 * tau_int)
    n_eff = float(n / g)
    acf_lags = [float(x) for x in acf[: min(21, acf.size)]]

    block_curve: list[dict[str, Any]] = []
    block_size = 1
    cur = arr.copy()
    while cur.size >= 4:
        n_blocks = int(cur.size)
        b_var = float(np.var(cur, ddof=1))
        b_sem = math.sqrt(b_var / n_blocks) if b_var > 0.0 else 0.0
        sem_err = b_sem / math.sqrt(2.0 * (n_blocks - 1)) if n_blocks > 1 else 0.0
        block_curve.append(
            {
                "block_size": block_size,
                "n_blocks": n_blocks,
                "block_sem": float(b_sem),
                "sem_error": float(sem_err),
            }
        )
        half = (n_blocks // 2) * 2
        if half < 8:
            break
        cur = 0.5 * (cur[:half:2] + cur[1:half:2])
        block_size *= 2

    if block_curve:
        tail = [
            entry["block_sem"] for entry in block_curve[-min(3, len(block_curve)) :]
        ]
        block_sem = float(max(tail))
    else:
        block_sem = naive_sem

    n_first = max(2, int(round(n * geweke_first_frac)))
    n_last = max(2, int(round(n * geweke_last_frac)))
    first_seg = arr[:n_first]
    last_seg = arr[n - n_last :]
    denom_var = _spectral_variance_of_mean(first_seg) + _spectral_variance_of_mean(
        last_seg
    )
    if denom_var <= 0.0:
        diff = float(np.mean(first_seg) - np.mean(last_seg))
        geweke_z = 0.0 if diff == 0.0 else math.copysign(1e6, diff)
        geweke_p = 1.0 if diff == 0.0 else 0.0
    else:
        geweke_z = float(
            (np.mean(first_seg) - np.mean(last_seg)) / math.sqrt(denom_var)
        )
        geweke_p = float(2.0 * stats.norm.sf(abs(geweke_z)))

    lo = max(2, int(math.floor(0.1 * n)))
    hi = min(n - 2, int(math.ceil(0.8 * n)))
    if hi < lo:
        lo = max(2, n // 4)
        hi = max(lo, n - 2)
    csum = np.concatenate(([0.0], np.cumsum(arr)))
    csum2 = np.concatenate(([0.0], np.cumsum(arr * arr)))
    total_sum = float(csum[-1])
    total_sum2 = float(csum2[-1])
    idxs = np.arange(lo, hi + 1, dtype=np.int64)
    s1_vec = csum[idxs]
    s2_vec = total_sum - s1_vec
    sse_vec = (csum2[idxs] - (s1_vec * s1_vec) / idxs) + (
        (total_sum2 - csum2[idxs]) - (s2_vec * s2_vec) / (n - idxs)
    )
    best_idx = int(idxs[int(np.argmin(sse_vec))])
    pre_seg = arr[:best_idx]
    post_seg = arr[best_idx:]
    pre_mean = float(np.mean(pre_seg))
    post_mean = float(np.mean(post_seg))
    cp_time = float(t_arr[best_idx])
    cp_var = _spectral_variance_of_mean(pre_seg) + _spectral_variance_of_mean(post_seg)
    if cp_var > 0.0:
        cp_z = abs(pre_mean - post_mean) / math.sqrt(cp_var)
        cp_p = float(2.0 * stats.norm.sf(cp_z))
    else:
        cp_p = 1.0 if pre_mean == post_mean else 0.0
    equilibrated_after_index = int(best_idx) if cp_p < level else 0

    if float(np.ptp(t_arr)) <= 0.0 or std == 0.0:
        drift_slope = 0.0
        drift_intercept = mean
        drift_r2 = 0.0
        drift_p = 1.0
    else:
        lr = stats.linregress(t_arr, arr)
        drift_slope = float(lr.slope)
        drift_intercept = float(lr.intercept)
        r_val = float(lr.rvalue)
        drift_r2 = float(r_val * r_val) if math.isfinite(r_val) else 0.0
        drift_p = float(lr.pvalue) if math.isfinite(float(lr.pvalue)) else 1.0

    converged = bool(geweke_p >= level and drift_p >= level)

    return ConvergenceDiagnosticsResult(
        n=n,
        mean=mean,
        std=std,
        naive_sem=naive_sem,
        block_sem=block_sem,
        tau_int=float(tau_int),
        statistical_inefficiency=float(g),
        effective_sample_size=n_eff,
        acf_lags=acf_lags,
        block_curve=block_curve,
        geweke_z=geweke_z,
        geweke_p_value=geweke_p,
        changepoint_index=int(best_idx),
        changepoint_time=cp_time,
        pre_mean=pre_mean,
        post_mean=post_mean,
        equilibrated_after_index=equilibrated_after_index,
        drift_slope=drift_slope,
        drift_intercept=drift_intercept,
        drift_r_squared=drift_r2,
        drift_p_value=drift_p,
        converged=converged,
        alpha=level,
    )


__all__ = ["ConvergenceDiagnosticsResult", "convergence_diagnostics"]
