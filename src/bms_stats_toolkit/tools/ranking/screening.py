"""Classification screening metrics (ROC/DeLong, PR-AUC, EF) and Pareto front ranking."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from typing import Any

import numpy as np
from scipy import stats

from bms_stats_toolkit.tools._validation import finite_vector, significance_level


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
    method_version: str = "1.0.0"


def _delong_auc_and_se(pos_scores: np.ndarray, neg_scores: np.ndarray) -> tuple[float, float]:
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


def classification_metrics(
    labels: Sequence[int],
    scores: Sequence[float],
    *,
    enrichment_fractions: Sequence[float] | None = None,
    top_k: Sequence[int] | None = None,
    alpha: float = 0.05,
) -> ClassificationMetricsResult:
    """Compute ROC-AUC with DeLong CI, step-wise PR-AUC, Youden J, enrichment factors, and top-k."""
    if not isinstance(labels, Sequence) or len(labels) < 4:
        raise ValueError("labels must contain at least 4 binary items")
    if len(labels) > 50_000:
        raise ValueError("labels must contain at most 50000 items")
    y_list: list[int] = []
    for v in labels:
        if isinstance(v, bool) or not isinstance(v, int) or v not in (0, 1):
            raise ValueError("labels must contain only integer 0 or 1 values")
        y_list.append(v)
    y = np.asarray(y_list, dtype=int)
    s = finite_vector(scores, name="scores", minimum_size=y.size)
    if s.size != y.size:
        raise ValueError("scores must have the same length as labels")
    level = significance_level(alpha)

    n = int(y.size)
    n_pos = int(np.sum(y == 1))
    n_neg = n - n_pos
    if n_pos == 0 or n_neg == 0:
        raise ValueError("labels must contain both positive (1) and negative (0) classes")
    base_rate = float(n_pos / n)

    pos_scores = s[y == 1]
    neg_scores = s[y == 0]
    auc, se = _delong_auc_and_se(pos_scores, neg_scores)
    z_crit = float(stats.norm.ppf(1.0 - level / 2.0))
    ci_low = float(max(0.0, auc - z_crit * se))
    ci_high = float(min(1.0, auc + z_crit * se))

    order = np.argsort(-s, kind="mergesort")
    s_sorted = s[order]
    y_sorted = y[order]
    distinct_idx = np.where(np.diff(s_sorted) != 0)[0]
    threshold_idxs = np.r_[distinct_idx, n - 1]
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
    youden_threshold = float(s_sorted[threshold_idxs[best_j_idx]])

    fracs = list(enrichment_fractions) if enrichment_fractions is not None else [0.01, 0.05, 0.10]
    ef_rows: list[dict[str, Any]] = []
    for frac in fracs:
        if isinstance(frac, bool) or not isinstance(frac, (int, float)) or not (0.0 < float(frac) <= 1.0):
            raise ValueError("enrichment_fractions entries must be in (0, 1]")
        f = float(frac)
        top_n = max(1, min(n, int(math.ceil(f * n))))
        hits = int(np.sum(y_sorted[:top_n]))
        ef = float((hits / top_n) / base_rate)
        recall = float(hits / n_pos)
        ef_rows.append({
            "fraction": f,
            "top_n": top_n,
            "hits": hits,
            "ef": ef,
            "recall": recall,
        })

    ks = list(top_k) if top_k is not None else [10, 50]
    topk_rows: list[dict[str, Any]] = []
    for k in ks:
        if isinstance(k, bool) or not isinstance(k, int) or k < 1:
            raise ValueError("top_k entries must be integers >= 1")
        k_eff = min(k, n)
        hits = int(np.sum(y_sorted[:k_eff]))
        topk_rows.append({
            "k": k,
            "effective_k": k_eff,
            "hits": hits,
            "precision": float(hits / k_eff),
            "recall": float(hits / n_pos),
        })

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
    )


def pareto_front(
    rows: Sequence[Mapping[str, float]],
    objectives: Sequence[Mapping[str, Any]],
) -> ParetoFrontResult:
    """Fast non-dominated sorting, rank-1 crowding distance, and weighted min-max desirability."""
    if not isinstance(rows, Sequence) or len(rows) < 1:
        raise ValueError("rows must contain at least 1 entry")
    if len(rows) > 10_000:
        raise ValueError("rows must contain at most 10000 entries")
    if not isinstance(objectives, Sequence) or not (1 <= len(objectives) <= 16):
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
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(float(weight)) or float(weight) <= 0.0:
            raise ValueError("objective weight must be positive and finite")
        parsed_obj.append((key, direction, float(weight)))

    n = len(rows)
    m = len(parsed_obj)
    mat = np.zeros((n, m), dtype=float)
    for i, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError("each row must be a mapping")
        for j, (key, direction, _w) in enumerate(parsed_obj):
            if key not in row:
                raise ValueError(f"row {i} is missing objective key {key!r}")
            v = row[key]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
                raise ValueError(f"row {i} objective {key!r} must be finite numeric")
            fv = float(v)
            mat[i, j] = fv if direction == "max" else -fv

    domination_count = [0] * n
    dominated_set: list[list[int]] = [[] for _ in range(n)]
    fronts: list[list[int]] = [[]]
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
            fronts[0].append(p)

    front_ranks = [0] * n
    rank = 1
    cur_front = fronts[0]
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

    crowding: list[float | None] = [0.0] * n
    rank1 = sorted(fronts[0])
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
                    cd[ordered[pos]] += float(mat[ordered[pos + 1], j] - mat[ordered[pos - 1], j]) / span
        for idx in rank1:
            crowding[idx] = None if idx in is_boundary else float(cd[idx])

    weights = np.asarray([w for _k, _d, w in parsed_obj], dtype=float)
    weights = weights / float(np.sum(weights))
    col_min = np.min(mat, axis=0)
    col_max = np.max(mat, axis=0)
    span = col_max - col_min
    norm = np.where(span > 0.0, (mat - col_min) / np.where(span > 0.0, span, 1.0), 1.0)
    desirability = [float(x) for x in (norm @ weights)]

    is_front = [r == 1 for r in front_ranks]
    return ParetoFrontResult(
        n_rows=n,
        pareto_count=len(rank1),
        is_pareto_front=is_front,
        front_ranks=front_ranks,
        crowding_distances=crowding,
        desirability_scores=desirability,
        pareto_indices=rank1,
    )


__all__ = [
    "ClassificationMetricsResult",
    "ParetoFrontResult",
    "classification_metrics",
    "pareto_front",
]
