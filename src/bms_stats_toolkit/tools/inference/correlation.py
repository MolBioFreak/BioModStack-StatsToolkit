"""Batch correlation matrix with pairwise p-values, CIs, and FDR adjustment."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import math
from typing import Any

import numpy as np
import scipy
from scipy import stats

from bms_stats_toolkit.tools._validation import (
    effective_max_rows,
    finite_vector,
    significance_level,
)
from bms_stats_toolkit.tools.inference.multiplicity import adjust_p_values


@dataclass(frozen=True, slots=True)
class CorrelationMatrixResult:
    keys: tuple[str, ...]
    method: str
    p_adjust_method: str
    n: int
    alpha: float
    correlation_matrix: list[list[float | None]]
    p_value_matrix: list[list[float | None]]
    adjusted_p_value_matrix: list[list[float | None]]
    pairs: list[dict[str, Any]]
    backend_package: str = "scipy"
    backend_version: str = scipy.__version__
    method_version: str = "1.0.0"


def correlation_matrix(
    columns: Mapping[str, Iterable[float]],
    *,
    method: str = "pearson",
    p_adjust_method: str = "benjamini_hochberg",
    alpha: float = 0.05,
) -> CorrelationMatrixResult:
    if not isinstance(columns, Mapping) or len(columns) < 2:
        raise ValueError("columns must contain at least 2 named numeric vectors")
    if len(columns) > 50:
        raise ValueError("columns must contain at most 50 variables")
    if method not in {"pearson", "spearman", "kendall"}:
        raise ValueError("method must be 'pearson', 'spearman', or 'kendall'")
    if p_adjust_method not in {"none", "holm", "benjamini_hochberg", "bonferroni"}:
        raise ValueError(
            "p_adjust_method must be 'none', 'holm', 'benjamini_hochberg', or 'bonferroni'"
        )
    level = significance_level(alpha)

    keys = tuple(str(k) for k in columns.keys())
    arrays: list[np.ndarray] = []
    expected_len: int | None = None
    for key in keys:
        vec = finite_vector(columns[key], name=f"columns.{key}", minimum_size=3)
        max_rows = effective_max_rows(10_000)
        if vec.size > max_rows:
            raise ValueError(f"columns.{key} must contain at most {max_rows} values")
        if expected_len is None:
            expected_len = int(vec.size)
        elif int(vec.size) != expected_len:
            raise ValueError("all columns must have equal length")
        arrays.append(vec)
    assert expected_len is not None
    n = expected_len
    m = len(keys)

    corr_mat: list[list[float | None]] = [
        [1.0 if i == j else None for j in range(m)] for i in range(m)
    ]
    pval_mat: list[list[float | None]] = [
        [0.0 if i == j else None for j in range(m)] for i in range(m)
    ]
    adj_mat: list[list[float | None]] = [
        [0.0 if i == j else None for j in range(m)] for i in range(m)
    ]

    pair_records: list[dict[str, Any]] = []
    valid_pair_indices: list[int] = []
    valid_pvals: list[float] = []
    z_crit = float(stats.norm.ppf(1.0 - level / 2.0))

    for i in range(m):
        for j in range(i + 1, m):
            x, y = arrays[i], arrays[j]
            if float(np.ptp(x)) == 0.0 or float(np.ptp(y)) == 0.0:
                stat_val: float | None = None
                p_val: float | None = None
                ci_low: float | None = None
                ci_high: float | None = None
            else:
                if method == "pearson":
                    res = stats.pearsonr(x, y)
                    r_raw, p_raw = float(res.statistic), float(res.pvalue)
                elif method == "spearman":
                    res = stats.spearmanr(x, y)
                    r_raw, p_raw = float(res.statistic), float(res.pvalue)
                else:
                    res = stats.kendalltau(x, y)
                    r_raw, p_raw = float(res.statistic), float(res.pvalue)

                if math.isfinite(r_raw) and math.isfinite(p_raw):
                    stat_val = max(-1.0, min(1.0, r_raw))
                    p_val = max(0.0, min(1.0, p_raw))
                    if (
                        method in {"pearson", "spearman"}
                        and n > 3
                        and abs(stat_val) < 1.0 - 1e-12
                    ):
                        z = math.atanh(stat_val)
                        se = 1.0 / math.sqrt(n - 3)
                        ci_low = float(math.tanh(z - z_crit * se))
                        ci_high = float(math.tanh(z + z_crit * se))
                    else:
                        ci_low = None
                        ci_high = None
                else:
                    stat_val, p_val, ci_low, ci_high = None, None, None, None

            corr_mat[i][j] = corr_mat[j][i] = stat_val
            pval_mat[i][j] = pval_mat[j][i] = p_val
            idx = len(pair_records)
            pair_records.append(
                {
                    "var_a": keys[i],
                    "var_b": keys[j],
                    "statistic": stat_val,
                    "p_value": p_val,
                    "adjusted_p_value": p_val,
                    "ci_low": ci_low,
                    "ci_high": ci_high,
                    "significant": False,
                    "_i": i,
                    "_j": j,
                }
            )
            if p_val is not None:
                valid_pair_indices.append(idx)
                valid_pvals.append(p_val)

    if valid_pvals:
        if p_adjust_method == "none" or len(valid_pvals) == 1:
            adj_vals = valid_pvals
        else:
            adj_res = adjust_p_values(valid_pvals, method=p_adjust_method, alpha=level)
            adj_vals = list(adj_res.adjusted_p_values)
        for idx, adj_p in zip(valid_pair_indices, adj_vals, strict=True):
            rec = pair_records[idx]
            rec["adjusted_p_value"] = float(adj_p)
            rec["significant"] = bool(adj_p < level)
            i, j = rec["_i"], rec["_j"]
            adj_mat[i][j] = adj_mat[j][i] = float(adj_p)

    for rec in pair_records:
        rec.pop("_i", None)
        rec.pop("_j", None)

    return CorrelationMatrixResult(
        keys=keys,
        method=method,
        p_adjust_method=p_adjust_method,
        n=n,
        alpha=level,
        correlation_matrix=corr_mat,
        p_value_matrix=pval_mat,
        adjusted_p_value_matrix=adj_mat,
        pairs=pair_records,
    )


__all__ = ["CorrelationMatrixResult", "correlation_matrix"]
