"""Distance-matrix clustering (hierarchical/DBSCAN), medoids, silhouette, classical MDS, and PCA."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from typing import Any

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage as scipy_linkage
from scipy.spatial.distance import squareform

from bms_stats_toolkit.tools._validation import effective_max_rows


@dataclass(frozen=True, slots=True)
class DistanceClusteringResult:
    n_items: int
    method: str
    linkage: str | None
    n_clusters: int
    noise_count: int
    labels: list[int]
    clusters: list[dict[str, Any]]
    silhouette_mean: float | None
    mds_coordinates: list[list[float]]
    mds_explained_variance_ratio: list[float]
    method_version: str = "1.0.0"


@dataclass(frozen=True, slots=True)
class PcaResult:
    n_samples: int
    n_features: int
    n_components: int
    standardize: bool
    feature_names: list[str]
    scores: list[list[float]]
    loadings: list[list[float]]
    singular_values: list[float]
    explained_variance: list[float]
    explained_variance_ratio: list[float]
    cumulative_explained_variance_ratio: list[float]
    plot_scores: list[list[float]] | None = None
    sample_labels: list[str] | None = None
    group_labels: list[str] | None = None
    plot_sample_indices: list[int] | None = None
    group_summaries: list[dict[str, Any]] | None = None
    method_version: str = "1.0.0"


def _validate_distance_matrix(
    distance_matrix: Sequence[Sequence[float]] | np.ndarray,
) -> np.ndarray:
    if isinstance(distance_matrix, np.ndarray):
        if distance_matrix.ndim != 2 or distance_matrix.shape[0] < 3:
            raise ValueError("distance_matrix must be at least 3x3")
        n = int(distance_matrix.shape[0])
        if n > 1000:
            raise ValueError("distance_matrix must be at most 1000x1000")
        if int(distance_matrix.shape[1]) != n:
            raise ValueError("distance_matrix must be square")
        if distance_matrix.dtype == np.bool_ or not np.issubdtype(
            distance_matrix.dtype, np.number
        ):
            raise ValueError("distance_matrix must contain numeric values")
        d = np.asarray(distance_matrix, dtype=np.float64)
        if not bool(np.all(np.isfinite(d))) or bool(np.any(d < 0.0)):
            raise ValueError("distance_matrix values must be finite and non-negative")
    else:
        if not isinstance(distance_matrix, Sequence) or len(distance_matrix) < 3:
            raise ValueError("distance_matrix must be at least 3x3")
        n = len(distance_matrix)
        if n > 1000:
            raise ValueError("distance_matrix must be at most 1000x1000")
        rows: list[list[float]] = []
        for r in distance_matrix:
            if not isinstance(r, Sequence) or len(r) != n:
                raise ValueError("distance_matrix must be square")
            row_vals: list[float] = []
            for v in r:
                if isinstance(v, (bool, np.bool_)) or not isinstance(
                    v, (int, float, np.integer, np.floating)
                ):
                    raise ValueError("distance_matrix must contain numeric values")
                fv = float(v)
                if not math.isfinite(fv) or fv < 0.0:
                    raise ValueError(
                        "distance_matrix values must be finite and non-negative"
                    )
                row_vals.append(fv)
            rows.append(row_vals)
        d = np.asarray(rows, dtype=float)
    if float(np.max(np.abs(np.diag(d)))) > 1e-9:
        raise ValueError("distance_matrix diagonal must be zero")
    if float(np.max(np.abs(d - d.T))) > 1e-6:
        raise ValueError("distance_matrix must be symmetric")
    d = 0.5 * (d + d.T)
    np.fill_diagonal(d, 0.0)
    return d


def _dbscan_precomputed(d: np.ndarray, eps: float, min_samples: int) -> list[int]:
    n = d.shape[0]
    labels = [-1] * n
    visited = [False] * n
    cluster_id = 0
    for i in range(n):
        if visited[i]:
            continue
        visited[i] = True
        neighbors = [int(j) for j in np.flatnonzero(d[i] <= eps)]
        if len(neighbors) < min_samples:
            continue
        cluster_id += 1
        labels[i] = cluster_id
        queue = list(neighbors)
        head = 0
        in_queue = set(queue)
        while head < len(queue):
            q = queue[head]
            head += 1
            if not visited[q]:
                visited[q] = True
                q_neighbors = [int(j) for j in np.flatnonzero(d[q] <= eps)]
                if len(q_neighbors) >= min_samples:
                    for nb in q_neighbors:
                        if nb not in in_queue:
                            in_queue.add(nb)
                            queue.append(nb)
            if labels[q] == -1:
                labels[q] = cluster_id
    return labels


def _silhouette_precomputed(d: np.ndarray, labels: list[int]) -> float | None:
    unique_clusters = sorted({c for c in labels if c >= 0})
    if len(unique_clusters) < 2:
        return None
    members = {
        c: [i for i, lbl in enumerate(labels) if lbl == c] for c in unique_clusters
    }
    scores: list[float] = []
    for i, c in enumerate(labels):
        if c < 0:
            continue
        own = members[c]
        if len(own) <= 1:
            scores.append(0.0)
            continue
        a_i = float(np.sum(d[i, own])) / (len(own) - 1)
        b_i = min(
            float(np.mean(d[i, members[other]]))
            for other in unique_clusters
            if other != c
        )
        denom = max(a_i, b_i)
        scores.append(0.0 if denom <= 0.0 else (b_i - a_i) / denom)
    return float(np.mean(scores)) if scores else None


def _classical_mds(
    d: np.ndarray, n_components: int
) -> tuple[list[list[float]], list[float]]:
    if n_components <= 0:
        return [], []
    n = d.shape[0]
    k = min(n_components, n - 1)
    d2 = d * d
    row_mean = np.mean(d2, axis=1, keepdims=True)
    col_mean = np.mean(d2, axis=0, keepdims=True)
    grand_mean = float(np.mean(d2))
    b = -0.5 * (d2 - row_mean - col_mean + grand_mean)
    b = 0.5 * (b + b.T)
    eigvals, eigvecs = np.linalg.eigh(b)
    order = np.argsort(eigvals)[::-1]
    eigvals = eigvals[order]
    eigvecs = eigvecs[:, order]
    pos_mask = eigvals > 1e-12
    total_pos = float(np.sum(eigvals[pos_mask])) if np.any(pos_mask) else 0.0
    coords = np.zeros((n, k), dtype=float)
    ratios: list[float] = []
    for j in range(k):
        ev = float(eigvals[j])
        if ev > 1e-12:
            vec = eigvecs[:, j]
            pivot = int(np.argmax(np.abs(vec)))
            if vec[pivot] < 0.0:
                vec = -vec
            coords[:, j] = vec * math.sqrt(ev)
            ratios.append(float(ev / total_pos) if total_pos > 0.0 else 0.0)
        else:
            ratios.append(0.0)
    return [[float(x) for x in row] for row in coords], ratios


def distance_clustering(
    distance_matrix: Sequence[Sequence[float]],
    *,
    method: str = "hierarchical",
    linkage: str = "average",
    n_clusters: int | None = None,
    distance_threshold: float | None = None,
    min_samples: int = 3,
    mds_components: int = 2,
) -> DistanceClusteringResult:
    """Cluster a precomputed symmetric distance matrix with medoids, silhouette, and classical MDS."""
    d = _validate_distance_matrix(distance_matrix)
    n = int(d.shape[0])
    if method not in ("hierarchical", "dbscan"):
        raise ValueError("method must be 'hierarchical' or 'dbscan'")
    if (
        isinstance(mds_components, bool)
        or not isinstance(mds_components, int)
        or not (0 <= mds_components <= 5)
    ):
        raise ValueError("mds_components must be an integer between 0 and 5")

    used_linkage: str | None = None
    if method == "hierarchical":
        if linkage not in ("average", "complete", "single", "ward_approx"):
            raise ValueError(
                "linkage must be 'average', 'complete', 'single', or 'ward_approx'"
            )
        used_linkage = linkage
        scipy_method = "ward" if linkage == "ward_approx" else linkage
        condensed = squareform(d, checks=False)
        z = scipy_linkage(condensed, method=scipy_method)
        if distance_threshold is not None:
            if (
                isinstance(distance_threshold, bool)
                or not isinstance(distance_threshold, (int, float))
                or not math.isfinite(float(distance_threshold))
                or float(distance_threshold) < 0.0
            ):
                raise ValueError("distance_threshold must be finite and non-negative")
            raw_labels = fcluster(z, t=float(distance_threshold), criterion="distance")
        else:
            k = n_clusters if n_clusters is not None else min(3, n)
            if isinstance(k, bool) or not isinstance(k, int) or not (1 <= k <= n):
                raise ValueError("n_clusters must be an integer between 1 and n_items")
            raw_labels = fcluster(z, t=k, criterion="maxclust")
        remap: dict[int, int] = {}
        labels: list[int] = []
        for lbl in raw_labels:
            key = int(lbl)
            if key not in remap:
                remap[key] = len(remap) + 1
            labels.append(remap[key])
    else:
        if distance_threshold is None:
            raise ValueError(
                "distance_threshold (eps) is required when method='dbscan'"
            )
        if (
            isinstance(distance_threshold, bool)
            or not isinstance(distance_threshold, (int, float))
            or not math.isfinite(float(distance_threshold))
            or float(distance_threshold) < 0.0
        ):
            raise ValueError("distance_threshold must be finite and non-negative")
        if (
            isinstance(min_samples, bool)
            or not isinstance(min_samples, int)
            or min_samples < 1
        ):
            raise ValueError("min_samples must be an integer >= 1")
        labels = _dbscan_precomputed(d, float(distance_threshold), min_samples)

    unique_clusters = sorted({c for c in labels if c >= 0})
    noise_count = sum(1 for c in labels if c < 0)
    clusters: list[dict[str, Any]] = []
    for cid in unique_clusters:
        members = [i for i, lbl in enumerate(labels) if lbl == cid]
        sub = d[np.ix_(members, members)]
        row_sums = np.sum(sub, axis=1)
        medoid_local = int(np.argmin(row_sums))
        medoid_index = int(members[medoid_local])
        if len(members) > 1:
            iu = np.triu_indices(len(members), k=1)
            mean_intra = float(np.mean(sub[iu]))
        else:
            mean_intra = 0.0
        clusters.append(
            {
                "cluster_id": int(cid),
                "size": len(members),
                "medoid_index": medoid_index,
                "mean_intra_distance": mean_intra,
                "member_indices": members,
            }
        )

    sil = _silhouette_precomputed(d, labels)
    mds_coords, mds_ratios = _classical_mds(d, mds_components)

    return DistanceClusteringResult(
        n_items=n,
        method=method,
        linkage=used_linkage,
        n_clusters=len(unique_clusters),
        noise_count=noise_count,
        labels=labels,
        clusters=clusters,
        silhouette_mean=sil,
        mds_coordinates=mds_coords,
        mds_explained_variance_ratio=mds_ratios,
    )


def _parse_pca_labels(
    raw: Sequence[str] | np.ndarray | None, *, name: str, expected_length: int
) -> list[str] | None:
    if raw is None:
        return None
    if isinstance(raw, np.ndarray):
        if raw.ndim != 1:
            raise ValueError(f"{name} must be a 1D sequence of nonempty strings")
        items = raw.tolist()
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        items = list(raw)
    else:
        raise ValueError(f"{name} must be a sequence of nonempty strings")
    if len(items) != expected_length:
        raise ValueError(f"{name} length must match number of rows")
    parsed: list[str] = []
    for item in items:
        if not isinstance(item, str) or item == "":
            raise ValueError(f"{name} must contain only nonempty strings")
        parsed.append(item)
    return parsed


def _pca_group_summaries(
    scores: np.ndarray, group_labels: list[str], k: int
) -> list[dict[str, Any]]:
    grouped_indices: dict[str, list[int]] = {}
    for idx, label in enumerate(group_labels):
        grouped_indices.setdefault(label, []).append(idx)
    summaries: list[dict[str, Any]] = []
    for group_name, indices in grouped_indices.items():
        count = len(indices)
        idx_arr = np.asarray(indices, dtype=np.int64)
        centroid_pc1 = float(np.mean(scores[idx_arr, 0]))
        centroid_pc2 = float(np.mean(scores[idx_arr, 1])) if k >= 2 else None
        rx: float | None = None
        ry: float | None = None
        angle_deg: float | None = None
        if count >= 2 and k >= 2:
            pts = scores[idx_arr, :2]
            cov = np.cov(pts, rowvar=False, ddof=1)
            cov = 0.5 * (cov + cov.T)
            eigvals, eigvecs = np.linalg.eigh(cov)
            major_val = max(0.0, float(eigvals[1]))
            minor_val = max(0.0, float(eigvals[0]))
            major_vec = eigvecs[:, 1]
            if major_vec[0] < 0.0 or (major_vec[0] == 0.0 and major_vec[1] < 0.0):
                major_vec = -major_vec
            rx = float(1.5 * math.sqrt(major_val))
            ry = float(1.5 * math.sqrt(minor_val))
            angle_deg = float(
                math.degrees(math.atan2(float(major_vec[1]), float(major_vec[0])))
            )
        summaries.append(
            {
                "group": group_name,
                "count": count,
                "centroid_pc1": centroid_pc1,
                "centroid_pc2": centroid_pc2,
                "rx": rx,
                "ry": ry,
                "angle_deg": angle_deg,
            }
        )
    return summaries


def pca(
    matrix: Sequence[Sequence[float]] | np.ndarray,
    *,
    n_components: int = 2,
    standardize: bool = False,
    feature_names: Sequence[str] | None = None,
    sample_labels: Sequence[str] | np.ndarray | None = None,
    group_labels: Sequence[str] | np.ndarray | None = None,
) -> PcaResult:
    """Compute deterministic-sign SVD PCA scores, loadings, and explained variance ratios."""
    max_rows = effective_max_rows(5000)
    if isinstance(matrix, np.ndarray):
        if matrix.ndim != 2 or matrix.shape[0] < 2:
            raise ValueError("matrix must have at least 2 rows")
        n_samples = int(matrix.shape[0])
        if n_samples > max_rows:
            raise ValueError(f"matrix must have at most {max_rows} rows")
        n_features = int(matrix.shape[1])
        if n_features < 1:
            raise ValueError("matrix must have at least 1 column")
        if n_features > 2000:
            raise ValueError("matrix must have at most 2000 columns")
        if matrix.dtype == np.bool_ or not np.issubdtype(matrix.dtype, np.number):
            raise ValueError("matrix entries must be numeric")
        x = np.asarray(matrix, dtype=np.float64)
        if not bool(np.all(np.isfinite(x))):
            raise ValueError("matrix entries must be finite")
    else:
        if not isinstance(matrix, Sequence) or len(matrix) < 2:
            raise ValueError("matrix must have at least 2 rows")
        n_samples = len(matrix)
        if n_samples > max_rows:
            raise ValueError(f"matrix must have at most {max_rows} rows")
        first_row = matrix[0]
        if not isinstance(first_row, Sequence) or len(first_row) < 1:
            raise ValueError("matrix must have at least 1 column")
        n_features = len(first_row)
        if n_features > 2000:
            raise ValueError("matrix must have at most 2000 columns")

        rows: list[list[float]] = []
        for r in matrix:
            if not isinstance(r, Sequence) or len(r) != n_features:
                raise ValueError("matrix rows must all have the same length")
            vals: list[float] = []
            for v in r:
                if isinstance(v, (bool, np.bool_)) or not isinstance(
                    v, (int, float, np.integer, np.floating)
                ):
                    raise ValueError("matrix entries must be numeric")
                fv = float(v)
                if not math.isfinite(fv):
                    raise ValueError("matrix entries must be finite")
                vals.append(fv)
            rows.append(vals)
        x = np.asarray(rows, dtype=float)

    if (
        isinstance(n_components, bool)
        or not isinstance(n_components, int)
        or n_components < 1
    ):
        raise ValueError("n_components must be an integer >= 1")
    max_k = min(n_samples, n_features)
    k = min(n_components, max_k)

    if feature_names is not None:
        if len(feature_names) != n_features:
            raise ValueError("feature_names length must match number of columns")
        names = [str(x_name) for x_name in feature_names]
    else:
        names = [f"feature_{j}" for j in range(n_features)]
    parsed_sample_labels = _parse_pca_labels(
        sample_labels, name="sample_labels", expected_length=n_samples
    )
    parsed_group_labels = _parse_pca_labels(
        group_labels, name="group_labels", expected_length=n_samples
    )
    x_centered = x - np.mean(x, axis=0, keepdims=True)
    if standardize:
        stds = np.std(x_centered, axis=0, ddof=1)
        stds = np.where(stds > 0.0, stds, 1.0)
        x_centered = x_centered / stds

    u, s, vt = np.linalg.svd(x_centered, full_matrices=False)
    for j in range(vt.shape[0]):
        pivot = int(np.argmax(np.abs(vt[j])))
        if vt[j, pivot] < 0.0:
            vt[j] = -vt[j]
            u[:, j] = -u[:, j]

    explained_var_all = (s * s) / float(n_samples - 1)
    total_var = float(np.sum(explained_var_all))
    if total_var > 0.0:
        ratios_all = explained_var_all / total_var
    else:
        ratios_all = np.zeros_like(explained_var_all)

    scores = u[:, :k] * s[:k]
    loadings = vt[:k, :]
    ev = [float(val) for val in explained_var_all[:k]]
    evr = [float(val) for val in ratios_all[:k]]
    cum = [float(val) for val in np.cumsum(ratios_all[:k])]

    plot_scores: list[list[float]] | None = None
    plot_sample_indices: list[int] | None = None
    if n_samples > 1000:
        sample_idx = np.linspace(0, n_samples - 1, 1000, dtype=np.int64)
        plot_sample_indices = [int(idx) for idx in sample_idx]
        plot_dims = min(2, k)
        plot_scores = [
            [float(val) for val in row] for row in scores[sample_idx, :plot_dims]
        ]
    group_summaries = (
        _pca_group_summaries(scores, parsed_group_labels, k)
        if parsed_group_labels is not None
        else None
    )
    if n_samples <= 5000:
        scores_out = [[float(val) for val in row] for row in scores]
        sample_labels_out = parsed_sample_labels
        group_labels_out = parsed_group_labels
    else:
        scores_out = []
        sample_labels_out = (
            [parsed_sample_labels[idx] for idx in plot_sample_indices]
            if parsed_sample_labels is not None and plot_sample_indices is not None
            else None
        )
        group_labels_out = (
            [parsed_group_labels[idx] for idx in plot_sample_indices]
            if parsed_group_labels is not None and plot_sample_indices is not None
            else None
        )
    return PcaResult(
        n_samples=n_samples,
        n_features=n_features,
        n_components=k,
        standardize=bool(standardize),
        feature_names=names,
        scores=scores_out,
        loadings=[[float(val) for val in row] for row in loadings],
        singular_values=[float(val) for val in s[:k]],
        explained_variance=ev,
        explained_variance_ratio=evr,
        cumulative_explained_variance_ratio=cum,
        plot_scores=plot_scores,
        sample_labels=sample_labels_out,
        group_labels=group_labels_out,
        plot_sample_indices=plot_sample_indices,
        group_summaries=group_summaries,
    )


__all__ = ["DistanceClusteringResult", "PcaResult", "distance_clustering", "pca"]
