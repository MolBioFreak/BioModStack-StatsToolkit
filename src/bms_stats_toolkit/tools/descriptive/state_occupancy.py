"""State occupancy estimation, reconciliation, temporal diagnostics, weighting, and contrasts."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import math
from typing import Any, Final

import numpy as np
import pyarrow as pa
import scipy

from bms_stats_toolkit.tools._validation import (
    effective_max_rows,
    finite_scalar,
    significance_level,
)
from bms_stats_toolkit.tools.inference.categorical import (
    newcombe_wilson_difference_interval,
    wilson_score_interval,
)
from bms_stats_toolkit.tools.timeseries.convergence import convergence_diagnostics

MAX_STATE_OCCUPANCY_INLINE_ROWS: Final = 100_000
MAX_STATE_OCCUPANCY_GROUPS: Final = 200
MAX_STATE_OCCUPANCY_CATEGORIES: Final = 200
MAX_STATE_OCCUPANCY_CONTRASTS: Final = 200
MAX_STATE_OCCUPANCY_RESAMPLES: Final = 50_000
MIN_STATE_OCCUPANCY_RESAMPLES: Final = 100
MIN_BOOTSTRAP_UNITS: Final = 4
MAX_PER_UNIT_EVIDENCE_ITEMS: Final = 250
_MIN_CONVERGENCE_LENGTH: Final = 12
_REGULAR_SPACING_RTOL: Final = 1e-6
_BOOTSTRAP_BATCH_CELLS: Final = 2_000_000

_VALID_SAMPLING_BASES: Final = frozenset(
    {"independent", "paired", "nested", "time_series", "weighted", "unknown"}
)
_VALID_EVENT_MODES: Final = frozenset({"binary", "exclusive", "overlapping"})
_VALID_UNITS: Final = frozenset(
    {"observation", "parent", "paired_unit", "replica", "block", "unknown"}
)
_VALID_REPLICA_AGGREGATIONS: Final = frozenset({"equal_replica", "pooled_time"})
_VALID_WEIGHT_NORMALIZATIONS: Final = frozenset({"sum_to_one", "unnormalized_ratio"})
_VALID_MISSING_WEIGHT_POLICIES: Final = frozenset({"unavailable", "exclude"})
_VALID_INTERVAL_METHODS: Final = frozenset(
    {
        "auto",
        "none",
        "wilson",
        "newcombe_wilson",
        "paired_unit_bootstrap",
        "nested_unit_bootstrap",
        "replica_bootstrap",
        "block_bootstrap",
    }
)
_VALID_FAMILY_ADJUSTMENTS: Final = frozenset({"none", "bonferroni"})


@dataclass(frozen=True, slots=True)
class StateOccupancyResult:
    sampling_basis: str
    event_mode: str
    unit_of_independence: str
    target_state: str | None
    categories: list[str]
    unknown_labels: list[str]
    replica_aggregation: str
    interval_method_requested: str
    alpha: float
    coverage: float
    n_resamples: int
    seed: int
    time_unit: str | None
    weight_source: str | None
    weight_normalization: str
    missing_weight_policy: str
    confirmatory_family: dict[str, Any] | None
    requested_count: int | None
    returned_count: int
    duplicate_observation_count: int
    selected_unique_count: int
    eligible_count: int
    excluded_count: int
    group_count: int
    contrast_count: int
    reconciliation: dict[str, Any]
    group_order: list[str]
    groups: list[dict[str, Any]]
    contrasts: list[dict[str, Any]]
    diagnostics: list[str]
    warnings: list[str]
    assumptions: list[str]
    backend_package: str = "scipy"
    backend_version: str = scipy.__version__
    method_version: str = "1.0.0"


@dataclass(slots=True)
class _Row:
    index: int
    group: str | None
    state: str | None
    events: dict[str, int | None]
    observation_id: str | None
    unit_id: str | None
    pair_id: str | None
    replica_id: str
    segment_id: str
    time: float | None
    duration: float | None
    interval_start: float | None
    interval_end: float | None
    weight: float | None
    value: float | None
    upstream_exclusion: str | None
    flags: tuple[str, ...]
    primary_exclusion: str | None = None
    raw_eligible: bool = False
    resolved_duration: float = 0.0
    resolved_start: float | None = None
    resolved_end: float | None = None
    ambiguous_overlap: bool = False


def _validate_int_scalar(
    value: int, *, name: str, minimum: int, maximum: int | None = None
) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"{name} must be an integer")
    result = int(value)
    if result < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    if maximum is not None and result > maximum:
        raise ValueError(f"{name} must be at most {maximum}")
    return result


def _coerce_sequence(seq: Any, *, name: str) -> list[Any]:
    if isinstance(seq, (pa.Array, pa.ChunkedArray)):
        return list(seq.to_pylist())
    if isinstance(seq, np.ndarray):
        if seq.ndim != 1:
            raise ValueError(f"{name} must be a 1D array")
        return list(seq.tolist())
    if isinstance(seq, (str, bytes)) or not isinstance(seq, Iterable):
        raise ValueError(f"{name} must be an array")
    return list(seq)


def _to_optional_str_list(seq: Any, *, name: str) -> list[str | None]:
    raw = _coerce_sequence(seq, name=name)
    out: list[str | None] = []
    for idx, item in enumerate(raw):
        if item is None:
            out.append(None)
        elif isinstance(item, str) and len(item) >= 1:
            out.append(item)
        else:
            raise ValueError(f"{name}[{idx}] must be a non-empty string or null")
    return out


def _to_optional_float_list(seq: Any, *, name: str) -> list[float | None]:
    raw = _coerce_sequence(seq, name=name)
    out: list[float | None] = []
    for idx, item in enumerate(raw):
        if item is None:
            out.append(None)
        elif isinstance(item, (bool, np.bool_)) or not isinstance(
            item, (int, float, np.integer, np.floating)
        ):
            raise ValueError(f"{name}[{idx}] must be a number or null")
        else:
            try:
                out.append(float(item))
            except (OverflowError, TypeError, ValueError) as exc:
                raise ValueError(
                    f"{name}[{idx}] must be within supported float range"
                ) from exc
    return out


def _to_optional_binary_list(seq: Any, *, name: str) -> list[int | None]:
    raw = _coerce_sequence(seq, name=name)
    out: list[int | None] = []
    for idx, item in enumerate(raw):
        if item is None:
            out.append(None)
        elif isinstance(item, (bool, np.bool_)):
            out.append(1 if bool(item) else 0)
        elif isinstance(item, (int, np.integer)) and int(item) in (0, 1):
            out.append(int(item))
        elif isinstance(item, (float, np.floating)):
            val = float(item)
            if math.isnan(val):
                out.append(None)
            elif val in (0.0, 1.0):
                out.append(int(val))
            else:
                raise ValueError(f"{name}[{idx}] must be 0, 1, or null")
        else:
            raise ValueError(f"{name}[{idx}] must be 0, 1, or null")
    return out


def _to_optional_flags_list(seq: Any, *, name: str) -> list[tuple[str, ...]]:
    raw = _coerce_sequence(seq, name=name)
    out: list[tuple[str, ...]] = []
    for idx, item in enumerate(raw):
        if item is None:
            out.append(())
            continue
        if isinstance(item, (str, bytes)) or not isinstance(item, Iterable):
            raise ValueError(f"{name}[{idx}] must be a list of strings or null")
        seen: list[str] = []
        seen_set: set[str] = set()
        for flag_idx, flag in enumerate(item):
            if not isinstance(flag, str) or not flag:
                raise ValueError(
                    f"{name}[{idx}][{flag_idx}] must be a non-empty string"
                )
            if flag not in seen_set:
                seen_set.add(flag)
                seen.append(flag)
        out.append(tuple(seen))
    return out


def _rng_for_key(seed: int, *parts: str) -> np.random.Generator:
    payload = "\x1f".join([str(seed), *parts]).encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    words = [
        int.from_bytes(digest[offset : offset + 4], "little")
        for offset in range(0, 32, 4)
    ]
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(words)))


def _bootstrap_ratio_distribution(
    numerators: np.ndarray,
    denominators: np.ndarray,
    *,
    n_resamples: int,
    rng: np.random.Generator,
) -> np.ndarray:
    k = int(numerators.size)
    if k < 1:
        raise ValueError("bootstrap requires at least 1 unit")
    out = np.empty(n_resamples, dtype=np.float64)
    batch = max(1, min(n_resamples, _BOOTSTRAP_BATCH_CELLS // max(1, k)))
    pos = 0
    while pos < n_resamples:
        end = min(n_resamples, pos + batch)
        size = end - pos
        idx = rng.integers(0, k, size=(size, k))
        num_sums = np.sum(numerators[idx], axis=1)
        den_sums = np.sum(denominators[idx], axis=1)
        out[pos:end] = num_sums / den_sums
        pos = end
    return out


def _percentile_ci(
    samples: np.ndarray,
    *,
    alpha: float,
    clip_low: float,
    clip_high: float,
) -> tuple[float, float]:
    if samples.size == 0:
        raise ValueError("bootstrap samples must not be empty")
    first = float(samples[0])
    if bool(np.all(samples == first)):
        clamped = min(clip_high, max(clip_low, first))
        return clamped, clamped
    q_low, q_high = np.quantile(
        samples, [alpha / 2.0, 1.0 - alpha / 2.0], method="linear"
    )
    low = min(clip_high, max(clip_low, float(q_low)))
    high = min(clip_high, max(clip_low, float(q_high)))
    if low > high:
        low, high = high, low
    return low, high


def _is_row_positive(row: _Row, state: str, *, event_mode: str) -> int | None:
    if not row.raw_eligible:
        return None
    if event_mode in {"binary", "exclusive"} and not row.events:
        return 1 if row.state == state else 0
    return row.events.get(state)


def _detect_overlapping_intervals(
    intervals: list[tuple[int, float, float]],
) -> set[int]:
    """Return set of row positions whose [start, end) overlaps any other interval."""
    if len(intervals) < 2:
        return set()
    ordered = sorted(intervals, key=lambda item: (item[1], item[2], item[0]))
    active: list[tuple[float, int]] = []
    overlapped: set[int] = set()
    for pos, start, end in ordered:
        active = [(a_end, a_pos) for a_end, a_pos in active if a_end > start]
        if active:
            overlapped.add(pos)
            for _, a_pos in active:
                overlapped.add(a_pos)
        active.append((end, pos))
    return overlapped


def _build_time_series_group(
    rows: list[_Row],
    *,
    has_intervals: bool,
    has_durations: bool,
    has_times: bool,
    max_time_gap: float | None,
) -> dict[str, Any]:
    """Assign segment-bounded durations and build continuous sub-runs for a time_series group."""
    has_time_basis = has_intervals or has_durations or has_times
    buckets: dict[tuple[str, str], list[_Row]] = {}
    for row in rows:
        buckets.setdefault((row.replica_id, row.segment_id), []).append(row)

    excluded_duration_by_reason: dict[str, float] = {}
    eligible_duration = 0.0
    unbridged_gap_duration = 0.0
    gap_count = 0
    restart_break_count = 0
    overlapping_interval_count = 0
    subruns: list[dict[str, Any]] = []
    warnings_out: list[str] = []

    for (replica_id, segment_id), seg_rows in buckets.items():
        if has_intervals:
            valid_intervals: list[tuple[int, float, float]] = []
            for pos, row in enumerate(seg_rows):
                if (
                    row.interval_start is not None
                    and row.interval_end is not None
                    and math.isfinite(row.interval_start)
                    and math.isfinite(row.interval_end)
                    and row.interval_end >= row.interval_start
                ):
                    dt = float(row.interval_end - row.interval_start)
                    row.resolved_start = float(row.interval_start)
                    row.resolved_end = float(row.interval_end)
                    row.resolved_duration = dt
                    if dt > 0.0:
                        valid_intervals.append(
                            (pos, float(row.interval_start), float(row.interval_end))
                        )
            overlapped = _detect_overlapping_intervals(valid_intervals)
            if overlapped:
                warnings_out.append(
                    "ambiguous_overlapping_intervals_excluded_from_time_sum"
                )
            for pos, row in enumerate(seg_rows):
                if pos in overlapped:
                    row.ambiguous_overlap = True
                    overlapping_interval_count += 1
                    excluded_duration_by_reason["ambiguous_overlapping_interval"] = (
                        excluded_duration_by_reason.get(
                            "ambiguous_overlapping_interval", 0.0
                        )
                        + row.resolved_duration
                    )
                elif row.resolved_duration > 0.0:
                    if row.primary_exclusion is not None:
                        excluded_duration_by_reason[row.primary_exclusion] = (
                            excluded_duration_by_reason.get(row.primary_exclusion, 0.0)
                            + row.resolved_duration
                        )
                    else:
                        eligible_duration += row.resolved_duration
            subruns.append(
                {
                    "replica_id": replica_id,
                    "segment_id": segment_id,
                    "rows": seg_rows,
                    "has_time_basis": True,
                    "mode": "intervals",
                }
            )
            continue

        if has_durations:
            valid_intervals = []
            for pos, row in enumerate(seg_rows):
                if (
                    row.duration is not None
                    and math.isfinite(row.duration)
                    and row.duration >= 0.0
                ):
                    dt = float(row.duration)
                    row.resolved_duration = dt
                    if has_times and row.time is not None and math.isfinite(row.time):
                        row.resolved_start = float(row.time)
                        row.resolved_end = float(row.time + dt)
                        if dt > 0.0:
                            valid_intervals.append(
                                (pos, row.resolved_start, row.resolved_end)
                            )
            overlapped = _detect_overlapping_intervals(valid_intervals)
            if overlapped:
                warnings_out.append(
                    "ambiguous_overlapping_intervals_excluded_from_time_sum"
                )
            # Split subruns on restarts/gaps if times provided alongside durations
            current_run: list[_Row] = []
            prev_time: float | None = None
            for pos, row in enumerate(seg_rows):
                if pos in overlapped:
                    row.ambiguous_overlap = True
                    overlapping_interval_count += 1
                    excluded_duration_by_reason["ambiguous_overlapping_interval"] = (
                        excluded_duration_by_reason.get(
                            "ambiguous_overlapping_interval", 0.0
                        )
                        + row.resolved_duration
                    )
                elif row.resolved_duration > 0.0:
                    if row.primary_exclusion is not None:
                        excluded_duration_by_reason[row.primary_exclusion] = (
                            excluded_duration_by_reason.get(row.primary_exclusion, 0.0)
                            + row.resolved_duration
                        )
                    else:
                        eligible_duration += row.resolved_duration
                if has_times:
                    if row.time is None or not math.isfinite(row.time):
                        if current_run:
                            subruns.append(
                                {
                                    "replica_id": replica_id,
                                    "segment_id": segment_id,
                                    "rows": current_run,
                                    "has_time_basis": True,
                                    "mode": "durations",
                                }
                            )
                            current_run = []
                        prev_time = None
                        continue
                    if prev_time is not None and row.time < prev_time:
                        restart_break_count += 1
                        warnings_out.append("non_monotonic_time_split_as_restart")
                        if current_run:
                            subruns.append(
                                {
                                    "replica_id": replica_id,
                                    "segment_id": segment_id,
                                    "rows": current_run,
                                    "has_time_basis": True,
                                    "mode": "durations",
                                }
                            )
                            current_run = []
                    elif (
                        prev_time is not None
                        and max_time_gap is not None
                        and (row.time - prev_time) > max_time_gap
                    ):
                        gap_count += 1
                        unbridged_gap_duration += float(row.time - prev_time)
                        if current_run:
                            subruns.append(
                                {
                                    "replica_id": replica_id,
                                    "segment_id": segment_id,
                                    "rows": current_run,
                                    "has_time_basis": True,
                                    "mode": "durations",
                                }
                            )
                            current_run = []
                    prev_time = float(row.time)
                current_run.append(row)
            if current_run:
                subruns.append(
                    {
                        "replica_id": replica_id,
                        "segment_id": segment_id,
                        "rows": current_run,
                        "has_time_basis": True,
                        "mode": "durations",
                    }
                )
            continue

        if has_times:
            # Split segment into monotonic finite-time runs (never bridge missing time or restarts)
            monotonic_runs: list[list[_Row]] = []
            current: list[_Row] = []
            prev_t: float | None = None
            for row in seg_rows:
                if row.time is None or not math.isfinite(row.time):
                    if current:
                        monotonic_runs.append(current)
                        current = []
                    prev_t = None
                    continue
                t_val = float(row.time)
                if prev_t is not None and t_val < prev_t:
                    restart_break_count += 1
                    warnings_out.append("non_monotonic_time_split_as_restart")
                    if current:
                        monotonic_runs.append(current)
                        current = []
                current.append(row)
                prev_t = t_val
            if current:
                monotonic_runs.append(current)

            # Within each monotonic run, assign left-label forward intervals; break on gaps; exclude tied overlaps
            for mono in monotonic_runs:
                cont_run: list[_Row] = []
                idx = 0
                m = len(mono)
                while idx < m:
                    t_cur = float(mono[idx].time)  # type: ignore[arg-type]
                    tie_end = idx
                    while tie_end + 1 < m and float(mono[tie_end + 1].time) == t_cur:  # type: ignore[arg-type]
                        tie_end += 1
                    if tie_end > idx:
                        # Ambiguous tied timestamps
                        warnings_out.append(
                            "ambiguous_overlapping_intervals_excluded_from_time_sum"
                        )
                        next_idx = tie_end + 1
                        if next_idx < m:
                            t_next = float(mono[next_idx].time)  # type: ignore[arg-type]
                            dt = t_next - t_cur
                            if max_time_gap is not None and dt > max_time_gap:
                                gap_count += 1
                                unbridged_gap_duration += dt
                                for j in range(idx, tie_end + 1):
                                    mono[j].ambiguous_overlap = True
                                    mono[j].resolved_duration = 0.0
                                    cont_run.append(mono[j])
                                subruns.append(
                                    {
                                        "replica_id": replica_id,
                                        "segment_id": segment_id,
                                        "rows": cont_run,
                                        "has_time_basis": True,
                                        "mode": "forward_times",
                                    }
                                )
                                cont_run = []
                            else:
                                overlapping_interval_count += tie_end - idx + 1
                                excluded_duration_by_reason[
                                    "ambiguous_overlapping_interval"
                                ] = (
                                    excluded_duration_by_reason.get(
                                        "ambiguous_overlapping_interval", 0.0
                                    )
                                    + dt
                                )
                                for j in range(idx, tie_end + 1):
                                    mono[j].ambiguous_overlap = True
                                    mono[j].resolved_start = t_cur
                                    mono[j].resolved_end = t_next
                                    mono[j].resolved_duration = dt if j == idx else 0.0
                                    cont_run.append(mono[j])
                        else:
                            for j in range(idx, tie_end + 1):
                                mono[j].ambiguous_overlap = True
                                mono[j].resolved_duration = 0.0
                                cont_run.append(mono[j])
                        idx = tie_end + 1
                        continue

                    row = mono[idx]
                    if idx + 1 < m:
                        t_next = float(mono[idx + 1].time)  # type: ignore[arg-type]
                        dt = t_next - t_cur
                        if max_time_gap is not None and dt > max_time_gap:
                            gap_count += 1
                            unbridged_gap_duration += dt
                            row.resolved_duration = 0.0
                            cont_run.append(row)
                            subruns.append(
                                {
                                    "replica_id": replica_id,
                                    "segment_id": segment_id,
                                    "rows": cont_run,
                                    "has_time_basis": True,
                                    "mode": "forward_times",
                                }
                            )
                            cont_run = []
                        else:
                            row.resolved_start = t_cur
                            row.resolved_end = t_next
                            row.resolved_duration = dt
                            if row.primary_exclusion is not None:
                                excluded_duration_by_reason[row.primary_exclusion] = (
                                    excluded_duration_by_reason.get(
                                        row.primary_exclusion, 0.0
                                    )
                                    + dt
                                )
                            else:
                                eligible_duration += dt
                            cont_run.append(row)
                    else:
                        # Last timestamp has 0 implied duration
                        row.resolved_duration = 0.0
                        cont_run.append(row)
                    idx += 1
                if cont_run:
                    subruns.append(
                        {
                            "replica_id": replica_id,
                            "segment_id": segment_id,
                            "rows": cont_run,
                            "has_time_basis": True,
                            "mode": "forward_times",
                        }
                    )
            continue

        # Frame-ordered time series without timestamps or durations
        subruns.append(
            {
                "replica_id": replica_id,
                "segment_id": segment_id,
                "rows": seg_rows,
                "has_time_basis": False,
                "mode": "frame_order",
            }
        )

    excluded_duration = float(sum(excluded_duration_by_reason.values()))
    return {
        "has_time_basis": has_time_basis,
        "eligible_duration": float(eligible_duration) if has_time_basis else None,
        "excluded_duration": float(excluded_duration) if has_time_basis else None,
        "excluded_duration_by_reason": {
            k: float(v) for k, v in sorted(excluded_duration_by_reason.items())
        },
        "unbridged_gap_duration": (
            float(unbridged_gap_duration) if has_time_basis else None
        ),
        "total_covered_duration": (
            float(eligible_duration + excluded_duration) if has_time_basis else None
        ),
        "gap_count": gap_count,
        "restart_break_count": restart_break_count,
        "overlapping_interval_count": overlapping_interval_count,
        "segment_count": len(subruns),
        "subruns": subruns,
        "warnings": list(dict.fromkeys(warnings_out)),
    }


def _subrun_regular_spacing(
    subrun: Mapping[str, Any],
    *,
    event_mode: str,
    state: str,
) -> tuple[bool, str | None, np.ndarray | None, np.ndarray | None]:
    """Check whether a subrun satisfies regular spacing and completeness for ACF/ESS."""
    rows: list[_Row] = subrun["rows"]
    if not rows:
        return False, "insufficient_length_for_autocorrelation", None, None
    if any(r.ambiguous_overlap for r in rows):
        return False, "ambiguous_overlapping_intervals", None, None
    if any(r.primary_exclusion is not None for r in rows):
        return False, "internal_gaps_or_exclusions", None, None

    indicators: list[float] = []
    for r in rows:
        pos = _is_row_positive(r, state, event_mode=event_mode)
        if pos is None:
            return False, "internal_gaps_or_exclusions", None, None
        indicators.append(float(pos))
    arr = np.asarray(indicators, dtype=np.float64)

    mode = str(subrun["mode"])
    times_arr: np.ndarray | None = None
    if mode == "forward_times":
        t_vals = np.asarray([float(r.time) for r in rows], dtype=np.float64)  # type: ignore[arg-type]
        if t_vals.size >= 2:
            dts = np.diff(t_vals)
            if bool(np.any(dts <= 0.0)):
                return False, "irregular_sampling_intervals", None, None
            med = float(np.median(dts))
            if (
                med <= 0.0
                or float(np.max(np.abs(dts - med))) / med > _REGULAR_SPACING_RTOL
            ):
                return False, "irregular_sampling_intervals", None, None
        times_arr = t_vals
    elif mode == "durations":
        d_vals = np.asarray(
            [float(r.resolved_duration) for r in rows], dtype=np.float64
        )
        if bool(np.any(d_vals <= 0.0)):
            return False, "irregular_sampling_intervals", None, None
        med = float(np.median(d_vals))
        if (
            med <= 0.0
            or float(np.max(np.abs(d_vals - med))) / med > _REGULAR_SPACING_RTOL
        ):
            return False, "irregular_sampling_intervals", None, None
        if all(r.time is not None and math.isfinite(r.time) for r in rows):
            t_vals = np.asarray([float(r.time) for r in rows], dtype=np.float64)  # type: ignore[arg-type]
            if t_vals.size >= 2:
                dts = np.diff(t_vals)
                if bool(np.any(dts <= 0.0)):
                    return False, "irregular_sampling_intervals", None, None
                med_t = float(np.median(dts))
                if (
                    med_t <= 0.0
                    or float(np.max(np.abs(dts - med_t))) / med_t
                    > _REGULAR_SPACING_RTOL
                ):
                    return False, "irregular_sampling_intervals", None, None
            times_arr = t_vals
    elif mode == "intervals":
        starts = np.asarray([float(r.resolved_start) for r in rows], dtype=np.float64)  # type: ignore[arg-type]
        ends = np.asarray([float(r.resolved_end) for r in rows], dtype=np.float64)  # type: ignore[arg-type]
        d_vals = ends - starts
        if bool(np.any(d_vals <= 0.0)):
            return False, "irregular_sampling_intervals", None, None
        med = float(np.median(d_vals))
        if (
            med <= 0.0
            or float(np.max(np.abs(d_vals - med))) / med > _REGULAR_SPACING_RTOL
        ):
            return False, "irregular_sampling_intervals", None, None
        if starts.size >= 2:
            gaps = np.abs(starts[1:] - ends[:-1])
            if float(np.max(gaps)) / med > _REGULAR_SPACING_RTOL:
                return False, "internal_gaps_or_exclusions", None, None
        times_arr = starts

    if arr.size < _MIN_CONVERGENCE_LENGTH:
        return True, "insufficient_length_for_autocorrelation", arr, times_arr
    return True, None, arr, times_arr


def _count_visits_and_transitions(
    subruns: list[dict[str, Any]],
    *,
    state: str,
    event_mode: str,
) -> tuple[int, int]:
    visits = 0
    transitions = 0
    for subrun in subruns:
        prev: int | None = None
        for row in subrun["rows"]:
            if row.primary_exclusion is not None:
                prev = None
                continue
            pos = _is_row_positive(row, state, event_mode=event_mode)
            if pos is None:
                prev = None
                continue
            if pos == 1 and prev != 1:
                visits += 1
            if prev is not None and pos != prev:
                transitions += 1
            prev = pos
    return visits, transitions


def _compute_time_state_diagnostics(
    ts_info: Mapping[str, Any],
    *,
    state: str,
    event_mode: str,
    alpha: float,
) -> dict[str, Any]:
    subruns: list[dict[str, Any]] = ts_info["subruns"]
    has_time_basis: bool = bool(ts_info["has_time_basis"])

    replica_order: list[str] = []
    replica_subruns: dict[str, list[dict[str, Any]]] = {}
    for subrun in subruns:
        rep = str(subrun["replica_id"])
        if rep not in replica_subruns:
            replica_order.append(rep)
            replica_subruns[rep] = []
        replica_subruns[rep].append(subrun)

    per_replica: list[dict[str, Any]] = []
    valid_replica_fractions: list[float] = []
    total_pos_dur = 0.0
    total_elig_dur = 0.0
    total_visits = 0
    total_transitions = 0
    all_regular = True
    all_ess_available = True
    first_ess_reason: str | None = None
    ess_sum = 0.0
    tau_values: list[float] = []
    g_values: list[float] = []
    block_sems: list[float] = []
    all_certified = True
    any_non_constant = False
    any_eligible_obs = False

    for rep in replica_order:
        rep_runs = replica_subruns[rep]
        rep_pos_dur = 0.0
        rep_elig_dur = 0.0
        rep_excl_dur = 0.0
        rep_elig_frames = 0
        rep_pos_frames = 0
        rep_any_zero = False
        rep_any_one = False
        for sr in rep_runs:
            for row in sr["rows"]:
                if row.primary_exclusion is not None:
                    if has_time_basis and not row.ambiguous_overlap:
                        rep_excl_dur += row.resolved_duration
                    elif has_time_basis and row.ambiguous_overlap:
                        rep_excl_dur += row.resolved_duration
                    continue
                pos = _is_row_positive(row, state, event_mode=event_mode)
                if pos is None:
                    if has_time_basis:
                        rep_excl_dur += row.resolved_duration
                    continue
                rep_elig_frames += 1
                any_eligible_obs = True
                if pos == 1:
                    rep_pos_frames += 1
                    rep_any_one = True
                else:
                    rep_any_zero = True
                if has_time_basis:
                    if row.ambiguous_overlap:
                        rep_excl_dur += row.resolved_duration
                    else:
                        rep_elig_dur += row.resolved_duration
                        if pos == 1:
                            rep_pos_dur += row.resolved_duration
        rep_visits, rep_transitions = _count_visits_and_transitions(
            rep_runs, state=state, event_mode=event_mode
        )
        total_visits += rep_visits
        total_transitions += rep_transitions
        total_pos_dur += rep_pos_dur
        total_elig_dur += rep_elig_dur

        rep_is_constant = rep_elig_frames > 0 and not (rep_any_zero and rep_any_one)
        if rep_any_zero and rep_any_one:
            any_non_constant = True

        if has_time_basis:
            rep_fraction = (
                float(rep_pos_dur / rep_elig_dur) if rep_elig_dur > 0.0 else None
            )
        else:
            rep_fraction = (
                float(rep_pos_frames / rep_elig_frames) if rep_elig_frames > 0 else None
            )
        if rep_fraction is not None:
            valid_replica_fractions.append(rep_fraction)

        # Evaluate indicator-specific autocorrelation/ESS only where assumptions hold
        rep_ess: float | None = None
        rep_tau: float | None = None
        rep_g: float | None = None
        rep_block_sem: float | None = None
        rep_certified = False
        rep_ess_reason: str | None = None
        if rep_elig_frames == 0:
            rep_ess_reason = "no_eligible_data"
        elif rep_is_constant:
            rep_ess_reason = "constant_indicator_trace_no_transitions"
        else:
            seg_ess_list: list[float] = []
            seg_tau_list: list[float] = []
            seg_g_list: list[float] = []
            seg_sem_list: list[float] = []
            seg_certified = True
            for sr in rep_runs:
                is_reg, reason, ind_arr, t_arr = _subrun_regular_spacing(
                    sr, event_mode=event_mode, state=state
                )
                if not is_reg:
                    all_regular = False
                if reason is not None:
                    rep_ess_reason = reason
                    seg_certified = False
                    break
                assert ind_arr is not None
                if float(np.ptp(ind_arr)) == 0.0:
                    rep_ess_reason = "constant_indicator_trace_no_transitions"
                    seg_certified = False
                    break
                diag = convergence_diagnostics(
                    ind_arr,
                    times=t_arr if t_arr is not None else None,
                    alpha=alpha,
                )
                seg_ess_list.append(float(diag.effective_sample_size))
                seg_tau_list.append(float(diag.tau_int))
                seg_g_list.append(float(diag.statistical_inefficiency))
                seg_sem_list.append(float(diag.block_sem))
                _, sr_trans = _count_visits_and_transitions(
                    [sr], state=state, event_mode=event_mode
                )
                if not (diag.converged and sr_trans >= 2):
                    seg_certified = False
            if rep_ess_reason is None and seg_ess_list:
                rep_ess = float(sum(seg_ess_list))
                rep_tau = float(max(seg_tau_list))
                rep_g = float(max(seg_g_list))
                rep_block_sem = float(max(seg_sem_list))
                rep_certified = bool(seg_certified and rep_transitions >= 2)

        if rep_ess is None:
            all_ess_available = False
            all_certified = False
            if first_ess_reason is None:
                first_ess_reason = rep_ess_reason
        else:
            ess_sum += rep_ess
            if rep_tau is not None:
                tau_values.append(rep_tau)
            if rep_g is not None:
                g_values.append(rep_g)
            if rep_block_sem is not None:
                block_sems.append(rep_block_sem)
            if not rep_certified:
                all_certified = False

        per_replica.append(
            {
                "replica_id": rep,
                "fraction": rep_fraction,
                "positive_duration": float(rep_pos_dur) if has_time_basis else None,
                "eligible_duration": float(rep_elig_dur) if has_time_basis else None,
                "excluded_duration": float(rep_excl_dur) if has_time_basis else None,
                "eligible_frame_count": rep_elig_frames,
                "positive_frame_count": rep_pos_frames,
                "visit_count": rep_visits,
                "transition_count": rep_transitions,
                "segment_count": len(rep_runs),
                "is_constant_trace": rep_is_constant,
                "tau_int": rep_tau,
                "statistical_inefficiency": rep_g,
                "effective_sample_size": rep_ess,
                "block_sem": rep_block_sem,
                "convergence_certified": rep_certified,
                "ess_unavailable_reason": rep_ess_reason,
            }
        )

    # Double-check regularity even for constant traces so irregular constant traces report correctly
    for sr in subruns:
        is_reg, _, _, _ = _subrun_regular_spacing(
            sr, event_mode=event_mode, state=state
        )
        if not is_reg:
            all_regular = False

    is_constant_trace = any_eligible_obs and not any_non_constant
    if not valid_replica_fractions:
        equal_replica_fraction: float | None = None
        rep_sd: float | None = None
        rep_min: float | None = None
        rep_max: float | None = None
        rep_range: float | None = None
        rep_median: float | None = None
    else:
        rf_arr = np.asarray(valid_replica_fractions, dtype=np.float64)
        equal_replica_fraction = float(np.mean(rf_arr))
        rep_sd = float(np.std(rf_arr, ddof=1)) if rf_arr.size >= 2 else None
        rep_min = float(np.min(rf_arr))
        rep_max = float(np.max(rf_arr))
        rep_range = float(rep_max - rep_min)
        rep_median = float(np.median(rf_arr))

    if has_time_basis:
        pooled_time_fraction: float | None = (
            float(total_pos_dur / total_elig_dur) if total_elig_dur > 0.0 else None
        )
    else:
        pooled_time_fraction = None

    ess_applicable = (
        bool(valid_replica_fractions) and all_ess_available and not is_constant_trace
    )
    if is_constant_trace:
        group_ess_reason: str | None = (
            "irregular_sampling_intervals"
            if not all_regular
            else "constant_indicator_trace_no_transitions"
        )
        convergence_certified = False
    elif not valid_replica_fractions:
        group_ess_reason = "no_eligible_data"
        convergence_certified = False
    elif not ess_applicable:
        group_ess_reason = first_ess_reason or "assumptions_not_met"
        convergence_certified = False
    else:
        group_ess_reason = None
        convergence_certified = bool(all_certified and total_transitions >= 2)

    return {
        "visit_count": total_visits,
        "transition_count": total_transitions,
        "covered_time": float(total_elig_dur) if has_time_basis else None,
        "positive_duration": float(total_pos_dur) if has_time_basis else None,
        "replica_count": len(replica_order),
        "valid_replica_count": len(valid_replica_fractions),
        "equal_replica_fraction": equal_replica_fraction,
        "pooled_time_fraction": pooled_time_fraction,
        "replica_fraction_sd": rep_sd,
        "replica_fraction_min": rep_min,
        "replica_fraction_max": rep_max,
        "replica_fraction_range": rep_range,
        "replica_fraction_median": rep_median,
        "per_replica": per_replica,
        "is_regularly_spaced": all_regular,
        "is_constant_trace": is_constant_trace,
        "ess_applicable": ess_applicable,
        "temporal_ess": float(ess_sum) if ess_applicable else None,
        "tau_int": float(max(tau_values)) if ess_applicable and tau_values else None,
        "statistical_inefficiency": (
            float(max(g_values)) if ess_applicable and g_values else None
        ),
        "block_sem": float(max(block_sems)) if ess_applicable and block_sems else None,
        "convergence_certified": convergence_certified,
        "ess_unavailable_reason": group_ess_reason,
    }


def _build_contiguous_blocks(
    subruns: list[dict[str, Any]],
    *,
    state: str,
    event_mode: str,
    has_time_basis: bool,
    block_duration: float | None,
    block_size: int | None,
    replica_aggregation: str = "pooled_time",
) -> tuple[np.ndarray, np.ndarray]:
    """Partition continuous sub-runs into contiguous non-overlapping blocks without bridging segments/replicas."""
    block_nums: list[float] = []
    block_dens: list[float] = []
    block_reps: list[str] = []

    if block_duration is not None and has_time_basis:
        width = float(block_duration)
        for sr in subruns:
            rows: list[_Row] = sr["rows"]
            # Accumulate contiguous timeline coordinates within this sub-run
            bins: dict[
                int, list[float]
            ] = {}  # bin_idx -> [pos_dur, elig_dur, span_dur]
            cursor = 0.0
            for row in rows:
                dt = float(row.resolved_duration)
                if dt <= 0.0:
                    continue
                seg_start = cursor
                seg_end = cursor + dt
                cursor = seg_end
                is_elig = (
                    row.primary_exclusion is None
                    and not row.ambiguous_overlap
                    and _is_row_positive(row, state, event_mode=event_mode) is not None
                )
                is_pos = (
                    is_elig and _is_row_positive(row, state, event_mode=event_mode) == 1
                )
                cur = seg_start
                while cur < seg_end - 1e-15:
                    b_idx = int(math.floor(cur / width))
                    b_end = (b_idx + 1) * width
                    piece = min(seg_end, b_end) - cur
                    if piece <= 0.0:
                        b_idx += 1
                        b_end = (b_idx + 1) * width
                        piece = min(seg_end, b_end) - cur
                    entry = bins.setdefault(b_idx, [0.0, 0.0, 0.0])
                    entry[2] += piece
                    if is_elig:
                        entry[1] += piece
                        if is_pos:
                            entry[0] += piece
                    cur += piece
            sr_blocks = [
                [bins[k][0], bins[k][1], bins[k][2]]
                for k in sorted(bins)
                if bins[k][1] > 0.0
            ]
            if len(sr_blocks) >= 2 and sr_blocks[-1][2] < 0.5 * width:
                sr_blocks[-2][0] += sr_blocks[-1][0]
                sr_blocks[-2][1] += sr_blocks[-1][1]
                sr_blocks[-2][2] += sr_blocks[-1][2]
                sr_blocks.pop()
            for pos_d, elig_d, _ in sr_blocks:
                block_nums.append(pos_d)
                block_dens.append(elig_d)
                block_reps.append(str(sr["replica_id"]))
        return _finalize_block_weights(
            block_nums, block_dens, block_reps, replica_aggregation=replica_aggregation
        )

    size = int(block_size) if block_size is not None else 1
    for sr in subruns:
        rows = sr["rows"]
        sr_chunks: list[list[float]] = []
        for start in range(0, len(rows), size):
            chunk = rows[start : start + size]
            c_num = 0.0
            c_den = 0.0
            for row in chunk:
                if row.primary_exclusion is not None:
                    continue
                pos = _is_row_positive(row, state, event_mode=event_mode)
                if pos is None:
                    continue
                if has_time_basis:
                    if row.ambiguous_overlap:
                        continue
                    w = float(row.resolved_duration)
                else:
                    w = 1.0
                c_den += w
                if pos == 1:
                    c_num += w
            if c_den > 0.0:
                sr_chunks.append([c_num, c_den, float(len(chunk))])
        if len(sr_chunks) >= 2 and sr_chunks[-1][2] < 0.5 * size:
            sr_chunks[-2][0] += sr_chunks[-1][0]
            sr_chunks[-2][1] += sr_chunks[-1][1]
            sr_chunks[-2][2] += sr_chunks[-1][2]
            sr_chunks.pop()
        for c_num, c_den, _ in sr_chunks:
            block_nums.append(c_num)
            block_dens.append(c_den)
            block_reps.append(str(sr["replica_id"]))
    return _finalize_block_weights(
        block_nums, block_dens, block_reps, replica_aggregation=replica_aggregation
    )


def _finalize_block_weights(
    block_nums: list[float],
    block_dens: list[float],
    block_reps: list[str],
    *,
    replica_aggregation: str,
) -> tuple[np.ndarray, np.ndarray]:
    nums = np.asarray(block_nums, dtype=np.float64)
    dens = np.asarray(block_dens, dtype=np.float64)
    if replica_aggregation != "equal_replica" or nums.size == 0:
        return nums, dens
    rep_totals: dict[str, float] = {}
    for rep, den in zip(block_reps, block_dens, strict=True):
        rep_totals[rep] = rep_totals.get(rep, 0.0) + den
    if len(rep_totals) <= 1:
        return nums, dens
    scales = np.asarray([rep_totals[rep] for rep in block_reps], dtype=np.float64)
    return nums / scales, dens / scales


def _default_block_spec(
    ts_infos: list[Mapping[str, Any]],
    *,
    block_duration: float | None,
    block_size: int | None,
    sensitivity_block_durations: Sequence[float] | None,
    sensitivity_block_sizes: Sequence[int] | None,
) -> tuple[str, float | int, list[float] | list[int]]:
    has_time = all(bool(info["has_time_basis"]) for info in ts_infos)
    if block_duration is not None or (
        block_size is None and has_time and sensitivity_block_sizes is None
    ):
        if block_duration is not None:
            primary_d = float(block_duration)
        else:
            pos_dts = [
                float(r.resolved_duration)
                for info in ts_infos
                for sr in info["subruns"]
                for r in sr["rows"]
                if r.resolved_duration > 0.0 and not r.ambiguous_overlap
            ]
            durs = [
                float(info["eligible_duration"])
                for info in ts_infos
                if info["eligible_duration"] is not None
                and float(info["eligible_duration"]) > 0.0
            ]
            dt_med = float(np.median(pos_dts)) if pos_dts else 1.0
            min_dur = min(durs) if durs else dt_med
            primary_d = max(dt_med, min_dur / 8.0)
        if sensitivity_block_durations is not None:
            cand_d = sorted(
                {float(x) for x in sensitivity_block_durations} | {primary_d}
            )
        else:
            cand_d = sorted({primary_d * 0.5, primary_d, primary_d * 2.0})
        return "duration", primary_d, cand_d

    if block_size is not None:
        primary_s = int(block_size)
    else:
        counts = [sum(len(sr["rows"]) for sr in info["subruns"]) for info in ts_infos]
        min_n = min((c for c in counts if c > 0), default=1)
        primary_s = max(1, min_n // 8)
    if sensitivity_block_sizes is not None:
        cand_s = sorted({int(x) for x in sensitivity_block_sizes} | {primary_s})
    else:
        cand_s = sorted({max(1, primary_s // 2), primary_s, primary_s * 2})
    return "size", primary_s, cand_s


def _empty_interval(
    *,
    alpha: float,
    nominal_alpha: float | None = None,
    scope: str,
    independent_unit: str,
    unit_count: int | None,
    unavailable_reason: str,
    assumptions: list[str],
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "low": None,
        "high": None,
        "coverage": float(1.0 - alpha),
        "alpha": float(alpha),
        "method": None,
        "scope": scope,
        "independent_unit": independent_unit,
        "unit_count": unit_count,
        "n_resamples": None,
        "seed": None,
        "bit_generator": None,
        "block_size": None,
        "block_duration": None,
        "assumptions": list(assumptions),
        "unavailable_reason": unavailable_reason,
    }
    if nominal_alpha is not None:
        payload["nominal_alpha"] = float(nominal_alpha)
    if extra:
        payload.update(extra)
    return payload


def _compute_weighted_group(
    raw_eligible_rows: list[_Row],
    *,
    weights_supplied: bool,
    weight_source: str | None,
    weight_normalization: str,
    missing_weight_policy: str,
    categories: list[str],
    event_mode: str,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], list[str]]:
    warnings_out: list[str] = []
    missing_count = 0
    invalid_count = 0
    nonfinite_count = 0
    zero_count = 0
    evaluable_rows: list[_Row] = []
    evaluable_w: list[float] = []

    for row in raw_eligible_rows:
        w = row.weight
        if not weights_supplied or w is None:
            missing_count += 1
            continue
        if not math.isfinite(w):
            nonfinite_count += 1
            continue
        if w < 0.0:
            invalid_count += 1
            continue
        if w == 0.0:
            zero_count += 1
        evaluable_rows.append(row)
        evaluable_w.append(float(w))

    unavailable_reason: str | None = None
    if not weights_supplied:
        unavailable_reason = "missing_weights"
    elif nonfinite_count > 0:
        unavailable_reason = "nonfinite_weights"
    elif invalid_count > 0:
        unavailable_reason = "invalid_weights"
    elif missing_count > 0 and missing_weight_policy == "unavailable":
        unavailable_reason = "missing_weights"
    elif len(evaluable_w) == 0:
        unavailable_reason = (
            "missing_weights" if missing_count > 0 else "no_eligible_data"
        )

    concentration_count: float | None = None
    evaluable_weight_val: float | None = None
    raw_sum_overflow = False
    state_stats: dict[str, dict[str, Any]] = {}

    if unavailable_reason is None:
        w_arr = np.asarray(evaluable_w, dtype=np.float64)
        w_max = float(np.max(w_arr))
        if w_max <= 0.0:
            unavailable_reason = "zero_total_weight"
            evaluable_weight_val = 0.0
        else:
            u_arr = w_arr / w_max
            sum_u = float(np.sum(u_arr))
            sum_u2 = float(np.sum(u_arr * u_arr))
            concentration_count = float((sum_u * sum_u) / sum_u2)
            with np.errstate(over="ignore"):
                raw_sum = float(np.sum(w_arr))
            if math.isfinite(raw_sum):
                evaluable_weight_val = raw_sum
            else:
                raw_sum_overflow = True
                evaluable_weight_val = sum_u
                warnings_out.append(
                    "weight_sum_overflow_reported_in_max_normalized_units"
                )
            if missing_count > 0 and missing_weight_policy == "exclude":
                warnings_out.append("missing_weights_excluded_from_weighted_estimate")

            for state in categories:
                pos_indices: list[int] = []
                elig_indices: list[int] = []
                for idx, row in enumerate(evaluable_rows):
                    pv = _is_row_positive(row, state, event_mode=event_mode)
                    if pv is None:
                        continue
                    elig_indices.append(idx)
                    if pv == 1:
                        pos_indices.append(idx)
                if not elig_indices:
                    state_stats[state] = {
                        "fraction": None,
                        "numerator_mass": None,
                        "denominator_mass": None,
                        "unavailable_reason": "no_eligible_data",
                    }
                    continue
                sub_w = w_arr[elig_indices]
                sub_max = float(np.max(sub_w))
                if sub_max <= 0.0:
                    state_stats[state] = {
                        "fraction": None,
                        "numerator_mass": 0.0,
                        "denominator_mass": 0.0,
                        "unavailable_reason": "zero_total_weight",
                    }
                    continue
                sub_u = sub_w / sub_max
                den_u = float(np.sum(sub_u))
                pos_mask = (
                    np.isin(elig_indices, pos_indices)
                    if pos_indices
                    else np.zeros(len(elig_indices), dtype=bool)
                )
                num_u = float(np.sum(sub_u[pos_mask]))
                frac = float(num_u / den_u)
                if not raw_sum_overflow:
                    with np.errstate(over="ignore"):
                        den_mass = float(np.sum(sub_w))
                        num_mass = float(np.sum(sub_w[pos_mask]))
                else:
                    den_mass = den_u
                    num_mass = num_u
                state_stats[state] = {
                    "fraction": frac,
                    "numerator_mass": num_mass,
                    "denominator_mass": den_mass,
                    "unavailable_reason": None,
                }

    if unavailable_reason is not None:
        warnings_out.append(f"weighted_occupancy_unavailable:{unavailable_reason}")
        for state in categories:
            state_stats[state] = {
                "fraction": None,
                "numerator_mass": (
                    0.0 if unavailable_reason == "zero_total_weight" else None
                ),
                "denominator_mass": (
                    0.0 if unavailable_reason == "zero_total_weight" else None
                ),
                "unavailable_reason": unavailable_reason,
            }

    weighting_summary = {
        "source": weight_source,
        "normalization": weight_normalization,
        "evaluable_weight": evaluable_weight_val,
        "raw_weight_sum_overflow": raw_sum_overflow,
        "concentration_count": concentration_count,
        "missing_weight_count": missing_count,
        "invalid_weight_count": invalid_count,
        "nonfinite_weight_count": nonfinite_count,
        "zero_weight_count": zero_count,
        "weighted_available": unavailable_reason is None,
        "unavailable_reason": unavailable_reason,
        "note": (
            "concentration_count = (sum w)^2 / sum(w^2) measures weight concentration, "
            "not temporal ESS or independent sample size"
        ),
    }
    return weighting_summary, state_stats, list(dict.fromkeys(warnings_out))


def state_occupancy(
    *,
    sampling_basis: str,
    event_mode: str,
    unit_of_independence: str,
    states: Sequence[str | None] | None = None,
    event_indicators: Mapping[str, Sequence[int | bool | None]] | None = None,
    groups: Sequence[str | None] | None = None,
    observation_ids: Sequence[str | None] | None = None,
    unit_ids: Sequence[str | None] | None = None,
    pair_ids: Sequence[str | None] | None = None,
    replica_ids: Sequence[str | None] | None = None,
    segment_ids: Sequence[str | None] | None = None,
    times: Sequence[float | None] | None = None,
    durations: Sequence[float | None] | None = None,
    interval_starts: Sequence[float | None] | None = None,
    interval_ends: Sequence[float | None] | None = None,
    weights: Sequence[float | None] | None = None,
    values: Sequence[float | None] | None = None,
    exclusion_reasons: Sequence[str | None] | None = None,
    additional_flags: Sequence[Sequence[str] | None] | None = None,
    target_state: str | None = None,
    categories: Sequence[str] | None = None,
    unknown_labels: Sequence[str] | None = None,
    group_order: Sequence[str] | None = None,
    requested_count: int | None = None,
    requested_counts_by_group: Mapping[str, int] | None = None,
    replica_aggregation: str = "equal_replica",
    max_time_gap: float | None = None,
    time_unit: str | None = None,
    weight_source: str | None = None,
    weight_normalization: str = "sum_to_one",
    missing_weight_policy: str = "unavailable",
    contrasts: Sequence[Mapping[str, Any]] | None = None,
    interval_method: str = "auto",
    alpha: float = 0.05,
    n_resamples: int = 2_000,
    seed: int = 0,
    block_size: int | None = None,
    block_duration: float | None = None,
    sensitivity_block_sizes: Sequence[int] | None = None,
    sensitivity_block_durations: Sequence[float] | None = None,
    confirmatory_family: Mapping[str, Any] | None = None,
) -> StateOccupancyResult:
    """Estimate state occupancy with reconciliation, uncertainty, temporal diagnostics, weighting, and contrasts."""
    # 1. Validate scalar configuration
    if sampling_basis not in _VALID_SAMPLING_BASES:
        raise ValueError(
            f"sampling_basis must be one of {sorted(_VALID_SAMPLING_BASES)}"
        )
    if event_mode not in _VALID_EVENT_MODES:
        raise ValueError(f"event_mode must be one of {sorted(_VALID_EVENT_MODES)}")
    if unit_of_independence not in _VALID_UNITS:
        raise ValueError(f"unit_of_independence must be one of {sorted(_VALID_UNITS)}")
    if replica_aggregation not in _VALID_REPLICA_AGGREGATIONS:
        raise ValueError("replica_aggregation must be 'equal_replica' or 'pooled_time'")
    if weight_normalization not in _VALID_WEIGHT_NORMALIZATIONS:
        raise ValueError(
            "weight_normalization must be 'sum_to_one' or 'unnormalized_ratio'"
        )
    if missing_weight_policy not in _VALID_MISSING_WEIGHT_POLICIES:
        raise ValueError("missing_weight_policy must be 'unavailable' or 'exclude'")
    if interval_method not in _VALID_INTERVAL_METHODS:
        raise ValueError(
            f"interval_method must be one of {sorted(_VALID_INTERVAL_METHODS)}"
        )
    level = significance_level(alpha)
    resamples_val = _validate_int_scalar(
        n_resamples,
        name="n_resamples",
        minimum=MIN_STATE_OCCUPANCY_RESAMPLES,
        maximum=MAX_STATE_OCCUPANCY_RESAMPLES,
    )
    seed_val = _validate_int_scalar(seed, name="seed", minimum=0, maximum=4_294_967_295)
    if requested_count is not None:
        requested_count = _validate_int_scalar(
            requested_count, name="requested_count", minimum=0
        )
    req_by_group: dict[str, int] = {}
    if requested_counts_by_group is not None:
        if not isinstance(requested_counts_by_group, Mapping):
            raise ValueError("requested_counts_by_group must be an object")
        for g_key, g_val in requested_counts_by_group.items():
            if not isinstance(g_key, str) or not g_key:
                raise ValueError(
                    "requested_counts_by_group keys must be non-empty strings"
                )
            req_by_group[g_key] = _validate_int_scalar(
                g_val, name=f"requested_counts_by_group.{g_key}", minimum=0
            )
    if max_time_gap is not None:
        max_time_gap = finite_scalar(max_time_gap, name="max_time_gap")
        if max_time_gap <= 0.0:
            raise ValueError("max_time_gap must be greater than 0")
    if block_size is not None:
        block_size = _validate_int_scalar(
            block_size,
            name="block_size",
            minimum=1,
            maximum=MAX_STATE_OCCUPANCY_INLINE_ROWS,
        )
    if block_duration is not None:
        block_duration = finite_scalar(block_duration, name="block_duration")
        if block_duration <= 0.0:
            raise ValueError("block_duration must be greater than 0")
    if block_size is not None and block_duration is not None:
        raise ValueError("block_size and block_duration are mutually exclusive")
    sens_sizes: list[int] | None = None
    if sensitivity_block_sizes is not None:
        sens_sizes = [
            _validate_int_scalar(
                item,
                name=f"sensitivity_block_sizes[{i}]",
                minimum=1,
                maximum=MAX_STATE_OCCUPANCY_INLINE_ROWS,
            )
            for i, item in enumerate(sensitivity_block_sizes)
        ]
        if not 1 <= len(sens_sizes) <= 12:
            raise ValueError("sensitivity_block_sizes must contain 1 to 12 values")
    sens_durs: list[float] | None = None
    if sensitivity_block_durations is not None:
        sens_durs = []
        for i, item in enumerate(sensitivity_block_durations):
            val = finite_scalar(item, name=f"sensitivity_block_durations[{i}]")
            if val <= 0.0:
                raise ValueError("sensitivity_block_durations entries must be positive")
            sens_durs.append(val)
        if not 1 <= len(sens_durs) <= 12:
            raise ValueError("sensitivity_block_durations must contain 1 to 12 values")
    if (interval_starts is None) != (interval_ends is None):
        raise ValueError("interval_starts and interval_ends must be supplied together")

    fam_cfg: dict[str, Any] | None = None
    if confirmatory_family is not None:
        if not isinstance(confirmatory_family, Mapping):
            raise ValueError("confirmatory_family must be an object")
        fam_name = confirmatory_family.get("name")
        fam_adj = confirmatory_family.get("adjustment")
        if not isinstance(fam_name, str) or not fam_name:
            raise ValueError("confirmatory_family.name must be a non-empty string")
        if fam_adj not in _VALID_FAMILY_ADJUSTMENTS:
            raise ValueError(
                f"confirmatory_family.adjustment must be one of {sorted(_VALID_FAMILY_ADJUSTMENTS)}"
            )
        fam_cfg = {"name": fam_name, "adjustment": fam_adj}

    # 2. Validate event inputs and unknown labels
    unknown_list = list(unknown_labels) if unknown_labels is not None else ["Unknown"]
    for idx, lbl in enumerate(unknown_list):
        if not isinstance(lbl, str) or not lbl:
            raise ValueError(f"unknown_labels[{idx}] must be a non-empty string")
    unknown_set = set(unknown_list)

    if states is None and event_indicators is None:
        raise ValueError("either states or event_indicators must be provided")
    if event_mode == "exclusive" and (states is None or event_indicators is not None):
        raise ValueError(
            "event_mode 'exclusive' requires states without event_indicators"
        )
    if event_mode == "overlapping" and (event_indicators is None or states is not None):
        raise ValueError(
            "event_mode 'overlapping' requires event_indicators without states"
        )
    if event_mode == "binary" and states is not None and event_indicators is not None:
        raise ValueError("provide either states or event_indicators, not both")

    max_rows = effective_max_rows(MAX_STATE_OCCUPANCY_INLINE_ROWS)

    # 3. Coerce parallel observation vectors and verify equal length
    lengths: list[tuple[str, int]] = []
    states_vec: list[str | None] | None = None
    if states is not None:
        states_vec = _to_optional_str_list(states, name="states")
        lengths.append(("states", len(states_vec)))

    indicators_map: dict[str, list[int | None]] = {}
    if event_indicators is not None:
        if not isinstance(event_indicators, Mapping) or len(event_indicators) < 1:
            raise ValueError("event_indicators must be a non-empty mapping")
        if len(event_indicators) > MAX_STATE_OCCUPANCY_CATEGORIES:
            raise ValueError(
                f"event_indicators must contain at most {MAX_STATE_OCCUPANCY_CATEGORIES} events"
            )
        for key, raw_col in event_indicators.items():
            if not isinstance(key, str) or not key:
                raise ValueError("event_indicators keys must be non-empty strings")
            vec = _to_optional_binary_list(raw_col, name=f"event_indicators.{key}")
            indicators_map[key] = vec
            lengths.append((f"event_indicators.{key}", len(vec)))

    def _opt_str(val: Any, nm: str) -> list[str | None] | None:
        if val is None:
            return None
        parsed = _to_optional_str_list(val, name=nm)
        lengths.append((nm, len(parsed)))
        return parsed

    def _opt_flt(val: Any, nm: str) -> list[float | None] | None:
        if val is None:
            return None
        parsed = _to_optional_float_list(val, name=nm)
        lengths.append((nm, len(parsed)))
        return parsed

    groups_vec = _opt_str(groups, "groups")
    obs_ids_vec = _opt_str(observation_ids, "observation_ids")
    unit_ids_vec = _opt_str(unit_ids, "unit_ids")
    pair_ids_vec = _opt_str(pair_ids, "pair_ids")
    replica_ids_vec = _opt_str(replica_ids, "replica_ids")
    segment_ids_vec = _opt_str(segment_ids, "segment_ids")
    excl_vec = _opt_str(exclusion_reasons, "exclusion_reasons")
    times_vec = _opt_flt(times, "times")
    durations_vec = _opt_flt(durations, "durations")
    starts_vec = _opt_flt(interval_starts, "interval_starts")
    ends_vec = _opt_flt(interval_ends, "interval_ends")
    weights_vec = _opt_flt(weights, "weights")
    values_vec = _opt_flt(values, "values")
    flags_vec: list[tuple[str, ...]] | None = None
    if additional_flags is not None:
        flags_vec = _to_optional_flags_list(additional_flags, name="additional_flags")
        lengths.append(("additional_flags", len(flags_vec)))

    n_returned = lengths[0][1]
    for col_name, col_len in lengths[1:]:
        if col_len != n_returned:
            raise ValueError(
                f"{col_name} length ({col_len}) must match observation count ({n_returned})"
            )
    if n_returned > max_rows:
        raise ValueError(f"observations must contain at most {max_rows} rows")

    # 4. Resolve target_state and categories
    explicit_categories: list[str] | None = None
    if categories is not None:
        explicit_categories = list(categories)
        if (
            not explicit_categories
            or len(explicit_categories) > MAX_STATE_OCCUPANCY_CATEGORIES
        ):
            raise ValueError(
                f"categories must contain 1 to {MAX_STATE_OCCUPANCY_CATEGORIES} labels"
            )
        if len(set(explicit_categories)) != len(explicit_categories):
            raise ValueError("categories must be unique")
        for cat in explicit_categories:
            if not isinstance(cat, str) or not cat:
                raise ValueError("categories entries must be non-empty strings")
            if cat in unknown_set:
                raise ValueError(f"category '{cat}' cannot also be in unknown_labels")

    resolved_target: str | None = target_state
    if event_mode == "binary":
        if states_vec is not None:
            if not isinstance(resolved_target, str) or not resolved_target:
                raise ValueError("target_state is required in binary mode with states")
            if resolved_target in unknown_set:
                raise ValueError("target_state cannot be in unknown_labels")
            resolved_categories = [resolved_target]
        else:
            if resolved_target is not None:
                if resolved_target not in indicators_map:
                    raise ValueError("target_state must be a key in event_indicators")
                resolved_categories = [resolved_target]
            elif len(indicators_map) == 1:
                resolved_target = next(iter(indicators_map))
                resolved_categories = [resolved_target]
            else:
                raise ValueError(
                    "target_state is required in binary mode when event_indicators has multiple events"
                )
    elif event_mode == "overlapping":
        if explicit_categories is not None:
            missing_ev = [c for c in explicit_categories if c not in indicators_map]
            if missing_ev:
                raise ValueError(
                    f"categories not found in event_indicators: {missing_ev}"
                )
            resolved_categories = explicit_categories
        else:
            resolved_categories = list(indicators_map.keys())
        if resolved_target is not None and resolved_target not in resolved_categories:
            raise ValueError(
                "target_state must be one of the evaluated overlapping events"
            )
    else:  # exclusive
        assert states_vec is not None
        if explicit_categories is not None:
            resolved_categories = explicit_categories
        else:
            seen_cats: list[str] = []
            seen_set: set[str] = set()
            for s in states_vec:
                if s is not None and s not in unknown_set and s not in seen_set:
                    seen_set.add(s)
                    seen_cats.append(s)
            if resolved_target is not None and resolved_target not in seen_set:
                if resolved_target in unknown_set:
                    raise ValueError("target_state cannot be in unknown_labels")
                seen_cats.append(resolved_target)
            resolved_categories = seen_cats
        if resolved_target is not None and resolved_target not in resolved_categories:
            raise ValueError("target_state must be in categories")
    category_set = set(resolved_categories)

    # 5. Deduplicate observation_ids & construct Row objects
    seen_obs_ids: set[str] = set()
    duplicate_obs_count = 0
    unique_rows: list[_Row] = []
    dup_by_group: Counter[str] = Counter()
    returned_by_group: Counter[str] = Counter()
    for idx in range(n_returned):
        grp = "all" if groups_vec is None else groups_vec[idx]
        if grp is not None:
            returned_by_group[grp] += 1
        obs_id = obs_ids_vec[idx] if obs_ids_vec is not None else None
        if obs_id is not None:
            if obs_id in seen_obs_ids:
                duplicate_obs_count += 1
                if grp is not None:
                    dup_by_group[grp] += 1
                continue
            seen_obs_ids.add(obs_id)
        ev_row = (
            {k: indicators_map[k][idx] for k in resolved_categories}
            if indicators_map
            else {}
        )
        unique_rows.append(
            _Row(
                index=idx,
                group=grp,
                state=states_vec[idx] if states_vec is not None else None,
                events=ev_row,
                observation_id=obs_id,
                unit_id=unit_ids_vec[idx] if unit_ids_vec is not None else None,
                pair_id=(
                    pair_ids_vec[idx]
                    if pair_ids_vec is not None
                    else (unit_ids_vec[idx] if unit_ids_vec is not None else None)
                ),
                replica_id=(
                    replica_ids_vec[idx]
                    if (
                        replica_ids_vec is not None and replica_ids_vec[idx] is not None
                    )
                    else "replica_0"
                ),
                segment_id=(
                    segment_ids_vec[idx]
                    if (
                        segment_ids_vec is not None and segment_ids_vec[idx] is not None
                    )
                    else "segment_0"
                ),
                time=times_vec[idx] if times_vec is not None else None,
                duration=durations_vec[idx] if durations_vec is not None else None,
                interval_start=starts_vec[idx] if starts_vec is not None else None,
                interval_end=ends_vec[idx] if ends_vec is not None else None,
                weight=weights_vec[idx] if weights_vec is not None else None,
                value=values_vec[idx] if values_vec is not None else None,
                upstream_exclusion=excl_vec[idx] if excl_vec is not None else None,
                flags=flags_vec[idx] if flags_vec is not None else (),
            )
        )

    # 6. Resolve group_order
    observed_groups: list[str] = []
    observed_group_set: set[str] = set()
    for row in unique_rows:
        if row.group is not None and row.group not in observed_group_set:
            observed_group_set.add(row.group)
            observed_groups.append(row.group)
    if group_order is not None:
        resolved_group_order = list(group_order)
        if len(set(resolved_group_order)) != len(resolved_group_order):
            raise ValueError("group_order must contain unique group names")
        if len(resolved_group_order) > MAX_STATE_OCCUPANCY_GROUPS:
            raise ValueError(
                f"group_order must contain at most {MAX_STATE_OCCUPANCY_GROUPS} groups"
            )
        extra_groups = sorted(observed_group_set - set(resolved_group_order))
        if extra_groups:
            raise ValueError(f"groups not listed in group_order: {extra_groups}")
    else:
        resolved_group_order = observed_groups if observed_groups else ["all"]
        if len(resolved_group_order) > MAX_STATE_OCCUPANCY_GROUPS:
            raise ValueError(
                f"groups must contain at most {MAX_STATE_OCCUPANCY_GROUPS} unique levels"
            )

    # 7. Assign single primary exclusion reason per unique observation (R2.07)
    has_intervals = starts_vec is not None and ends_vec is not None
    has_durations = durations_vec is not None
    has_times = times_vec is not None
    global_warnings: list[str] = []
    global_diagnostics: list[str] = []
    global_assumptions: list[str] = [
        f"sampling_basis={sampling_basis}",
        f"event_mode={event_mode}",
        f"unit_of_independence={unit_of_independence}",
        "uncertainty_conditional_on_model_is_not_model_validation",
    ]
    if duplicate_obs_count > 0:
        global_warnings.append(
            f"duplicate_observation_ids_deduplicated:{duplicate_obs_count}"
        )

    overall_excl_by_reason: Counter[str] = Counter()
    overall_flag_counts: Counter[str] = Counter()
    unmapped_seen = False

    for row in unique_rows:
        for flag in row.flags:
            overall_flag_counts[flag] += 1
        reason: str | None = None
        if row.upstream_exclusion is not None:
            reason = row.upstream_exclusion
        elif row.group is None:
            reason = "missing_group"
        elif values_vec is not None:
            if row.value is None:
                reason = "missing_value"
            elif not math.isfinite(row.value):
                reason = "nonfinite_value"
        if reason is None:
            if event_mode in {"binary", "exclusive"} and not indicators_map:
                if row.state is None:
                    reason = "missing_state"
                elif row.state in unknown_set:
                    reason = "unknown_state"
                elif (
                    event_mode == "exclusive"
                    and explicit_categories is not None
                    and row.state not in category_set
                ):
                    reason = "unmapped_state"
                    unmapped_seen = True
            else:
                if all(row.events.get(c) is None for c in resolved_categories):
                    reason = "missing_state"
        if reason is None and sampling_basis == "time_series":
            if has_intervals:
                if row.interval_start is None or row.interval_end is None:
                    reason = "missing_time"
                elif not (
                    math.isfinite(row.interval_start)
                    and math.isfinite(row.interval_end)
                ):
                    reason = "nonfinite_time"
                elif row.interval_end < row.interval_start:
                    reason = "invalid_duration"
            elif has_durations:
                if row.duration is None:
                    reason = "missing_duration"
                elif not math.isfinite(row.duration):
                    reason = "nonfinite_duration"
                elif row.duration < 0.0:
                    reason = "invalid_duration"
                elif has_times and row.time is not None and not math.isfinite(row.time):
                    reason = "nonfinite_time"
            elif has_times:
                if row.time is None:
                    reason = "missing_time"
                elif not math.isfinite(row.time):
                    reason = "nonfinite_time"
        if reason is None:
            if (
                sampling_basis == "paired"
                and (pair_ids_vec is not None or unit_ids_vec is not None)
                and row.pair_id is None
            ):
                reason = "missing_pair_id"
            elif (
                sampling_basis == "nested"
                and unit_ids_vec is not None
                and row.unit_id is None
            ):
                reason = "missing_unit_id"
            elif (
                sampling_basis == "independent"
                and unit_ids_vec is not None
                and row.unit_id is None
            ):
                reason = "missing_unit_id"
        if reason is None:
            row.raw_eligible = True
        if (
            reason is None
            and sampling_basis == "weighted"
            and weights_vec is not None
            and missing_weight_policy == "exclude"
            and row.weight is None
        ):
            reason = "missing_weight"
        row.primary_exclusion = reason
        if reason is not None:
            overall_excl_by_reason[reason] += 1

    if unmapped_seen:
        global_warnings.append("unmapped_states_excluded")

    # Group rows by group label
    rows_by_group: dict[str, list[_Row]] = {g: [] for g in resolved_group_order}
    for row in unique_rows:
        if row.group is not None:
            rows_by_group[row.group].append(row)

    # Pre-build time_series structures per group so default block specs can inspect all groups
    ts_by_group: dict[str, dict[str, Any]] = {}
    if sampling_basis == "time_series":
        for grp in resolved_group_order:
            ts_by_group[grp] = _build_time_series_group(
                rows_by_group[grp],
                has_intervals=has_intervals,
                has_durations=has_durations,
                has_times=has_times,
                max_time_gap=max_time_gap,
            )
            global_warnings.extend(ts_by_group[grp]["warnings"])

    # Resolve block spec if block_bootstrap may be used
    use_block_bootstrap = sampling_basis == "time_series" and (
        interval_method == "block_bootstrap"
        or (interval_method == "auto" and unit_of_independence == "block")
    )
    block_mode: str | None = None
    primary_block_param: float | int | None = None
    block_candidates: list[Any] = []
    if use_block_bootstrap:
        block_mode, primary_block_param, block_candidates = _default_block_spec(
            list(ts_by_group.values()),
            block_duration=block_duration,
            block_size=block_size,
            sensitivity_block_durations=sens_durs,
            sensitivity_block_sizes=sens_sizes,
        )

    # 8. Evaluate each group
    groups_out: list[dict[str, Any]] = []
    group_internal: dict[str, dict[str, Any]] = {}
    overall_elig_dur = 0.0
    overall_excl_dur = 0.0
    overall_excl_dur_by_reason: Counter[str] = Counter()
    overall_gap_dur = 0.0
    overall_gap_count = 0
    overall_restart_count = 0
    overall_overlap_count = 0
    has_any_time_basis = sampling_basis == "time_series" and (
        has_intervals or has_durations or has_times
    )

    for grp in resolved_group_order:
        g_rows = rows_by_group[grp]
        g_excl: Counter[str] = Counter()
        g_flags: Counter[str] = Counter()
        for r in g_rows:
            for fl in r.flags:
                g_flags[fl] += 1
            if r.primary_exclusion is not None:
                g_excl[r.primary_exclusion] += 1
        g_selected = len(g_rows)
        g_excluded = sum(g_excl.values())
        g_eligible = g_selected - g_excluded
        g_raw_elig_rows = [r for r in g_rows if r.raw_eligible]
        g_elig_rows = [r for r in g_rows if r.primary_exclusion is None]

        ts_info = ts_by_group.get(grp)
        if ts_info is not None:
            if ts_info["eligible_duration"] is not None:
                overall_elig_dur += float(ts_info["eligible_duration"])
            if ts_info["excluded_duration"] is not None:
                overall_excl_dur += float(ts_info["excluded_duration"])
            for r_k, r_v in ts_info["excluded_duration_by_reason"].items():
                overall_excl_dur_by_reason[r_k] += float(r_v)
            if ts_info["unbridged_gap_duration"] is not None:
                overall_gap_dur += float(ts_info["unbridged_gap_duration"])
            overall_gap_count += int(ts_info["gap_count"])
            overall_restart_count += int(ts_info["restart_break_count"])
            overall_overlap_count += int(ts_info["overlapping_interval_count"])

        g_reconciliation = {
            "requested_count": req_by_group.get(
                grp, requested_count if len(resolved_group_order) == 1 else None
            ),
            "returned_count": int(returned_by_group.get(grp, 0)),
            "duplicate_observation_count": int(dup_by_group.get(grp, 0)),
            "selected_unique_count": g_selected,
            "eligible_count": g_eligible,
            "excluded_count": g_excluded,
            "excluded_by_reason": dict(sorted(g_excl.items())),
            "additional_flag_counts": dict(sorted(g_flags.items())),
            "eligible_duration": ts_info["eligible_duration"]
            if ts_info is not None
            else None,
            "excluded_duration": ts_info["excluded_duration"]
            if ts_info is not None
            else None,
            "excluded_duration_by_reason": (
                dict(ts_info["excluded_duration_by_reason"])
                if ts_info is not None
                else {}
            ),
            "unbridged_gap_duration": (
                ts_info["unbridged_gap_duration"] if ts_info is not None else None
            ),
            "total_covered_duration": (
                ts_info["total_covered_duration"] if ts_info is not None else None
            ),
            "gap_count": int(ts_info["gap_count"]) if ts_info is not None else 0,
            "restart_break_count": (
                int(ts_info["restart_break_count"]) if ts_info is not None else 0
            ),
            "overlapping_interval_count": (
                int(ts_info["overlapping_interval_count"]) if ts_info is not None else 0
            ),
        }

        # Independent unit accounting (R2.08, R2.10: duplicate members never inflate unit count!)
        unit_groups: dict[str, list[_Row]] = {}
        if sampling_basis == "paired":
            for r in g_elig_rows:
                uid = r.pair_id if r.pair_id is not None else f"obs:{r.index}"
                unit_groups.setdefault(uid, []).append(r)
        elif sampling_basis == "time_series":
            for r in g_elig_rows:
                unit_groups.setdefault(r.replica_id, []).append(r)
        else:
            for r in g_elig_rows:
                uid = r.unit_id if r.unit_id is not None else f"obs:{r.index}"
                unit_groups.setdefault(uid, []).append(r)

        max_obs_per_unit = (
            max((len(v) for v in unit_groups.values()), default=0) if g_elig_rows else 0
        )
        has_duplicate_unit_members = unit_ids_vec is not None and max_obs_per_unit > 1
        if sampling_basis == "independent" and has_duplicate_unit_members:
            global_warnings.append("multiple_observations_per_independent_unit")

        if unit_of_independence == "unknown" or sampling_basis == "unknown":
            indep_unit_count: int | None = None
        elif sampling_basis == "time_series" and unit_of_independence == "replica":
            indep_unit_count = len({r.replica_id for r in g_elig_rows})
        elif sampling_basis == "time_series" and unit_of_independence == "block":
            indep_unit_count = None  # state-specific block count reported per state
        else:
            indep_unit_count = len(unit_groups)

        # Raw unweighted composition (preserved for weighted and time_series views)
        raw_composition: list[dict[str, Any]] | None = None
        if sampling_basis in {"weighted", "time_series"}:
            raw_composition = []
            for state in resolved_categories:
                r_pos = 0
                r_neg = 0
                for r in g_raw_elig_rows:
                    pv = _is_row_positive(r, state, event_mode=event_mode)
                    if pv == 1:
                        r_pos += 1
                    elif pv == 0:
                        r_neg += 1
                r_elig = r_pos + r_neg
                raw_composition.append(
                    {
                        "state": state,
                        "positive_count": r_pos,
                        "negative_count": r_neg,
                        "eligible_count": r_elig,
                        "fraction": float(r_pos / r_elig) if r_elig > 0 else None,
                        "unavailable_reason": (
                            "no_eligible_data" if r_elig == 0 else None
                        ),
                    }
                )

        # Weighting summary (R2.11)
        weighting_summary: dict[str, Any] | None = None
        weighted_state_stats: dict[str, dict[str, Any]] = {}
        if sampling_basis == "weighted":
            weighting_summary, weighted_state_stats, w_warns = _compute_weighted_group(
                g_raw_elig_rows,
                weights_supplied=weights_vec is not None,
                weight_source=weight_source,
                weight_normalization=weight_normalization,
                missing_weight_policy=missing_weight_policy,
                categories=resolved_categories,
                event_mode=event_mode,
            )
            global_warnings.extend(w_warns)

        # Overlapping summary (R2.07)
        overlapping_summary: dict[str, Any] | None = None
        if event_mode == "overlapping":
            multi_ev = 0
            any_ev = 0
            zero_ev = 0
            for r in g_elig_rows:
                pos_k = sum(1 for c in resolved_categories if r.events.get(c) == 1)
                if pos_k >= 2:
                    multi_ev += 1
                if pos_k >= 1:
                    any_ev += 1
                else:
                    zero_ev += 1
            overlapping_summary = {
                "multi_event_observation_count": multi_ev,
                "any_event_observation_count": any_ev,
                "zero_event_observation_count": zero_ev,
                "sum_of_event_fractions": None,  # filled after state fractions
            }

        # Per-state computation
        scope_label = "binary" if event_mode == "binary" else "marginal"
        state_entries: list[dict[str, Any]] = []
        state_internal: dict[str, dict[str, Any]] = {}

        for state in resolved_categories:
            pos_count = 0
            neg_count = 0
            for r in g_elig_rows:
                pv = _is_row_positive(r, state, event_mode=event_mode)
                if pv == 1:
                    pos_count += 1
                elif pv == 0:
                    neg_count += 1
            st_elig_count = pos_count + neg_count
            st_excl_count = g_selected - st_elig_count
            frame_frac: float | None = (
                float(pos_count / st_elig_count) if st_elig_count > 0 else None
            )

            # Per-unit fractions for nested/paired
            unit_frac_map: dict[str, float] = {}
            unit_counts_map: dict[str, tuple[int, int]] = {}
            if sampling_basis in {"nested", "paired"} or has_duplicate_unit_members:
                for uid, u_rows in sorted(unit_groups.items()):
                    u_pos = 0
                    u_elig = 0
                    for ur in u_rows:
                        pv = _is_row_positive(ur, state, event_mode=event_mode)
                        if pv is not None:
                            u_elig += 1
                            if pv == 1:
                                u_pos += 1
                    if u_elig > 0:
                        unit_frac_map[uid] = float(u_pos / u_elig)
                        unit_counts_map[uid] = (u_pos, u_elig)
            equal_unit_frac: float | None = (
                float(np.mean(list(unit_frac_map.values()))) if unit_frac_map else None
            )
            pooled_obs_frac = (
                frame_frac if sampling_basis in {"nested", "paired"} else None
            )

            num_mass: float | None = None
            den_mass: float | None = None
            primary_frac: float | None = None
            unavail_reason: str | None = None
            equal_rep_frac: float | None = None
            pooled_time_frac: float | None = None
            time_diag: dict[str, Any] | None = None
            block_sens: list[dict[str, Any]] | None = None
            interval_obj: dict[str, Any]

            if sampling_basis == "weighted":
                ws = weighted_state_stats[state]
                primary_frac = ws["fraction"]
                num_mass = ws["numerator_mass"]
                den_mass = ws["denominator_mass"]
                unavail_reason = ws["unavailable_reason"]
                interval_obj = _empty_interval(
                    alpha=level,
                    scope=scope_label,
                    independent_unit=unit_of_independence,
                    unit_count=None,
                    unavailable_reason="weighted_effective_count_not_independent_interval",
                    assumptions=[
                        "externally_weighted_occupancy",
                        "concentration_count_is_not_independent_sample_size",
                    ],
                )
            elif sampling_basis == "time_series":
                assert ts_info is not None
                time_diag = _compute_time_state_diagnostics(
                    ts_info, state=state, event_mode=event_mode, alpha=level
                )
                if time_diag["is_constant_trace"]:
                    global_warnings.append(
                        "constant_trace_does_not_certify_convergence"
                    )
                equal_rep_frac = time_diag["equal_replica_fraction"]
                pooled_time_frac = time_diag["pooled_time_fraction"]
                if ts_info["has_time_basis"]:
                    num_mass = time_diag["positive_duration"]
                    den_mass = time_diag["covered_time"]
                    primary_frac = (
                        equal_rep_frac
                        if replica_aggregation == "equal_replica"
                        else pooled_time_frac
                    )
                    if primary_frac is None:
                        unavail_reason = (
                            "no_eligible_data"
                            if st_elig_count == 0
                            else "zero_eligible_duration"
                        )
                else:
                    primary_frac = (
                        equal_rep_frac
                        if replica_aggregation == "equal_replica"
                        else frame_frac
                    )
                    if primary_frac is None:
                        unavail_reason = "no_eligible_data"

                # Single-group interval for time_series
                if interval_method == "none":
                    interval_obj = _empty_interval(
                        alpha=level,
                        scope=scope_label,
                        independent_unit=unit_of_independence,
                        unit_count=time_diag["valid_replica_count"],
                        unavailable_reason="interval_disabled_by_request",
                        assumptions=["time_series_descriptive_only"],
                    )
                elif interval_method in {"wilson", "newcombe_wilson"}:
                    interval_obj = _empty_interval(
                        alpha=level,
                        scope=scope_label,
                        independent_unit=unit_of_independence,
                        unit_count=time_diag["valid_replica_count"],
                        unavailable_reason="independent_binomial_interval_inapplicable_for_time_series",
                        assumptions=["no_independent_frame_fallback"],
                    )
                elif unit_of_independence == "unknown":
                    interval_obj = _empty_interval(
                        alpha=level,
                        scope=scope_label,
                        independent_unit="unknown",
                        unit_count=None,
                        unavailable_reason="unknown_dependence",
                        assumptions=["unknown_dependence_descriptive_only"],
                    )
                elif use_block_bootstrap:
                    assert block_mode is not None and primary_block_param is not None
                    block_sens = []
                    primary_ci: tuple[float, float] | None = None
                    primary_b_count = 0
                    primary_unavail: str | None = None
                    for cand in block_candidates:
                        b_dur = float(cand) if block_mode == "duration" else None
                        b_sz = int(cand) if block_mode == "size" else None
                        b_nums, b_dens = _build_contiguous_blocks(
                            ts_info["subruns"],
                            state=state,
                            event_mode=event_mode,
                            has_time_basis=bool(ts_info["has_time_basis"]),
                            block_duration=b_dur,
                            block_size=b_sz,
                            replica_aggregation=replica_aggregation,
                        )
                        b_cnt = int(b_nums.size)
                        if b_cnt >= MIN_BOOTSTRAP_UNITS:
                            tag = f"blk:{block_mode}:{cand}"
                            rng = _rng_for_key(seed_val, "group", state, grp, tag)
                            dist = _bootstrap_ratio_distribution(
                                b_nums, b_dens, n_resamples=resamples_val, rng=rng
                            )
                            lo, hi = _percentile_ci(
                                dist, alpha=level, clip_low=0.0, clip_high=1.0
                            )
                            b_unavail = None
                        else:
                            lo, hi = None, None
                            b_unavail = (
                                "no_eligible_data"
                                if b_cnt == 0
                                else "insufficient_independent_support"
                            )
                        block_sens.append(
                            {
                                "block_size": b_sz,
                                "block_duration": b_dur,
                                "block_count": b_cnt,
                                "ci_low": lo,
                                "ci_high": hi,
                                "width": float(hi - lo)
                                if (lo is not None and hi is not None)
                                else None,
                                "unavailable_reason": b_unavail,
                            }
                        )
                        if cand == primary_block_param:
                            primary_b_count = b_cnt
                            if lo is not None and hi is not None:
                                primary_ci = (lo, hi)
                            else:
                                primary_unavail = b_unavail
                    if primary_ci is not None:
                        if primary_b_count < 10:
                            global_warnings.append(
                                "small_independent_unit_count_discrete_bootstrap"
                            )
                        interval_obj = {
                            "low": primary_ci[0],
                            "high": primary_ci[1],
                            "coverage": float(1.0 - level),
                            "alpha": float(level),
                            "method": "block_bootstrap",
                            "scope": scope_label,
                            "independent_unit": "block",
                            "unit_count": primary_b_count,
                            "n_resamples": resamples_val,
                            "seed": seed_val,
                            "bit_generator": "PCG64",
                            "block_size": int(primary_block_param)
                            if block_mode == "size"
                            else None,
                            "block_duration": float(primary_block_param)
                            if block_mode == "duration"
                            else None,
                            "assumptions": [
                                "contiguous_blocks_bounded_by_segment_and_replica",
                                "approximate_independence_between_blocks",
                            ],
                            "unavailable_reason": None,
                        }
                    else:
                        interval_obj = _empty_interval(
                            alpha=level,
                            scope=scope_label,
                            independent_unit="block",
                            unit_count=primary_b_count,
                            unavailable_reason=primary_unavail
                            or "insufficient_independent_support",
                            assumptions=[
                                "contiguous_blocks_bounded_by_segment_and_replica"
                            ],
                            extra={
                                "block_size": int(primary_block_param)
                                if block_mode == "size"
                                else None,
                                "block_duration": float(primary_block_param)
                                if block_mode == "duration"
                                else None,
                            },
                        )
                else:
                    # Replica bootstrap
                    valid_reps = [
                        r for r in time_diag["per_replica"] if r["fraction"] is not None
                    ]
                    n_reps = len(valid_reps)
                    if n_reps >= MIN_BOOTSTRAP_UNITS:
                        if (
                            replica_aggregation == "equal_replica"
                            or not ts_info["has_time_basis"]
                        ):
                            r_nums = np.asarray(
                                [float(r["fraction"]) for r in valid_reps],
                                dtype=np.float64,
                            )
                            r_dens = np.ones(n_reps, dtype=np.float64)
                        else:
                            r_nums = np.asarray(
                                [float(r["positive_duration"]) for r in valid_reps],
                                dtype=np.float64,
                            )
                            r_dens = np.asarray(
                                [float(r["eligible_duration"]) for r in valid_reps],
                                dtype=np.float64,
                            )
                        rng = _rng_for_key(
                            seed_val, "group", state, grp, f"rep:{replica_aggregation}"
                        )
                        dist = _bootstrap_ratio_distribution(
                            r_nums, r_dens, n_resamples=resamples_val, rng=rng
                        )
                        lo, hi = _percentile_ci(
                            dist, alpha=level, clip_low=0.0, clip_high=1.0
                        )
                        if n_reps < 10:
                            global_warnings.append(
                                "small_independent_unit_count_discrete_bootstrap"
                            )
                        interval_obj = {
                            "low": lo,
                            "high": hi,
                            "coverage": float(1.0 - level),
                            "alpha": float(level),
                            "method": "replica_bootstrap",
                            "scope": scope_label,
                            "independent_unit": "replica",
                            "unit_count": n_reps,
                            "n_resamples": resamples_val,
                            "seed": seed_val,
                            "bit_generator": "PCG64",
                            "block_size": None,
                            "block_duration": None,
                            "assumptions": [
                                "independent_replicas",
                                f"replica_aggregation={replica_aggregation}",
                            ],
                            "unavailable_reason": None,
                        }
                    else:
                        interval_obj = _empty_interval(
                            alpha=level,
                            scope=scope_label,
                            independent_unit="replica",
                            unit_count=n_reps,
                            unavailable_reason=(
                                "no_eligible_data"
                                if n_reps == 0
                                else "insufficient_independent_support"
                            ),
                            assumptions=["independent_replicas_required_for_bootstrap"],
                        )
            elif sampling_basis == "unknown" or unit_of_independence == "unknown":
                primary_frac = frame_frac
                if primary_frac is None:
                    unavail_reason = "no_eligible_data"
                interval_obj = _empty_interval(
                    alpha=level,
                    scope=scope_label,
                    independent_unit=unit_of_independence,
                    unit_count=None,
                    unavailable_reason="unknown_dependence",
                    assumptions=[
                        "unknown_dependence_permits_descriptive_composition_only"
                    ],
                )
            elif sampling_basis == "independent":
                primary_frac = frame_frac
                if primary_frac is None:
                    unavail_reason = "no_eligible_data"
                if interval_method == "none":
                    interval_obj = _empty_interval(
                        alpha=level,
                        scope=scope_label,
                        independent_unit=unit_of_independence,
                        unit_count=indep_unit_count,
                        unavailable_reason="interval_disabled_by_request",
                        assumptions=["independent_descriptive_only"],
                    )
                elif st_elig_count == 0:
                    interval_obj = _empty_interval(
                        alpha=level,
                        scope=scope_label,
                        independent_unit=unit_of_independence,
                        unit_count=0,
                        unavailable_reason="no_eligible_data",
                        assumptions=["independent_binomial_trials"],
                    )
                elif has_duplicate_unit_members:
                    interval_obj = _empty_interval(
                        alpha=level,
                        scope=scope_label,
                        independent_unit=unit_of_independence,
                        unit_count=len(unit_frac_map),
                        unavailable_reason="duplicate_members_within_independent_unit",
                        assumptions=[
                            "duplicate_parent_members_do_not_create_independent_units",
                            "no_independent_frame_fallback",
                        ],
                    )
                elif interval_method in {"auto", "wilson", "newcombe_wilson"}:
                    lo, hi = wilson_score_interval(
                        pos_count, st_elig_count, alpha=level
                    )
                    w_assumptions = [
                        "independent_identically_distributed_bernoulli_units",
                        f"independent_unit={unit_of_independence}",
                    ]
                    if scope_label == "marginal":
                        w_assumptions.append(
                            "marginal_two_sided_wilson_interval_not_simultaneous_multinomial"
                        )
                    interval_obj = {
                        "low": lo,
                        "high": hi,
                        "coverage": float(1.0 - level),
                        "alpha": float(level),
                        "method": "wilson",
                        "scope": scope_label,
                        "independent_unit": unit_of_independence,
                        "unit_count": st_elig_count,
                        "n_resamples": None,
                        "seed": None,
                        "bit_generator": None,
                        "block_size": None,
                        "block_duration": None,
                        "assumptions": w_assumptions,
                        "unavailable_reason": None,
                    }
                else:
                    interval_obj = _empty_interval(
                        alpha=level,
                        scope=scope_label,
                        independent_unit=unit_of_independence,
                        unit_count=indep_unit_count,
                        unavailable_reason=f"interval_method_incompatible:{interval_method}",
                        assumptions=["independent_binomial_trials"],
                    )
            else:  # nested or paired
                primary_frac = equal_unit_frac
                if primary_frac is None:
                    unavail_reason = "no_eligible_data"
                n_units = len(unit_frac_map)
                chosen_method = (
                    "paired_unit_bootstrap"
                    if sampling_basis == "paired"
                    else "nested_unit_bootstrap"
                )
                if interval_method == "none":
                    interval_obj = _empty_interval(
                        alpha=level,
                        scope=scope_label,
                        independent_unit=unit_of_independence,
                        unit_count=n_units,
                        unavailable_reason="interval_disabled_by_request",
                        assumptions=[f"{sampling_basis}_unit_level_estimation"],
                    )
                elif interval_method in {"wilson", "newcombe_wilson"}:
                    interval_obj = _empty_interval(
                        alpha=level,
                        scope=scope_label,
                        independent_unit=unit_of_independence,
                        unit_count=n_units,
                        unavailable_reason=f"independent_binomial_interval_inapplicable_for_{sampling_basis}",
                        assumptions=["no_independent_frame_fallback"],
                    )
                elif n_units >= MIN_BOOTSTRAP_UNITS:
                    sorted_uids = sorted(unit_frac_map)
                    u_nums = np.asarray(
                        [unit_frac_map[u] for u in sorted_uids], dtype=np.float64
                    )
                    u_dens = np.ones(n_units, dtype=np.float64)
                    rng = _rng_for_key(seed_val, "group", state, grp, chosen_method)
                    dist = _bootstrap_ratio_distribution(
                        u_nums, u_dens, n_resamples=resamples_val, rng=rng
                    )
                    lo, hi = _percentile_ci(
                        dist, alpha=level, clip_low=0.0, clip_high=1.0
                    )
                    if n_units < 10:
                        global_warnings.append(
                            "small_independent_unit_count_discrete_bootstrap"
                        )
                    interval_obj = {
                        "low": lo,
                        "high": hi,
                        "coverage": float(1.0 - level),
                        "alpha": float(level),
                        "method": chosen_method,
                        "scope": scope_label,
                        "independent_unit": unit_of_independence,
                        "unit_count": n_units,
                        "n_resamples": resamples_val,
                        "seed": seed_val,
                        "bit_generator": "PCG64",
                        "block_size": None,
                        "block_duration": None,
                        "assumptions": [
                            f"independent_{unit_of_independence}_resampling",
                            "whole_unit_cluster_bootstrap",
                        ],
                        "unavailable_reason": None,
                    }
                else:
                    interval_obj = _empty_interval(
                        alpha=level,
                        scope=scope_label,
                        independent_unit=unit_of_independence,
                        unit_count=n_units,
                        unavailable_reason=(
                            "no_eligible_data"
                            if n_units == 0
                            else "insufficient_independent_support"
                        ),
                        assumptions=[f"independent_{unit_of_independence}_resampling"],
                    )

            state_entry = {
                "state": state,
                "positive_count": pos_count,
                "negative_count": neg_count,
                "eligible_count": st_elig_count,
                "excluded_count": st_excl_count,
                "numerator_mass": num_mass,
                "denominator_mass": den_mass,
                "fraction": primary_frac,
                "unavailable_reason": unavail_reason,
                "is_measured_zero": bool(
                    primary_frac is not None and primary_frac == 0.0
                ),
                "frame_fraction": frame_frac,
                "equal_replica_fraction": equal_rep_frac,
                "pooled_time_fraction": pooled_time_frac,
                "equal_unit_fraction": equal_unit_frac,
                "pooled_observation_fraction": pooled_obs_frac,
                "interval": interval_obj,
                "time_diagnostics": time_diag,
                "block_sensitivity": block_sens,
            }
            state_entries.append(state_entry)
            state_internal[state] = {
                "entry": state_entry,
                "pos_count": pos_count,
                "elig_count": st_elig_count,
                "unit_frac_map": unit_frac_map,
                "unit_counts_map": unit_counts_map,
                "time_diag": time_diag,
            }

        # Exclusive fraction sum before rounding & overlapping sum
        exclusive_sum: float | None = None
        if event_mode == "exclusive" and state_entries:
            fracs = [s["fraction"] for s in state_entries]
            if all(f is not None for f in fracs):
                exclusive_sum = float(sum(float(f) for f in fracs))  # type: ignore[arg-type]
        if overlapping_summary is not None:
            valid_ov = [
                float(s["fraction"]) for s in state_entries if s["fraction"] is not None
            ]
            overlapping_summary["sum_of_event_fractions"] = (
                float(sum(valid_ov)) if valid_ov else None
            )

        # Per-unit evidence summary (always bounded for scale, complete for small/inadequate support)
        per_unit_evidence: list[dict[str, Any]] = []
        per_unit_total = 0
        per_unit_truncated = False
        if sampling_basis == "time_series" and state_entries:
            first_td = state_entries[0]["time_diagnostics"]
            assert first_td is not None
            per_unit_total = len(first_td["per_replica"])
            for rep_idx, rep_row in enumerate(first_td["per_replica"]):
                if rep_idx >= MAX_PER_UNIT_EVIDENCE_ITEMS:
                    per_unit_truncated = True
                    break
                rep_id = str(rep_row["replica_id"])
                per_unit_evidence.append(
                    {
                        "unit_id": rep_id,
                        "unit_kind": "replica",
                        "eligible_count": rep_row["eligible_frame_count"],
                        "eligible_duration": rep_row["eligible_duration"],
                        "state_fractions": {
                            st: state_internal[st]["time_diag"]["per_replica"][rep_idx][
                                "fraction"
                            ]
                            for st in resolved_categories
                        },
                    }
                )
        elif sampling_basis in {"nested", "paired"} or has_duplicate_unit_members:
            sorted_units = sorted(unit_groups)
            per_unit_total = len(sorted_units)
            for uid in sorted_units[:MAX_PER_UNIT_EVIDENCE_ITEMS]:
                u_rows = unit_groups[uid]
                per_unit_evidence.append(
                    {
                        "unit_id": uid,
                        "unit_kind": unit_of_independence,
                        "eligible_count": len(u_rows),
                        "state_fractions": {
                            st: state_internal[st]["unit_frac_map"].get(uid)
                            for st in resolved_categories
                        },
                    }
                )
            per_unit_truncated = per_unit_total > MAX_PER_UNIT_EVIDENCE_ITEMS

        # Point estimate vs uncertainty support strings (R2.07)
        if sampling_basis == "weighted" and weighting_summary is not None:
            pt_support = (
                f"evaluable_weight={weighting_summary['evaluable_weight']}, "
                f"concentration_count={weighting_summary['concentration_count']}"
                if weighting_summary["weighted_available"]
                else f"weighted_unavailable ({weighting_summary['unavailable_reason']})"
            )
        elif (
            sampling_basis == "time_series"
            and ts_info is not None
            and ts_info["has_time_basis"]
        ):
            pt_support = (
                f"{ts_info['eligible_duration']} {time_unit or 'time_units'} across "
                f"{len({r.replica_id for r in g_elig_rows})} replicas / {ts_info['segment_count']} segments"
            )
        else:
            pt_support = f"{g_eligible} eligible observations"

        first_interval = state_entries[0]["interval"] if state_entries else None
        unc_support = (
            f"{first_interval['unit_count']} {first_interval['independent_unit']} ({first_interval['method']})"
            if first_interval is not None and first_interval["low"] is not None
            else None
        )

        support_obj = {
            "independent_unit": unit_of_independence,
            "independent_unit_count": indep_unit_count,
            "eligible_observation_count": g_eligible,
            "max_observations_per_unit": max_obs_per_unit if g_elig_rows else 0,
            "replica_count": (
                len({r.replica_id for r in g_rows})
                if sampling_basis == "time_series"
                else None
            ),
            "valid_replica_count": (
                state_entries[0]["time_diagnostics"]["valid_replica_count"]
                if sampling_basis == "time_series" and state_entries
                else None
            ),
            "segment_count": ts_info["segment_count"] if ts_info is not None else None,
            "point_estimate_support": pt_support,
            "uncertainty_support": unc_support,
            "per_unit_evidence_total_count": per_unit_total,
            "per_unit_evidence_truncated": per_unit_truncated,
        }

        groups_out.append(
            {
                "group": grp,
                "reconciliation": g_reconciliation,
                "support": support_obj,
                "exclusive_fraction_sum": exclusive_sum,
                "overlapping_summary": overlapping_summary,
                "weighting": weighting_summary,
                "states": state_entries,
                "raw_composition": raw_composition,
                "per_unit_evidence": per_unit_evidence,
            }
        )
        group_internal[grp] = {
            "states": state_internal,
            "has_duplicate_unit_members": has_duplicate_unit_members,
            "ts_info": ts_info,
            "per_unit_evidence": per_unit_evidence,
            "unit_groups": unit_groups,
        }

    # 9. Evaluate contrasts (right minus left, signed differences in [-1, 1]) (R2.10)
    expanded_contrasts: list[tuple[str, str, str, str]] = []
    if contrasts is not None:
        if len(contrasts) > MAX_STATE_OCCUPANCY_CONTRASTS:
            raise ValueError(
                f"contrasts must contain at most {MAX_STATE_OCCUPANCY_CONTRASTS} items"
            )
        group_set = set(resolved_group_order)
        for idx, item in enumerate(contrasts):
            if not isinstance(item, Mapping):
                raise ValueError(f"contrasts[{idx}] must be an object")
            left = item.get("left")
            right = item.get("right")
            if not isinstance(left, str) or left not in group_set:
                raise ValueError(
                    f"contrasts[{idx}].left references unknown group: {left}"
                )
            if not isinstance(right, str) or right not in group_set:
                raise ValueError(
                    f"contrasts[{idx}].right references unknown group: {right}"
                )
            if left == right:
                raise ValueError(
                    f"contrasts[{idx}] left and right groups must be distinct"
                )
            c_state = item.get("state")
            c_label = item.get("label")
            if c_state is not None:
                if not isinstance(c_state, str) or c_state not in category_set:
                    raise ValueError(
                        f"contrasts[{idx}].state references unknown state: {c_state}"
                    )
                target_states = [c_state]
            elif resolved_target is not None:
                target_states = [resolved_target]
            else:
                target_states = list(resolved_categories)
            for st in target_states:
                label_str = (
                    str(c_label)
                    if (
                        isinstance(c_label, str) and c_label and len(target_states) == 1
                    )
                    else (
                        f"{c_label}:{st}"
                        if (isinstance(c_label, str) and c_label)
                        else f"{right} - {left} ({st})"
                    )
                )
                expanded_contrasts.append((left, right, st, label_str))

    family_size = len(expanded_contrasts)
    if fam_cfg is not None:
        fam_adj_method = str(fam_cfg["adjustment"])
        eff_contrast_alpha = (
            level / family_size
            if (fam_adj_method == "bonferroni" and family_size > 1)
            else level
        )
        fam_report: dict[str, Any] | None = {
            "name": fam_cfg["name"],
            "adjustment": fam_adj_method,
            "family_size": family_size,
            "nominal_alpha": float(level),
            "adjusted_alpha": float(eff_contrast_alpha),
            "simultaneous_coverage": float(1.0 - eff_contrast_alpha),
            "is_confirmatory": True,
        }
    else:
        eff_contrast_alpha = level
        fam_report = None

    contrasts_out: list[dict[str, Any]] = []
    for left, right, state, label_str in expanded_contrasts:
        l_grp = group_internal[left]
        r_grp = group_internal[right]
        l_st = l_grp["states"][state]
        r_st = r_grp["states"][state]
        l_entry = l_st["entry"]
        r_entry = r_st["entry"]

        c_left_frac: float | None = l_entry["fraction"]
        c_right_frac: float | None = r_entry["fraction"]
        c_diff: float | None = None
        c_unavail: str | None = None
        c_block_sens: list[dict[str, Any]] | None = None
        c_per_unit: dict[str, Any] | None = None
        c_estimand = f"{sampling_basis}_occupancy_difference"
        c_extra_fields: dict[str, Any] = {}
        c_interval: dict[str, Any]

        if sampling_basis == "paired":
            c_estimand = "paired_unit_occupancy_difference"
            l_map: dict[str, float] = l_st["unit_frac_map"]
            r_map: dict[str, float] = r_st["unit_frac_map"]
            matched_ids = sorted(set(l_map) & set(r_map))
            unmatched_l = sorted(set(l_map) - set(r_map))
            unmatched_r = sorted(set(r_map) - set(l_map))
            m_cnt = len(matched_ids)
            if unmatched_l or unmatched_r:
                global_warnings.append("incomplete_pairs_excluded_from_paired_contrast")
            c_extra_fields = {
                "left_fraction_all_units": c_left_frac,
                "right_fraction_all_units": c_right_frac,
                "matched_pair_count": m_cnt,
                "unmatched_left_unit_count": len(unmatched_l),
                "unmatched_right_unit_count": len(unmatched_r),
            }
            c_per_unit = {
                "matched_pairs": [
                    {
                        "pair_id": pid,
                        "left_fraction": l_map[pid],
                        "right_fraction": r_map[pid],
                        "difference": float(r_map[pid] - l_map[pid]),
                    }
                    for pid in matched_ids[:MAX_PER_UNIT_EVIDENCE_ITEMS]
                ],
                "unmatched_left_ids": unmatched_l[:MAX_PER_UNIT_EVIDENCE_ITEMS],
                "unmatched_right_ids": unmatched_r[:MAX_PER_UNIT_EVIDENCE_ITEMS],
            }
            if m_cnt == 0:
                c_left_frac = None
                c_right_frac = None
                c_diff = None
                c_unavail = "no_matched_pairs"
                c_interval = _empty_interval(
                    alpha=eff_contrast_alpha,
                    nominal_alpha=level,
                    scope="contrast",
                    independent_unit=unit_of_independence,
                    unit_count=0,
                    unavailable_reason="no_matched_pairs",
                    assumptions=["paired_whole_unit_resampling"],
                    extra={
                        "left_unit_count": len(l_map),
                        "right_unit_count": len(r_map),
                        "matched_pair_count": 0,
                        "unmatched_left_unit_count": len(unmatched_l),
                        "unmatched_right_unit_count": len(unmatched_r),
                    },
                )
            else:
                l_vals = np.asarray(
                    [l_map[pid] for pid in matched_ids], dtype=np.float64
                )
                r_vals = np.asarray(
                    [r_map[pid] for pid in matched_ids], dtype=np.float64
                )
                diffs = r_vals - l_vals
                c_left_frac = float(np.mean(l_vals))
                c_right_frac = float(np.mean(r_vals))
                c_diff = float(c_right_frac - c_left_frac)
                if interval_method == "none":
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit=unit_of_independence,
                        unit_count=m_cnt,
                        unavailable_reason="interval_disabled_by_request",
                        assumptions=["paired_whole_unit_resampling"],
                        extra={
                            "left_unit_count": len(l_map),
                            "right_unit_count": len(r_map),
                            "matched_pair_count": m_cnt,
                            "unmatched_left_unit_count": len(unmatched_l),
                            "unmatched_right_unit_count": len(unmatched_r),
                        },
                    )
                elif interval_method in {"wilson", "newcombe_wilson"}:
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit=unit_of_independence,
                        unit_count=m_cnt,
                        unavailable_reason="independent_binomial_interval_inapplicable_for_paired",
                        assumptions=["no_independent_frame_fallback"],
                        extra={
                            "left_unit_count": len(l_map),
                            "right_unit_count": len(r_map),
                            "matched_pair_count": m_cnt,
                            "unmatched_left_unit_count": len(unmatched_l),
                            "unmatched_right_unit_count": len(unmatched_r),
                        },
                    )
                elif m_cnt >= MIN_BOOTSTRAP_UNITS:
                    pair_key = tuple(sorted((left, right)))
                    rng = _rng_for_key(
                        seed_val, "paired", state, pair_key[0], pair_key[1]
                    )
                    # Exact swap-antisymmetric pair-index bootstrap
                    boot = np.empty(resamples_val, dtype=np.float64)
                    batch = max(
                        1, min(resamples_val, _BOOTSTRAP_BATCH_CELLS // max(1, m_cnt))
                    )
                    pos_b = 0
                    while pos_b < resamples_val:
                        end_b = min(resamples_val, pos_b + batch)
                        idx_mat = rng.integers(0, m_cnt, size=(end_b - pos_b, m_cnt))
                        boot[pos_b:end_b] = np.mean(diffs[idx_mat], axis=1)
                        pos_b = end_b
                    lo, hi = _percentile_ci(
                        boot, alpha=eff_contrast_alpha, clip_low=-1.0, clip_high=1.0
                    )
                    if m_cnt < 10:
                        global_warnings.append(
                            "small_independent_unit_count_discrete_bootstrap"
                        )
                    c_interval = {
                        "low": lo,
                        "high": hi,
                        "coverage": float(1.0 - eff_contrast_alpha),
                        "alpha": float(eff_contrast_alpha),
                        "nominal_alpha": float(level),
                        "method": "paired_unit_bootstrap",
                        "scope": "contrast",
                        "independent_unit": unit_of_independence,
                        "unit_count": m_cnt,
                        "left_unit_count": len(l_map),
                        "right_unit_count": len(r_map),
                        "matched_pair_count": m_cnt,
                        "unmatched_left_unit_count": len(unmatched_l),
                        "unmatched_right_unit_count": len(unmatched_r),
                        "n_resamples": resamples_val,
                        "seed": seed_val,
                        "bit_generator": "PCG64",
                        "block_size": None,
                        "block_duration": None,
                        "assumptions": [
                            "independent_matched_pairs",
                            "whole_matched_unit_resampling",
                        ],
                        "unavailable_reason": None,
                    }
                else:
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit=unit_of_independence,
                        unit_count=m_cnt,
                        unavailable_reason="insufficient_independent_support",
                        assumptions=["whole_matched_unit_resampling"],
                        extra={
                            "left_unit_count": len(l_map),
                            "right_unit_count": len(r_map),
                            "matched_pair_count": m_cnt,
                            "unmatched_left_unit_count": len(unmatched_l),
                            "unmatched_right_unit_count": len(unmatched_r),
                        },
                    )
        elif c_left_frac is None or c_right_frac is None:
            c_diff = None
            c_unavail = (
                "left_group_unavailable"
                if c_left_frac is None and c_right_frac is not None
                else (
                    "right_group_unavailable"
                    if c_right_frac is None and c_left_frac is not None
                    else "both_groups_unavailable"
                )
            )
            c_interval = _empty_interval(
                alpha=eff_contrast_alpha,
                nominal_alpha=level,
                scope="contrast",
                independent_unit=unit_of_independence,
                unit_count=None,
                unavailable_reason=c_unavail,
                assumptions=[f"sampling_basis={sampling_basis}"],
                extra={
                    "left_unit_count": None,
                    "right_unit_count": None,
                    "matched_pair_count": None,
                    "unmatched_left_unit_count": None,
                    "unmatched_right_unit_count": None,
                },
            )
        else:
            c_diff = float(c_right_frac - c_left_frac)
            if sampling_basis == "independent":
                c_estimand = "independent_proportion_difference"
                sl = int(l_st["pos_count"])
                nl = int(l_st["elig_count"])
                sr = int(r_st["pos_count"])
                nr = int(r_st["elig_count"])
                dup_any = bool(
                    l_grp["has_duplicate_unit_members"]
                    or r_grp["has_duplicate_unit_members"]
                )
                if interval_method == "none":
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit=unit_of_independence,
                        unit_count=nl + nr,
                        unavailable_reason="interval_disabled_by_request",
                        assumptions=["independent_binomial_groups"],
                        extra={
                            "left_unit_count": nl,
                            "right_unit_count": nr,
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                        },
                    )
                elif unit_of_independence == "unknown":
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit="unknown",
                        unit_count=None,
                        unavailable_reason="unknown_dependence",
                        assumptions=["unknown_dependence_descriptive_only"],
                        extra={
                            "left_unit_count": None,
                            "right_unit_count": None,
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                        },
                    )
                elif dup_any:
                    c_per_unit = {
                        "left_units": l_grp["per_unit_evidence"],
                        "right_units": r_grp["per_unit_evidence"],
                    }
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit=unit_of_independence,
                        unit_count=len(l_grp["unit_groups"])
                        + len(r_grp["unit_groups"]),
                        unavailable_reason="duplicate_members_within_independent_unit",
                        assumptions=[
                            "duplicate_parent_members_do_not_create_independent_units",
                            "no_independent_frame_fallback",
                        ],
                        extra={
                            "left_unit_count": len(l_grp["unit_groups"]),
                            "right_unit_count": len(r_grp["unit_groups"]),
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                        },
                    )
                elif interval_method in {"auto", "wilson", "newcombe_wilson"}:
                    # Reuse Newcombe-Wilson directly without executing any significance test
                    nw_diff, lo, hi = newcombe_wilson_difference_interval(
                        sl, nl, sr, nr, alpha=eff_contrast_alpha
                    )
                    c_diff = nw_diff
                    c_interval = {
                        "low": lo,
                        "high": hi,
                        "coverage": float(1.0 - eff_contrast_alpha),
                        "alpha": float(eff_contrast_alpha),
                        "nominal_alpha": float(level),
                        "method": "newcombe_wilson",
                        "scope": "contrast",
                        "independent_unit": unit_of_independence,
                        "unit_count": nl + nr,
                        "left_unit_count": nl,
                        "right_unit_count": nr,
                        "matched_pair_count": None,
                        "unmatched_left_unit_count": None,
                        "unmatched_right_unit_count": None,
                        "n_resamples": None,
                        "seed": None,
                        "bit_generator": None,
                        "block_size": None,
                        "block_duration": None,
                        "assumptions": [
                            "two_independent_binomial_groups",
                            f"independent_unit={unit_of_independence}",
                            "interval_only_no_significance_test_run",
                        ],
                        "unavailable_reason": None,
                    }
                else:
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit=unit_of_independence,
                        unit_count=nl + nr,
                        unavailable_reason=f"interval_method_incompatible:{interval_method}",
                        assumptions=["two_independent_binomial_groups"],
                        extra={
                            "left_unit_count": nl,
                            "right_unit_count": nr,
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                        },
                    )
            elif sampling_basis == "nested":
                c_estimand = "nested_unit_occupancy_difference"
                l_map = l_st["unit_frac_map"]
                r_map = r_st["unit_frac_map"]
                nl_u = len(l_map)
                nr_u = len(r_map)
                c_per_unit = {
                    "left_units": l_grp["per_unit_evidence"],
                    "right_units": r_grp["per_unit_evidence"],
                }
                if interval_method == "none":
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit=unit_of_independence,
                        unit_count=nl_u + nr_u,
                        unavailable_reason="interval_disabled_by_request",
                        assumptions=["independent_parent_cluster_resampling"],
                        extra={
                            "left_unit_count": nl_u,
                            "right_unit_count": nr_u,
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                        },
                    )
                elif interval_method in {"wilson", "newcombe_wilson"}:
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit=unit_of_independence,
                        unit_count=nl_u + nr_u,
                        unavailable_reason="independent_binomial_interval_inapplicable_for_nested",
                        assumptions=["no_independent_frame_fallback"],
                        extra={
                            "left_unit_count": nl_u,
                            "right_unit_count": nr_u,
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                        },
                    )
                elif nl_u >= MIN_BOOTSTRAP_UNITS and nr_u >= MIN_BOOTSTRAP_UNITS:
                    l_nums = np.asarray(
                        [l_map[u] for u in sorted(l_map)], dtype=np.float64
                    )
                    r_nums = np.asarray(
                        [r_map[u] for u in sorted(r_map)], dtype=np.float64
                    )
                    l_dist = _bootstrap_ratio_distribution(
                        l_nums,
                        np.ones(nl_u, dtype=np.float64),
                        n_resamples=resamples_val,
                        rng=_rng_for_key(seed_val, "contrast_nested", state, left),
                    )
                    r_dist = _bootstrap_ratio_distribution(
                        r_nums,
                        np.ones(nr_u, dtype=np.float64),
                        n_resamples=resamples_val,
                        rng=_rng_for_key(seed_val, "contrast_nested", state, right),
                    )
                    lo, hi = _percentile_ci(
                        r_dist - l_dist,
                        alpha=eff_contrast_alpha,
                        clip_low=-1.0,
                        clip_high=1.0,
                    )
                    if min(nl_u, nr_u) < 10:
                        global_warnings.append(
                            "small_independent_unit_count_discrete_bootstrap"
                        )
                    c_interval = {
                        "low": lo,
                        "high": hi,
                        "coverage": float(1.0 - eff_contrast_alpha),
                        "alpha": float(eff_contrast_alpha),
                        "nominal_alpha": float(level),
                        "method": "nested_unit_bootstrap",
                        "scope": "contrast",
                        "independent_unit": unit_of_independence,
                        "unit_count": nl_u + nr_u,
                        "left_unit_count": nl_u,
                        "right_unit_count": nr_u,
                        "matched_pair_count": None,
                        "unmatched_left_unit_count": None,
                        "unmatched_right_unit_count": None,
                        "n_resamples": resamples_val,
                        "seed": seed_val,
                        "bit_generator": "PCG64",
                        "block_size": None,
                        "block_duration": None,
                        "assumptions": [
                            "independent_parent_units_across_and_within_groups",
                            "whole_parent_cluster_resampling",
                        ],
                        "unavailable_reason": None,
                    }
                else:
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit=unit_of_independence,
                        unit_count=nl_u + nr_u,
                        unavailable_reason="insufficient_independent_support",
                        assumptions=["whole_parent_cluster_resampling"],
                        extra={
                            "left_unit_count": nl_u,
                            "right_unit_count": nr_u,
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                        },
                    )
            elif sampling_basis == "time_series":
                c_estimand = f"{replica_aggregation}_occupancy_difference"
                l_ts = l_grp["ts_info"]
                r_ts = r_grp["ts_info"]
                l_td = l_st["time_diag"]
                r_td = r_st["time_diag"]
                c_per_unit = {
                    "left_replicas": l_td["per_replica"],
                    "right_replicas": r_td["per_replica"],
                }
                if interval_method == "none":
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit=unit_of_independence,
                        unit_count=None,
                        unavailable_reason="interval_disabled_by_request",
                        assumptions=["time_series_descriptive_only"],
                        extra={
                            "left_unit_count": l_td["valid_replica_count"],
                            "right_unit_count": r_td["valid_replica_count"],
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                        },
                    )
                elif interval_method in {"wilson", "newcombe_wilson"}:
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit=unit_of_independence,
                        unit_count=None,
                        unavailable_reason="independent_binomial_interval_inapplicable_for_time_series",
                        assumptions=["no_independent_frame_fallback"],
                        extra={
                            "left_unit_count": l_td["valid_replica_count"],
                            "right_unit_count": r_td["valid_replica_count"],
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                        },
                    )
                elif unit_of_independence == "unknown":
                    c_interval = _empty_interval(
                        alpha=eff_contrast_alpha,
                        nominal_alpha=level,
                        scope="contrast",
                        independent_unit="unknown",
                        unit_count=None,
                        unavailable_reason="unknown_dependence",
                        assumptions=["unknown_dependence_descriptive_only"],
                        extra={
                            "left_unit_count": None,
                            "right_unit_count": None,
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                        },
                    )
                elif use_block_bootstrap:
                    assert block_mode is not None and primary_block_param is not None
                    c_block_sens = []
                    primary_c_ci: tuple[float, float] | None = None
                    primary_l_cnt = 0
                    primary_r_cnt = 0
                    primary_c_unavail: str | None = None
                    for cand in block_candidates:
                        b_dur = float(cand) if block_mode == "duration" else None
                        b_sz = int(cand) if block_mode == "size" else None
                        l_nums, l_dens = _build_contiguous_blocks(
                            l_ts["subruns"],
                            state=state,
                            event_mode=event_mode,
                            has_time_basis=bool(l_ts["has_time_basis"]),
                            block_duration=b_dur,
                            block_size=b_sz,
                            replica_aggregation=replica_aggregation,
                        )
                        r_nums, r_dens = _build_contiguous_blocks(
                            r_ts["subruns"],
                            state=state,
                            event_mode=event_mode,
                            has_time_basis=bool(r_ts["has_time_basis"]),
                            block_duration=b_dur,
                            block_size=b_sz,
                            replica_aggregation=replica_aggregation,
                        )
                        lc = int(l_nums.size)
                        rc = int(r_nums.size)
                        if lc >= MIN_BOOTSTRAP_UNITS and rc >= MIN_BOOTSTRAP_UNITS:
                            tag = f"cblk:{block_mode}:{cand}"
                            l_dist = _bootstrap_ratio_distribution(
                                l_nums,
                                l_dens,
                                n_resamples=resamples_val,
                                rng=_rng_for_key(seed_val, tag, state, left),
                            )
                            r_dist = _bootstrap_ratio_distribution(
                                r_nums,
                                r_dens,
                                n_resamples=resamples_val,
                                rng=_rng_for_key(seed_val, tag, state, right),
                            )
                            lo, hi = _percentile_ci(
                                r_dist - l_dist,
                                alpha=eff_contrast_alpha,
                                clip_low=-1.0,
                                clip_high=1.0,
                            )
                            b_unavail = None
                        else:
                            lo, hi = None, None
                            b_unavail = "insufficient_independent_support"
                        c_block_sens.append(
                            {
                                "block_size": b_sz,
                                "block_duration": b_dur,
                                "left_block_count": lc,
                                "right_block_count": rc,
                                "ci_low": lo,
                                "ci_high": hi,
                                "width": float(hi - lo)
                                if (lo is not None and hi is not None)
                                else None,
                                "unavailable_reason": b_unavail,
                            }
                        )
                        if cand == primary_block_param:
                            primary_l_cnt = lc
                            primary_r_cnt = rc
                            if lo is not None and hi is not None:
                                primary_c_ci = (lo, hi)
                            else:
                                primary_c_unavail = b_unavail
                    if primary_c_ci is not None:
                        c_interval = {
                            "low": primary_c_ci[0],
                            "high": primary_c_ci[1],
                            "coverage": float(1.0 - eff_contrast_alpha),
                            "alpha": float(eff_contrast_alpha),
                            "nominal_alpha": float(level),
                            "method": "block_bootstrap",
                            "scope": "contrast",
                            "independent_unit": "block",
                            "unit_count": primary_l_cnt + primary_r_cnt,
                            "left_unit_count": primary_l_cnt,
                            "right_unit_count": primary_r_cnt,
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                            "n_resamples": resamples_val,
                            "seed": seed_val,
                            "bit_generator": "PCG64",
                            "block_size": int(primary_block_param)
                            if block_mode == "size"
                            else None,
                            "block_duration": float(primary_block_param)
                            if block_mode == "duration"
                            else None,
                            "assumptions": [
                                "contiguous_blocks_bounded_by_segment_and_replica",
                                "approximate_independence_between_blocks",
                                "independent_groups",
                            ],
                            "unavailable_reason": None,
                        }
                    else:
                        c_interval = _empty_interval(
                            alpha=eff_contrast_alpha,
                            nominal_alpha=level,
                            scope="contrast",
                            independent_unit="block",
                            unit_count=primary_l_cnt + primary_r_cnt,
                            unavailable_reason=primary_c_unavail
                            or "insufficient_independent_support",
                            assumptions=[
                                "contiguous_blocks_bounded_by_segment_and_replica"
                            ],
                            extra={
                                "left_unit_count": primary_l_cnt,
                                "right_unit_count": primary_r_cnt,
                                "matched_pair_count": None,
                                "unmatched_left_unit_count": None,
                                "unmatched_right_unit_count": None,
                                "block_size": int(primary_block_param)
                                if block_mode == "size"
                                else None,
                                "block_duration": float(primary_block_param)
                                if block_mode == "duration"
                                else None,
                            },
                        )
                else:
                    # Replica bootstrap contrast
                    l_reps = [
                        r for r in l_td["per_replica"] if r["fraction"] is not None
                    ]
                    r_reps = [
                        r for r in r_td["per_replica"] if r["fraction"] is not None
                    ]
                    nl_r = len(l_reps)
                    nr_r = len(r_reps)
                    if nl_r >= MIN_BOOTSTRAP_UNITS and nr_r >= MIN_BOOTSTRAP_UNITS:
                        if (
                            replica_aggregation == "equal_replica"
                            or not l_ts["has_time_basis"]
                        ):
                            l_nums = np.asarray(
                                [float(r["fraction"]) for r in l_reps], dtype=np.float64
                            )
                            l_dens = np.ones(nl_r, dtype=np.float64)
                            r_nums = np.asarray(
                                [float(r["fraction"]) for r in r_reps], dtype=np.float64
                            )
                            r_dens = np.ones(nr_r, dtype=np.float64)
                        else:
                            l_nums = np.asarray(
                                [float(r["positive_duration"]) for r in l_reps],
                                dtype=np.float64,
                            )
                            l_dens = np.asarray(
                                [float(r["eligible_duration"]) for r in l_reps],
                                dtype=np.float64,
                            )
                            r_nums = np.asarray(
                                [float(r["positive_duration"]) for r in r_reps],
                                dtype=np.float64,
                            )
                            r_dens = np.asarray(
                                [float(r["eligible_duration"]) for r in r_reps],
                                dtype=np.float64,
                            )
                        l_dist = _bootstrap_ratio_distribution(
                            l_nums,
                            l_dens,
                            n_resamples=resamples_val,
                            rng=_rng_for_key(
                                seed_val, f"crep:{replica_aggregation}", state, left
                            ),
                        )
                        r_dist = _bootstrap_ratio_distribution(
                            r_nums,
                            r_dens,
                            n_resamples=resamples_val,
                            rng=_rng_for_key(
                                seed_val, f"crep:{replica_aggregation}", state, right
                            ),
                        )
                        lo, hi = _percentile_ci(
                            r_dist - l_dist,
                            alpha=eff_contrast_alpha,
                            clip_low=-1.0,
                            clip_high=1.0,
                        )
                        c_interval = {
                            "low": lo,
                            "high": hi,
                            "coverage": float(1.0 - eff_contrast_alpha),
                            "alpha": float(eff_contrast_alpha),
                            "nominal_alpha": float(level),
                            "method": "replica_bootstrap",
                            "scope": "contrast",
                            "independent_unit": "replica",
                            "unit_count": nl_r + nr_r,
                            "left_unit_count": nl_r,
                            "right_unit_count": nr_r,
                            "matched_pair_count": None,
                            "unmatched_left_unit_count": None,
                            "unmatched_right_unit_count": None,
                            "n_resamples": resamples_val,
                            "seed": seed_val,
                            "bit_generator": "PCG64",
                            "block_size": None,
                            "block_duration": None,
                            "assumptions": [
                                "independent_replicas_within_and_across_groups",
                                f"replica_aggregation={replica_aggregation}",
                            ],
                            "unavailable_reason": None,
                        }
                    else:
                        c_interval = _empty_interval(
                            alpha=eff_contrast_alpha,
                            nominal_alpha=level,
                            scope="contrast",
                            independent_unit="replica",
                            unit_count=nl_r + nr_r,
                            unavailable_reason="insufficient_independent_support",
                            assumptions=["independent_replicas_required_for_bootstrap"],
                            extra={
                                "left_unit_count": nl_r,
                                "right_unit_count": nr_r,
                                "matched_pair_count": None,
                                "unmatched_left_unit_count": None,
                                "unmatched_right_unit_count": None,
                            },
                        )
            elif sampling_basis == "weighted":
                c_estimand = "weighted_occupancy_difference"
                c_interval = _empty_interval(
                    alpha=eff_contrast_alpha,
                    nominal_alpha=level,
                    scope="contrast",
                    independent_unit=unit_of_independence,
                    unit_count=None,
                    unavailable_reason="weighted_effective_count_not_independent_interval",
                    assumptions=[
                        "externally_weighted_occupancy",
                        "concentration_count_is_not_independent_sample_size",
                    ],
                    extra={
                        "left_unit_count": None,
                        "right_unit_count": None,
                        "matched_pair_count": None,
                        "unmatched_left_unit_count": None,
                        "unmatched_right_unit_count": None,
                    },
                )
            else:  # unknown
                c_estimand = "descriptive_occupancy_difference"
                c_interval = _empty_interval(
                    alpha=eff_contrast_alpha,
                    nominal_alpha=level,
                    scope="contrast",
                    independent_unit=unit_of_independence,
                    unit_count=None,
                    unavailable_reason="unknown_dependence",
                    assumptions=["unknown_dependence_descriptive_only"],
                    extra={
                        "left_unit_count": None,
                        "right_unit_count": None,
                        "matched_pair_count": None,
                        "unmatched_left_unit_count": None,
                        "unmatched_right_unit_count": None,
                    },
                )

        contrasts_out.append(
            {
                "label": label_str,
                "state": state,
                "left_group": left,
                "right_group": right,
                "direction": "right_minus_left",
                "estimand": c_estimand,
                "left_fraction": c_left_frac,
                "right_fraction": c_right_frac,
                "difference": c_diff,
                "unavailable_reason": c_unavail,
                "interval": c_interval,
                "confirmatory_family": fam_report,
                "block_sensitivity": c_block_sens,
                "per_unit_evidence": c_per_unit,
                **c_extra_fields,
            }
        )

    # 10. Overall reconciliation & diagnostics
    selected_unique_count = len(unique_rows)
    overall_excluded_count = sum(overall_excl_by_reason.values())
    overall_eligible_count = selected_unique_count - overall_excluded_count
    overall_reconciliation = {
        "requested_count": requested_count,
        "returned_count": n_returned,
        "duplicate_observation_count": duplicate_obs_count,
        "selected_unique_count": selected_unique_count,
        "eligible_count": overall_eligible_count,
        "excluded_count": overall_excluded_count,
        "excluded_by_reason": dict(sorted(overall_excl_by_reason.items())),
        "additional_flag_counts": dict(sorted(overall_flag_counts.items())),
        "eligible_duration": float(overall_elig_dur) if has_any_time_basis else None,
        "excluded_duration": float(overall_excl_dur) if has_any_time_basis else None,
        "excluded_duration_by_reason": {
            k: float(v) for k, v in sorted(overall_excl_dur_by_reason.items())
        },
        "unbridged_gap_duration": (
            float(overall_gap_dur) if has_any_time_basis else None
        ),
        "total_covered_duration": (
            float(overall_elig_dur + overall_excl_dur) if has_any_time_basis else None
        ),
        "gap_count": overall_gap_count,
        "restart_break_count": overall_restart_count,
        "overlapping_interval_count": overall_overlap_count,
    }

    if overall_eligible_count == 0:
        global_diagnostics.append("no_eligible_observations")
    if sampling_basis == "weighted":
        global_diagnostics.append("concentration_count_distinct_from_temporal_ess")
    if fam_report is not None:
        global_diagnostics.append(
            f"confirmatory_family={fam_report['name']}:{fam_report['adjustment']}"
        )

    return StateOccupancyResult(
        sampling_basis=sampling_basis,
        event_mode=event_mode,
        unit_of_independence=unit_of_independence,
        target_state=resolved_target,
        categories=resolved_categories,
        unknown_labels=unknown_list,
        replica_aggregation=replica_aggregation,
        interval_method_requested=interval_method,
        alpha=float(level),
        coverage=float(1.0 - level),
        n_resamples=resamples_val,
        seed=seed_val,
        time_unit=time_unit,
        weight_source=weight_source,
        weight_normalization=weight_normalization,
        missing_weight_policy=missing_weight_policy,
        confirmatory_family=fam_report,
        requested_count=requested_count,
        returned_count=n_returned,
        duplicate_observation_count=duplicate_obs_count,
        selected_unique_count=selected_unique_count,
        eligible_count=overall_eligible_count,
        excluded_count=overall_excluded_count,
        group_count=len(groups_out),
        contrast_count=len(contrasts_out),
        reconciliation=overall_reconciliation,
        group_order=resolved_group_order,
        groups=groups_out,
        contrasts=contrasts_out,
        diagnostics=list(dict.fromkeys(global_diagnostics)),
        warnings=list(dict.fromkeys(global_warnings)),
        assumptions=global_assumptions,
    )


__all__ = [
    "MAX_PER_UNIT_EVIDENCE_ITEMS",
    "MAX_STATE_OCCUPANCY_CATEGORIES",
    "MAX_STATE_OCCUPANCY_CONTRASTS",
    "MAX_STATE_OCCUPANCY_GROUPS",
    "MAX_STATE_OCCUPANCY_INLINE_ROWS",
    "MAX_STATE_OCCUPANCY_RESAMPLES",
    "MIN_BOOTSTRAP_UNITS",
    "MIN_STATE_OCCUPANCY_RESAMPLES",
    "StateOccupancyResult",
    "state_occupancy",
]
