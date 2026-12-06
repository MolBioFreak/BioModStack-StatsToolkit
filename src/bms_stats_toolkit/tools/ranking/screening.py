"""Classification screening metrics (ROC/DeLong, PR-AUC, EF) and Pareto front ranking."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import math
from typing import Any

import numpy as np
from scipy import stats

from bms_stats_toolkit.tools._validation import (
    effective_max_rows,
    finite_vector,
    significance_level,
)

_MAX_PARETO_HIGHDIM_ROWS = 10_000
_MAX_FULL_PARETO_OUTPUT_ROWS = 5_000
_MAX_CURVE_POINTS = 200
_MAX_PARETO_PLOT_POINTS = 500
_MAX_COMPARISON_SERIES = 12


@dataclass(frozen=True, slots=True)
class ClassificationMetricsResult:
    n: int
    n_positive: int
    n_negative: int
    base_rate: float
    roc_auc: float
    roc_auc_se: float
    roc_auc_ci_low: float
    roc_auc_ci_high: float
    pr_auc: float
    youden_threshold: float
    youden_j: float
    enrichment_factors: list[dict[str, Any]]
    top_k_metrics: list[dict[str, Any]]
    alpha: float
    roc_curve: list[dict[str, float]] = field(default_factory=list)
    pr_curve: list[dict[str, float]] = field(default_factory=list)
    score_label: str | None = None
    comparison_results: list[dict[str, Any]] | None = None
    method_version: str = "1.0.0"


@dataclass(frozen=True, slots=True)
class ParetoFrontResult:
    n_rows: int
    pareto_count: int
    is_pareto_front: list[bool]
    front_ranks: list[int]
    crowding_distances: list[float | None]
    desirability_scores: list[float]
    pareto_indices: list[int]
    plot_points: list[dict[str, Any]] | None = None
    method_version: str = "1.0.0"


def _delong_auc_and_se(
    pos_scores: np.ndarray, neg_scores: np.ndarray
) -> tuple[float, float]:
    """Exact placement-value DeLong ROC-AUC and standard error (handles ties)."""
    m = pos_scores.size
    n = neg_scores.size
    all_scores = np.concatenate([pos_scores, neg_scores])
    r_all = stats.rankdata(all_scores, method="average")
    r_pos = stats.rankdata(pos_scores, method="average")
    r_neg = stats.rankdata(neg_scores, method="average")
    v10 = (r_all[:m] - r_pos) / float(n)
    v01 = 1.0 - (r_all[m:] - r_neg) / float(m)
    auc = float(np.mean(v10))
    s10 = float(np.var(v10, ddof=1)) if m > 1 else 0.0
    s01 = float(np.var(v01, ddof=1)) if n > 1 else 0.0
    var = s10 / float(m) + s01 / float(n)
    se = math.sqrt(max(0.0, var))
    return auc, se


def _parse_binary_labels(
    labels: Sequence[int] | np.ndarray, *, max_rows: int
) -> np.ndarray:
    if isinstance(labels, np.ndarray):
        if labels.ndim != 1 or labels.size < 4:
            raise ValueError("labels must contain at least 4 binary items")
        if labels.size > max_rows:
            raise ValueError(f"labels must contain at most {max_rows} items")
        if labels.dtype == np.bool_ or not np.issubdtype(labels.dtype, np.integer):
            raise ValueError("labels must contain only integer 0 or 1 values")
        if not bool(np.all((labels == 0) | (labels == 1))):
            raise ValueError("labels must contain only integer 0 or 1 values")
        return np.asarray(labels, dtype=np.int64)
    if (
        not isinstance(labels, Sequence)
        or isinstance(labels, (str, bytes))
        or len(labels) < 4
    ):
        raise ValueError("labels must contain at least 4 binary items")
    if len(labels) > max_rows:
        raise ValueError(f"labels must contain at most {max_rows} items")
    y_list: list[int] = []
    for v in labels:
        if (
            isinstance(v, (bool, np.bool_))
            or not isinstance(v, (int, np.integer))
            or int(v) not in (0, 1)
        ):
            raise ValueError("labels must contain only integer 0 or 1 values")
        y_list.append(int(v))
    return np.asarray(y_list, dtype=np.int64)


def _evaluate_score_series(
    y: np.ndarray,
    s: np.ndarray,
    *,
    n_pos: int,
    n_neg: int,
    z_crit: float,
) -> tuple[
    float,
    float,
    float,
    float,
    float,
    float,
    float,
    list[dict[str, float]],
    list[dict[str, float]],
    np.ndarray,
]:
    n = int(y.size)
    pos_scores = s[y == 1]
    neg_scores = s[y == 0]
    auc, se = _delong_auc_and_se(pos_scores, neg_scores)
    ci_low = float(max(0.0, auc - z_crit * se))
    ci_high = float(min(1.0, auc + z_crit * se))

    order = np.argsort(-s, kind="mergesort")
    s_sorted = s[order]
    y_sorted = y[order]
    distinct_idx = np.where(np.diff(s_sorted) != 0)[0]
    threshold_idxs = np.r_[distinct_idx, n - 1]
    thresholds = s_sorted[threshold_idxs]
    tps = np.cumsum(y_sorted)[threshold_idxs].astype(float)
    fps = (1 + threshold_idxs).astype(float) - tps
    tprs = tps / float(n_pos)
    fprs = fps / float(n_neg)
    precisions = tps / (tps + fps)
    recalls = tprs

    prev_recalls = np.r_[0.0, recalls[:-1]]
    pr_auc = float(np.sum((recalls - prev_recalls) * precisions))

    j_vals = tprs - fprs
    best_j_idx = int(np.argmax(j_vals))
    youden_j = float(j_vals[best_j_idx])
    youden_threshold = float(thresholds[best_j_idx])

    n_pts = int(threshold_idxs.size)
    prepend_roc = not (float(fprs[0]) == 0.0 and float(tprs[0]) == 0.0)
    roc_cap = _MAX_CURVE_POINTS - 1 if prepend_roc else _MAX_CURVE_POINTS
    roc_sel = (
        np.arange(n_pts, dtype=np.int64)
        if n_pts <= roc_cap
        else np.unique(np.linspace(0, n_pts - 1, roc_cap, dtype=np.int64))
    )
    roc_curve: list[dict[str, float]] = []
    if prepend_roc:
        roc_curve.append({"fpr": 0.0, "tpr": 0.0, "threshold": float(thresholds[0])})
    for pos in roc_sel:
        idx_pos = int(pos)
        roc_curve.append(
            {
                "fpr": float(fprs[idx_pos]),
                "tpr": float(tprs[idx_pos]),
                "threshold": float(thresholds[idx_pos]),
            }
        )

    prepend_pr = float(recalls[0]) > 0.0
    pr_cap = _MAX_CURVE_POINTS - 1 if prepend_pr else _MAX_CURVE_POINTS
    pr_sel = (
        np.arange(n_pts, dtype=np.int64)
        if n_pts <= pr_cap
        else np.unique(np.linspace(0, n_pts - 1, pr_cap, dtype=np.int64))
    )
    pr_curve: list[dict[str, float]] = []
    if prepend_pr:
        pr_curve.append(
            {
                "recall": 0.0,
                "precision": float(precisions[0]),
                "threshold": float(thresholds[0]),
            }
        )
    for pos in pr_sel:
        idx_pos = int(pos)
        pr_curve.append(
            {
                "recall": float(recalls[idx_pos]),
                "precision": float(precisions[idx_pos]),
                "threshold": float(thresholds[idx_pos]),
            }
        )
    return (
        auc,
        se,
        ci_low,
        ci_high,
        pr_auc,
        youden_threshold,
        youden_j,
        roc_curve,
        pr_curve,
        y_sorted,
    )


def classification_metrics(
    labels: Sequence[int] | np.ndarray,
    scores: Sequence[float] | np.ndarray,
    *,
    enrichment_fractions: Sequence[float] | None = None,
    top_k: Sequence[int] | None = None,
    alpha: float = 0.05,
    score_label: str | None = None,
    comparison_series: Mapping[str, Sequence[float] | np.ndarray] | None = None,
) -> ClassificationMetricsResult:
    """Compute ROC-AUC with DeLong CI, step-wise PR-AUC, Youden J, enrichment factors, and top-k."""
    max_rows = effective_max_rows(50_000)
    y = _parse_binary_labels(labels, max_rows=max_rows)
    s = finite_vector(scores, name="scores", minimum_size=int(y.size))
    if s.size != y.size:
        raise ValueError("scores must have the same length as labels")
    level = significance_level(alpha)

    parsed_score_label: str | None = None
    if score_label is not None:
        if not isinstance(score_label, str) or not (1 <= len(score_label) <= 200):
            raise ValueError("score_label must be a nonempty string (<= 200 chars)")
        parsed_score_label = score_label

    n = int(y.size)
    n_pos = int(np.sum(y == 1))
    n_neg = n - n_pos
    if n_pos == 0 or n_neg == 0:
        raise ValueError(
            "labels must contain both positive (1) and negative (0) classes"
        )
    base_rate = float(n_pos / n)
    z_crit = float(stats.norm.ppf(1.0 - level / 2.0))

    (
        auc,
        se,
        ci_low,
        ci_high,
        pr_auc,
        youden_threshold,
        youden_j,
        roc_curve,
        pr_curve,
        y_sorted,
    ) = _evaluate_score_series(y, s, n_pos=n_pos, n_neg=n_neg, z_crit=z_crit)

    comparison_results: list[dict[str, Any]] | None = None
    if comparison_series is not None:
        if not isinstance(comparison_series, Mapping) or not (
            1 <= len(comparison_series) <= _MAX_COMPARISON_SERIES
        ):
            raise ValueError(
                f"comparison_series must map between 1 and {_MAX_COMPARISON_SERIES} named score vectors"
            )
        comparison_results = []
        for series_name, raw_series in comparison_series.items():
            if not isinstance(series_name, str) or not (1 <= len(series_name) <= 200):
                raise ValueError(
                    "comparison_series keys must be nonempty strings (<= 200 chars)"
                )
            comp_scores = finite_vector(
                raw_series,
                name=f"comparison_series.{series_name}",
                minimum_size=4,
            )
            if comp_scores.size != n:
                raise ValueError(
                    f"comparison_series[{series_name!r}] must have the same length as labels"
                )
            (
                c_auc,
                c_se,
                c_ci_low,
                c_ci_high,
                c_pr_auc,
                c_youden_threshold,
                c_youden_j,
                c_roc_curve,
                c_pr_curve,
                _,
            ) = _evaluate_score_series(
                y, comp_scores, n_pos=n_pos, n_neg=n_neg, z_crit=z_crit
            )
            comparison_results.append(
                {
                    "label": series_name,
                    "roc_auc": c_auc,
                    "roc_auc_se": c_se,
                    "roc_auc_ci_low": c_ci_low,
                    "roc_auc_ci_high": c_ci_high,
                    "pr_auc": c_pr_auc,
                    "youden_threshold": c_youden_threshold,
                    "youden_j": c_youden_j,
                    "roc_curve": c_roc_curve,
                    "pr_curve": c_pr_curve,
                }
            )

    fracs = (
        list(enrichment_fractions)
        if enrichment_fractions is not None
        else [0.01, 0.05, 0.10]
    )
    ef_rows: list[dict[str, Any]] = []
    for frac in fracs:
        if (
            isinstance(frac, (bool, np.bool_))
            or not isinstance(frac, (int, float, np.integer, np.floating))
            or not (0.0 < float(frac) <= 1.0)
        ):
            raise ValueError("enrichment_fractions entries must be in (0, 1]")
        f = float(frac)
        top_n = max(1, min(n, int(math.ceil(f * n))))
        hits = int(np.sum(y_sorted[:top_n]))
        ef = float((hits / top_n) / base_rate)
        recall = float(hits / n_pos)
        ef_rows.append(
            {
                "fraction": f,
                "top_n": top_n,
                "hits": hits,
                "ef": ef,
                "recall": recall,
            }
        )

    ks = list(top_k) if top_k is not None else [10, 50]
    topk_rows: list[dict[str, Any]] = []
    for k in ks:
        if (
            isinstance(k, (bool, np.bool_))
            or not isinstance(k, (int, np.integer))
            or int(k) < 1
        ):
            raise ValueError("top_k entries must be integers >= 1")
        k_int = int(k)
        k_eff = min(k_int, n)
        hits = int(np.sum(y_sorted[:k_eff]))
        topk_rows.append(
            {
                "k": k_int,
                "effective_k": k_eff,
                "hits": hits,
                "precision": float(hits / k_eff),
                "recall": float(hits / n_pos),
            }
        )

    return ClassificationMetricsResult(
        n=n,
        n_positive=n_pos,
        n_negative=n_neg,
        base_rate=base_rate,
        roc_auc=auc,
        roc_auc_se=se,
        roc_auc_ci_low=ci_low,
        roc_auc_ci_high=ci_high,
        pr_auc=pr_auc,
        youden_threshold=youden_threshold,
        youden_j=youden_j,
        enrichment_factors=ef_rows,
        top_k_metrics=topk_rows,
        alpha=level,
        roc_curve=roc_curve,
        pr_curve=pr_curve,
        score_label=parsed_score_label,
        comparison_results=comparison_results,
    )


def _pareto_ranks_1d(mat: np.ndarray) -> np.ndarray:
    _, inverse = np.unique(-mat[:, 0], return_inverse=True)
    return (inverse + 1).astype(np.int64)


def _pareto_ranks_2d(mat: np.ndarray) -> np.ndarray:
    """Exact O(N log N) 2D non-dominated sorting (handles ties and duplicates)."""
    n = int(mat.shape[0])
    order = np.lexsort((-mat[:, 1], -mat[:, 0]))
    xs = mat[order, 0].tolist()
    ys = mat[order, 1].tolist()
    order_list = order.tolist()
    ranks = [0] * n
    neg_front_max_y: list[float] = []
    prev_x: float | None = None
    prev_y: float | None = None
    prev_front = 0
    for pos in range(n):
        x_val = xs[pos]
        y_val = ys[pos]
        orig_idx = order_list[pos]
        if prev_x is not None and x_val == prev_x and y_val == prev_y:
            front = prev_front
        else:
            neg_y = -y_val
            front = bisect_right(neg_front_max_y, neg_y)
            if front == len(neg_front_max_y):
                neg_front_max_y.append(neg_y)
            else:
                neg_front_max_y[front] = neg_y
            prev_x = x_val
            prev_y = y_val
            prev_front = front
        ranks[orig_idx] = front + 1
    return np.asarray(ranks, dtype=np.int64)


def _pareto_ranks_general(mat: np.ndarray) -> np.ndarray:
    n = int(mat.shape[0])
    domination_count = [0] * n
    dominated_set: list[list[int]] = [[] for _ in range(n)]
    first_front: list[int] = []
    for p in range(n):
        diff = mat[p] - mat
        ge_all = np.all(diff >= 0.0, axis=1)
        gt_any = np.any(diff > 0.0, axis=1)
        dom_p = np.flatnonzero(ge_all & gt_any)
        dominated_set[p] = [int(q) for q in dom_p]

        le_all = np.all(diff <= 0.0, axis=1)
        lt_any = np.any(diff < 0.0, axis=1)
        dom_by = int(np.sum(le_all & lt_any))
        domination_count[p] = dom_by
        if dom_by == 0:
            first_front.append(p)

    front_ranks = [0] * n
    rank = 1
    cur_front = first_front
    while cur_front:
        next_front: list[int] = []
        for p in cur_front:
            front_ranks[p] = rank
            for q in dominated_set[p]:
                domination_count[q] -= 1
                if domination_count[q] == 0:
                    next_front.append(q)
        rank += 1
        cur_front = next_front
    return np.asarray(front_ranks, dtype=np.int64)


def pareto_front(
    rows: Sequence[Mapping[str, float]] | Mapping[str, Sequence[float] | np.ndarray],
    objectives: Sequence[Mapping[str, Any]],
) -> ParetoFrontResult:
    """Fast non-dominated sorting, rank-1 crowding distance, and weighted min-max desirability."""
    if (
        not isinstance(objectives, Sequence)
        or isinstance(objectives, (str, bytes))
        or not (1 <= len(objectives) <= 16)
    ):
        raise ValueError("objectives must contain between 1 and 16 entries")

    parsed_obj: list[tuple[str, str, float]] = []
    for obj in objectives:
        if not isinstance(obj, Mapping):
            raise ValueError("each objective must be a mapping")
        key = obj.get("key")
        direction = obj.get("direction")
        weight = obj.get("weight", 1.0)
        if not isinstance(key, str) or not key:
            raise ValueError("objective key must be a non-empty string")
        if direction not in ("min", "max"):
            raise ValueError("objective direction must be 'min' or 'max'")
        if (
            isinstance(weight, (bool, np.bool_))
            or not isinstance(weight, (int, float, np.integer, np.floating))
            or not math.isfinite(float(weight))
            or float(weight) <= 0.0
        ):
            raise ValueError("objective weight must be positive and finite")
        parsed_obj.append((key, direction, float(weight)))

    m = len(parsed_obj)
    max_rows = effective_max_rows(10_000) if m <= 2 else _MAX_PARETO_HIGHDIM_ROWS

    if isinstance(rows, Mapping):
        if not rows:
            raise ValueError("rows must contain at least 1 entry")
        cols_orig: list[np.ndarray] = []
        cols_max: list[np.ndarray] = []
        n: int | None = None
        for key, direction, _w in parsed_obj:
            if key not in rows:
                raise ValueError(f"rows is missing objective key {key!r}")
            vec = finite_vector(rows[key], name=f"rows.{key}", minimum_size=1)
            if n is None:
                n = int(vec.size)
                if n > max_rows:
                    if m > 2:
                        raise ValueError(
                            f"pareto_front with more than 2 objectives is limited to at most {_MAX_PARETO_HIGHDIM_ROWS} rows"
                        )
                    raise ValueError(f"rows must contain at most {max_rows} entries")
            elif int(vec.size) != n:
                raise ValueError("all objective columns must have equal length")
            cols_orig.append(vec)
            cols_max.append(vec if direction == "max" else -vec)
        assert n is not None
        orig_mat = np.column_stack(cols_orig)
        mat = np.column_stack(cols_max)
    else:
        if (
            not isinstance(rows, Sequence)
            or isinstance(rows, (str, bytes))
            or len(rows) < 1
        ):
            raise ValueError("rows must contain at least 1 entry")
        n = len(rows)
        if n > max_rows:
            if m > 2:
                raise ValueError(
                    f"pareto_front with more than 2 objectives is limited to at most {_MAX_PARETO_HIGHDIM_ROWS} rows"
                )
            raise ValueError(f"rows must contain at most {max_rows} entries")
        orig_mat = np.zeros((n, m), dtype=float)
        mat = np.zeros((n, m), dtype=float)
        for i, row in enumerate(rows):
            if not isinstance(row, Mapping):
                raise ValueError("each row must be a mapping")
            for j, (key, direction, _w) in enumerate(parsed_obj):
                if key not in row:
                    raise ValueError(f"row {i} is missing objective key {key!r}")
                v = row[key]
                if (
                    isinstance(v, (bool, np.bool_))
                    or not isinstance(v, (int, float, np.integer, np.floating))
                    or not math.isfinite(float(v))
                ):
                    raise ValueError(
                        f"row {i} objective {key!r} must be finite numeric"
                    )
                fv = float(v)
                orig_mat[i, j] = fv
                mat[i, j] = fv if direction == "max" else -fv

    if m == 1:
        front_ranks_arr = _pareto_ranks_1d(mat)
    elif m == 2:
        front_ranks_arr = _pareto_ranks_2d(mat)
    else:
        front_ranks_arr = _pareto_ranks_general(mat)

    rank1_arr = np.flatnonzero(front_ranks_arr == 1)
    rank1 = [int(idx) for idx in rank1_arr]

    if n <= _MAX_PARETO_PLOT_POINTS:
        plot_indices = list(range(n))
    else:
        front_cap = _MAX_PARETO_PLOT_POINTS // 2
        if len(rank1) <= front_cap:
            chosen_front = list(rank1)
        else:
            f_sel = np.unique(np.linspace(0, len(rank1) - 1, front_cap, dtype=np.int64))
            chosen_front = [rank1[int(i)] for i in f_sel]
        remaining = _MAX_PARETO_PLOT_POINTS - len(chosen_front)
        dom_indices = np.flatnonzero(front_ranks_arr > 1)
        if dom_indices.size <= remaining:
            chosen_dom = [int(idx) for idx in dom_indices]
        elif remaining > 0:
            d_sel = np.unique(
                np.linspace(0, dom_indices.size - 1, remaining, dtype=np.int64)
            )
            chosen_dom = [int(dom_indices[int(i)]) for i in d_sel]
        else:
            chosen_dom = []
        plot_indices = sorted(set(chosen_front) | set(chosen_dom))

    plot_points: list[dict[str, Any]] = []
    for idx in plot_indices:
        point: dict[str, Any] = {
            key: float(orig_mat[idx, j]) for j, (key, _d, _w) in enumerate(parsed_obj)
        }
        point["index"] = int(idx)
        point["is_pareto_front"] = bool(front_ranks_arr[idx] == 1)
        point["front_rank"] = int(front_ranks_arr[idx])
        plot_points.append(point)

    if n > _MAX_FULL_PARETO_OUTPUT_ROWS:
        return ParetoFrontResult(
            n_rows=n,
            pareto_count=len(rank1),
            is_pareto_front=[],
            front_ranks=[],
            crowding_distances=[],
            desirability_scores=[],
            pareto_indices=rank1[:_MAX_FULL_PARETO_OUTPUT_ROWS],
            plot_points=plot_points,
        )

    crowding: list[float | None] = [0.0] * n
    if len(rank1) <= 2:
        for idx in rank1:
            crowding[idx] = None
    else:
        cd = {idx: 0.0 for idx in rank1}
        is_boundary: set[int] = set()
        for j in range(m):
            ordered = sorted(rank1, key=lambda idx: mat[idx, j])
            is_boundary.add(ordered[0])
            is_boundary.add(ordered[-1])
            span = float(mat[ordered[-1], j] - mat[ordered[0], j])
            if span > 0.0:
                for pos in range(1, len(ordered) - 1):
                    cd[ordered[pos]] += (
                        float(mat[ordered[pos + 1], j] - mat[ordered[pos - 1], j])
                        / span
                    )
        for idx in rank1:
            crowding[idx] = None if idx in is_boundary else float(cd[idx])

    weights = np.asarray([w for _k, _d, w in parsed_obj], dtype=float)
    weights = weights / float(np.sum(weights))
    col_min = np.min(mat, axis=0)
    col_max = np.max(mat, axis=0)
    span = col_max - col_min
    norm = np.where(span > 0.0, (mat - col_min) / np.where(span > 0.0, span, 1.0), 1.0)
    desirability = [float(x) for x in (norm @ weights)]

    front_ranks = [int(r) for r in front_ranks_arr]
    is_front = [r == 1 for r in front_ranks]
    return ParetoFrontResult(
        n_rows=n,
        pareto_count=len(rank1),
        is_pareto_front=is_front,
        front_ranks=front_ranks,
        crowding_distances=crowding,
        desirability_scores=desirability,
        pareto_indices=rank1,
        plot_points=plot_points,
    )


__all__ = [
    "ClassificationMetricsResult",
    "ParetoFrontResult",
    "classification_metrics",
    "pareto_front",
]
