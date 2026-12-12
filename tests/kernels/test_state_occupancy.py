"""Analytical oracle, contract, and durable execution tests for descriptive.state_occupancy (R2.07-R2.12)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import numpy as np
import pyarrow as pa
import pytest
from scipy import stats

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.execution import TOOL_CONTRACTS, execute_tool
from bms_stats_toolkit.tools.descriptive.state_occupancy import state_occupancy
from bms_stats_toolkit.tools.timeseries.convergence import convergence_diagnostics


def _oracle_wilson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    z = float(stats.norm.ppf(1.0 - alpha / 2.0))
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n) / denom
    return max(0.0, center - half), min(1.0, center + half)


def _oracle_newcombe_wilson(
    sl: int, nl: int, sr: int, nr: int, alpha: float = 0.05
) -> tuple[float, float, float]:
    pl = sl / nl
    pr = sr / nr
    diff = pr - pl
    ll, ul = _oracle_wilson(sl, nl, alpha)
    lr, ur = _oracle_wilson(sr, nr, alpha)
    lo = max(-1.0, diff - math.sqrt((pr - lr) ** 2 + (ul - pl) ** 2))
    hi = min(1.0, diff + math.sqrt((ur - pr) ** 2 + (pl - ll) ** 2))
    return diff, lo, hi


def _state_by_name(group_payload: dict[str, Any], name: str) -> dict[str, Any]:
    for item in group_payload["states"]:
        if item["state"] == name:
            return item
    raise KeyError(name)


def _client(tmp_path: Path) -> TestClient:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    return TestClient(create_app(settings=settings))


# ---------------------------------------------------------------------------
# R2.07: Denominator and exclusion reconciliation
# ---------------------------------------------------------------------------


def test_r207_reconciliation_exclusive_sum_flags_and_deduplication() -> None:
    res = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "exclusive",
            "unit_of_independence": "observation",
            "requested_count": 10,
            "observation_ids": ["o1", "o1", "o2", "o3", "o4", "o5", "o6", "o7"],
            "states": ["A", "A", "B", "A", "Unknown", None, "B", "C"],
            "categories": ["A", "B", "C"],
            "exclusion_reasons": [
                None,
                None,
                None,
                None,
                None,
                None,
                "qc_failed",
                None,
            ],
            "additional_flags": [
                ["low_plddt", "altloc"],
                ["low_plddt"],
                ["low_plddt"],
                None,
                ["altloc"],
                [],
                ["low_plddt"],
                None,
            ],
        },
    )
    rec = res["reconciliation"]
    assert rec["requested_count"] == 10
    assert rec["returned_count"] == 8
    assert rec["duplicate_observation_count"] == 1
    assert rec["selected_unique_count"] == 7
    assert rec["eligible_count"] == 4
    assert rec["excluded_count"] == 3
    assert rec["selected_unique_count"] == rec["eligible_count"] + rec["excluded_count"]
    assert rec["excluded_by_reason"] == {
        "missing_state": 1,
        "qc_failed": 1,
        "unknown_state": 1,
    }
    assert sum(rec["excluded_by_reason"].values()) == rec["excluded_count"]
    # Additional flags recorded without double-counting rows in excluded_count
    assert rec["additional_flag_counts"] == {"altloc": 2, "low_plddt": 3}

    grp = res["groups"][0]
    assert grp["exclusive_fraction_sum"] == pytest.approx(1.0, abs=1e-12)
    for st in grp["states"]:
        assert st["positive_count"] + st["negative_count"] == st["eligible_count"]
    assert _state_by_name(grp, "A")["fraction"] == pytest.approx(0.5)
    assert _state_by_name(grp, "B")["fraction"] == pytest.approx(0.25)
    assert _state_by_name(grp, "C")["fraction"] == pytest.approx(0.25)


def test_r207_no_eligible_data_vs_measured_zero_and_nonfinite_values() -> None:
    # No eligible data -> null with explicit reason (never 0.0)
    no_data = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "binary",
            "unit_of_independence": "observation",
            "states": ["Unknown", None],
            "target_state": "A",
        },
    )
    st_none = no_data["groups"][0]["states"][0]
    assert st_none["fraction"] is None
    assert st_none["unavailable_reason"] == "no_eligible_data"
    assert st_none["is_measured_zero"] is False

    # Measured zero -> 0.0, unavailable_reason is None, is_measured_zero is True
    zero_ev = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "binary",
            "unit_of_independence": "observation",
            "states": ["B", "B", "B", "B", "B"],
            "target_state": "A",
        },
    )
    st_zero = zero_ev["groups"][0]["states"][0]
    assert st_zero["fraction"] == 0.0
    assert st_zero["unavailable_reason"] is None
    assert st_zero["is_measured_zero"] is True
    assert st_zero["positive_count"] == 0
    assert st_zero["negative_count"] == 5

    # Nonfinite value in direct Python call + explicit nonfinite exclusion over wire
    direct = state_occupancy(
        sampling_basis="independent",
        event_mode="binary",
        unit_of_independence="observation",
        states=["A", "A", "B", "A"],
        values=[1.2, float("nan"), float("inf"), 3.4],
        target_state="A",
    )
    assert direct.reconciliation["selected_unique_count"] == 4
    assert direct.reconciliation["eligible_count"] == 2
    assert direct.reconciliation["excluded_by_reason"] == {"nonfinite_value": 2}
    assert direct.groups[0]["states"][0]["fraction"] == pytest.approx(1.0)

    wire_nf = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "binary",
            "unit_of_independence": "observation",
            "states": ["A", "A", "B"],
            "exclusion_reasons": [None, "nonfinite_value", None],
            "target_state": "A",
        },
    )
    assert wire_nf["reconciliation"]["excluded_by_reason"] == {"nonfinite_value": 1}
    assert wire_nf["groups"][0]["states"][0]["fraction"] == pytest.approx(0.5)


def test_r207_overlapping_events() -> None:
    res = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "overlapping",
            "unit_of_independence": "observation",
            "event_indicators": {
                "contact_a": [1, 1, 0, 0],
                "helix_b": [1, 0, 1, 0],
            },
        },
    )
    grp = res["groups"][0]
    assert grp["exclusive_fraction_sum"] is None
    ov = grp["overlapping_summary"]
    assert ov["multi_event_observation_count"] == 1
    assert ov["any_event_observation_count"] == 3
    assert ov["zero_event_observation_count"] == 1
    assert ov["sum_of_event_fractions"] == pytest.approx(1.0)
    for st in grp["states"]:
        assert st["positive_count"] == 2
        assert st["negative_count"] == 2
        assert st["positive_count"] + st["negative_count"] == st["eligible_count"]
        assert st["interval"]["scope"] == "marginal"


# ---------------------------------------------------------------------------
# R2.08: Independent observations & Wilson score intervals
# ---------------------------------------------------------------------------


def test_r208_wilson_oracles_complement_and_marginal_label() -> None:
    # 3/5 -> 60.00% [23.07%, 88.24%]
    res_3_5 = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "binary",
            "unit_of_independence": "observation",
            "states": ["A", "A", "A", "B", "B"],
            "target_state": "A",
            "alpha": 0.05,
        },
    )
    st = res_3_5["groups"][0]["states"][0]
    lo_ora, hi_ora = _oracle_wilson(3, 5, 0.05)
    assert st["fraction"] == pytest.approx(0.6, abs=1e-12)
    assert st["interval"]["method"] == "wilson"
    assert st["interval"]["scope"] == "binary"
    assert st["interval"]["low"] == pytest.approx(lo_ora, abs=1e-12)
    assert st["interval"]["high"] == pytest.approx(hi_ora, abs=1e-12)
    assert round(st["interval"]["low"] * 100.0, 2) == 23.07
    assert round(st["interval"]["high"] * 100.0, 2) == 88.24

    # Complement event (2/5) has exact mirrored Wilson limits + marginal label in exclusive mode
    res_exc = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "exclusive",
            "unit_of_independence": "observation",
            "states": ["A", "A", "A", "B", "B"],
            "categories": ["A", "B"],
        },
    )
    st_a = _state_by_name(res_exc["groups"][0], "A")
    st_b = _state_by_name(res_exc["groups"][0], "B")
    assert st_a["interval"]["scope"] == "marginal"
    assert st_b["interval"]["scope"] == "marginal"
    assert st_b["fraction"] == pytest.approx(1.0 - st_a["fraction"], abs=1e-12)
    assert st_b["interval"]["low"] == pytest.approx(
        1.0 - st_a["interval"]["high"], abs=1e-12
    )
    assert st_b["interval"]["high"] == pytest.approx(
        1.0 - st_a["interval"]["low"], abs=1e-12
    )

    # 0/5 -> upper 43.45%
    res_0_5 = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "binary",
            "unit_of_independence": "observation",
            "states": ["B"] * 5,
            "target_state": "A",
        },
    )
    st_0 = res_0_5["groups"][0]["states"][0]
    assert st_0["fraction"] == 0.0
    assert st_0["interval"]["low"] == 0.0
    assert round(st_0["interval"]["high"] * 100.0, 2) == 43.45

    # 5/5 -> lower 56.55%
    res_5_5 = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "binary",
            "unit_of_independence": "observation",
            "states": ["A"] * 5,
            "target_state": "A",
        },
    )
    st_5 = res_5_5["groups"][0]["states"][0]
    assert st_5["fraction"] == 1.0
    assert round(st_5["interval"]["low"] * 100.0, 2) == 56.55
    assert st_5["interval"]["high"] == 1.0


def test_r208_unknown_dependence_and_no_duplicate_parent_inflation() -> None:
    # Unknown dependence -> descriptive only, no independent interval
    unk = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "unknown",
            "event_mode": "binary",
            "unit_of_independence": "unknown",
            "states": ["A", "A", "A", "B", "B"],
            "target_state": "A",
        },
    )
    st_unk = unk["groups"][0]["states"][0]
    assert st_unk["fraction"] == pytest.approx(0.6)
    assert st_unk["interval"]["low"] is None
    assert st_unk["interval"]["high"] is None
    assert st_unk["interval"]["unavailable_reason"] == "unknown_dependence"

    # Duplicate members of one parent MUST NOT create extra independent units or Wilson CI
    dup = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "binary",
            "unit_of_independence": "parent",
            "states": ["A", "A", "A", "A", "B", "B"],
            "unit_ids": ["p1", "p1", "p2", "p3", "p4", "p5"],
            "target_state": "A",
        },
    )
    grp = dup["groups"][0]
    assert grp["support"]["independent_unit_count"] == 5
    assert grp["support"]["eligible_observation_count"] == 6
    st_dup = grp["states"][0]
    assert st_dup["interval"]["low"] is None
    assert st_dup["interval"]["high"] is None
    assert (
        st_dup["interval"]["unavailable_reason"]
        == "duplicate_members_within_independent_unit"
    )


# ---------------------------------------------------------------------------
# R2.09: Time, irregular sampling, boundaries, overlaps, and replication
# ---------------------------------------------------------------------------


def test_r209_irregular_times_unknown_excluded_duration_and_last_timestamp() -> None:
    # A, B, A at 0, 1, 4 -> 2/3 frames vs 1/4 elapsed time
    res = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "time_series",
            "event_mode": "exclusive",
            "unit_of_independence": "replica",
            "states": ["A", "B", "A"],
            "times": [0.0, 1.0, 4.0],
            "categories": ["A", "B"],
            "time_unit": "ns",
        },
    )
    grp = res["groups"][0]
    st_a = _state_by_name(grp, "A")
    st_b = _state_by_name(grp, "B")
    assert st_a["frame_fraction"] == pytest.approx(2.0 / 3.0, abs=1e-12)
    assert st_a["pooled_time_fraction"] == pytest.approx(0.25, abs=1e-12)
    assert st_a["equal_replica_fraction"] == pytest.approx(0.25, abs=1e-12)
    assert st_b["pooled_time_fraction"] == pytest.approx(0.75, abs=1e-12)
    assert grp["exclusive_fraction_sum"] == pytest.approx(1.0, abs=1e-12)
    assert grp["reconciliation"]["eligible_duration"] == pytest.approx(4.0)
    assert grp["reconciliation"]["excluded_duration"] == pytest.approx(0.0)
    assert st_a["time_diagnostics"]["visit_count"] == 2
    assert st_b["time_diagnostics"]["visit_count"] == 1
    # Irregular spacing must NOT compute FFT autocorrelation/ESS
    assert st_a["time_diagnostics"]["is_regularly_spaced"] is False
    assert st_a["time_diagnostics"]["ess_applicable"] is False
    assert st_a["time_diagnostics"]["temporal_ess"] is None
    assert (
        st_a["time_diagnostics"]["ess_unavailable_reason"]
        == "irregular_sampling_intervals"
    )

    # Relabel middle observation Unknown -> 3 time units excluded duration (not A!), separate from excluded frame count (1)
    res_unk = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "time_series",
            "event_mode": "binary",
            "unit_of_independence": "replica",
            "states": ["A", "Unknown", "A"],
            "times": [0.0, 1.0, 4.0],
            "target_state": "A",
        },
    )
    rec = res_unk["groups"][0]["reconciliation"]
    assert rec["selected_unique_count"] == 3
    assert rec["eligible_count"] == 2
    assert rec["excluded_count"] == 1
    assert rec["excluded_by_reason"] == {"unknown_state": 1}
    assert rec["eligible_duration"] == pytest.approx(1.0)
    assert rec["excluded_duration"] == pytest.approx(3.0)
    assert rec["excluded_duration_by_reason"] == {"unknown_state": 3.0}
    assert rec["total_covered_duration"] == pytest.approx(4.0)
    st_a_u = res_unk["groups"][0]["states"][0]
    assert st_a_u["numerator_mass"] == pytest.approx(1.0)
    assert st_a_u["denominator_mass"] == pytest.approx(1.0)
    assert st_a_u["pooled_time_fraction"] == pytest.approx(1.0)


def test_r209_never_bridge_gaps_restarts_segments_replicas_and_exclude_overlaps() -> (
    None
):
    # Gaps, restarts, missing times, and segment/replica boundaries
    res = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "time_series",
            "event_mode": "binary",
            "unit_of_independence": "replica",
            "states": ["A", "A", "B", "B", "A", "A", "B", "B"],
            "times": [0.0, 1.0, 5.0, 6.0, 0.0, 1.0, None, 10.0],
            "segment_ids": ["s1", "s1", "s1", "s1", "s1", "s1", "s2", "s2"],
            "max_time_gap": 2.0,
            "target_state": "A",
        },
    )
    rec = res["groups"][0]["reconciliation"]
    # [0,1)=1 A, gap [1,5)=4 unbridged, [5,6)=1 B, restart 6->0, [0,1)=1 A, missing time breaks s2 -> total eligible=3.0
    assert rec["eligible_duration"] == pytest.approx(3.0)
    assert rec["gap_count"] == 1
    assert rec["unbridged_gap_duration"] == pytest.approx(4.0)
    assert rec["restart_break_count"] == 1
    st_a = res["groups"][0]["states"][0]
    assert st_a["numerator_mass"] == pytest.approx(2.0)
    assert st_a["pooled_time_fraction"] == pytest.approx(2.0 / 3.0)

    # Ambiguous overlapping intervals excluded from time sum while raw observations preserved
    ov = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "time_series",
            "event_mode": "exclusive",
            "unit_of_independence": "replica",
            "states": ["A", "B", "A"],
            "interval_starts": [0.0, 1.0, 4.0],
            "interval_ends": [2.0, 3.0, 5.0],
            "categories": ["A", "B"],
        },
    )
    ov_grp = ov["groups"][0]
    ov_rec = ov_grp["reconciliation"]
    # [0,2) and [1,3) overlap -> both excluded from time sum (2 + 2 = 4), [4,5) = 1.0 eligible for A
    assert ov_rec["eligible_count"] == 3
    assert ov_rec["excluded_count"] == 0
    assert ov_rec["overlapping_interval_count"] == 2
    assert ov_rec["eligible_duration"] == pytest.approx(1.0)
    assert ov_rec["excluded_duration"] == pytest.approx(4.0)
    assert ov_rec["excluded_duration_by_reason"] == {
        "ambiguous_overlapping_interval": 4.0
    }
    assert _state_by_name(ov_grp, "A")["pooled_time_fraction"] == pytest.approx(1.0)
    # Raw composition preserved!
    raw_a = next(r for r in ov_grp["raw_composition"] if r["state"] == "A")
    assert raw_a["positive_count"] == 2
    assert raw_a["eligible_count"] == 3
    assert raw_a["fraction"] == pytest.approx(2.0 / 3.0)

    # Tied timestamps also excluded as ambiguous overlapping interval
    tied = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "time_series",
            "event_mode": "exclusive",
            "unit_of_independence": "replica",
            "states": ["A", "B", "A"],
            "times": [0.0, 0.0, 3.0],
            "categories": ["A", "B"],
        },
    )
    assert tied["groups"][0]["reconciliation"]["excluded_duration_by_reason"] == {
        "ambiguous_overlapping_interval": 3.0
    }
    assert tied["groups"][0]["reconciliation"]["eligible_duration"] == pytest.approx(
        0.0
    )
    assert len(tied["groups"][0]["raw_composition"]) == 2


def test_r209_equal_replica_vs_pooled_time_and_constant_vs_mixing_convergence() -> None:
    # Replica 1: 1/2 (0.50), Replica 2: 3/4 (0.75) -> 62.50% equal-replica vs 66.67% pooled-time
    rep = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "time_series",
            "event_mode": "binary",
            "unit_of_independence": "replica",
            "states": ["A", "B", "A", "B"],
            "durations": [1.0, 1.0, 3.0, 1.0],
            "replica_ids": ["r1", "r1", "r2", "r2"],
            "target_state": "A",
            "replica_aggregation": "equal_replica",
        },
    )
    st = rep["groups"][0]["states"][0]
    assert st["equal_replica_fraction"] == pytest.approx(0.625, abs=1e-12)
    assert st["pooled_time_fraction"] == pytest.approx(4.0 / 6.0, abs=1e-12)
    assert st["fraction"] == pytest.approx(0.625, abs=1e-12)
    assert round(st["equal_replica_fraction"] * 100.0, 2) == 62.50
    assert round(st["pooled_time_fraction"] * 100.0, 2) == 66.67
    assert st["time_diagnostics"]["replica_fraction_sd"] == pytest.approx(
        float(np.std([0.5, 0.75], ddof=1)), abs=1e-12
    )
    # 2 replicas is inadequate for 95% bootstrap -> absent inference + per-replica evidence
    assert st["interval"]["low"] is None
    assert st["interval"]["unavailable_reason"] == "insufficient_independent_support"
    assert len(rep["groups"][0]["per_unit_evidence"]) == 2

    # Constant regular trace NEVER certifies convergence
    const_res = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "time_series",
            "event_mode": "binary",
            "unit_of_independence": "replica",
            "states": ["A"] * 24,
            "times": [float(i) for i in range(24)],
            "target_state": "A",
        },
    )
    td_c = const_res["groups"][0]["states"][0]["time_diagnostics"]
    assert td_c["is_constant_trace"] is True
    assert td_c["convergence_certified"] is False
    assert td_c["ess_applicable"] is False
    assert td_c["temporal_ess"] is None
    assert "constant_trace_does_not_certify_convergence" in const_res["warnings"]

    # Regularly spaced mixing trace reuses convergence_diagnostics
    pattern = ["A", "A", "B", "B"] * 12
    t_grid = [float(i) for i in range(len(pattern))]
    mix_res = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "time_series",
            "event_mode": "binary",
            "unit_of_independence": "replica",
            "states": pattern,
            "times": t_grid,
            "target_state": "A",
        },
    )
    td_m = mix_res["groups"][0]["states"][0]["time_diagnostics"]
    direct_conv = convergence_diagnostics(
        [1.0 if s == "A" else 0.0 for s in pattern], times=t_grid, alpha=0.05
    )
    assert td_m["is_regularly_spaced"] is True
    assert td_m["ess_applicable"] is True
    assert td_m["temporal_ess"] == pytest.approx(
        direct_conv.effective_sample_size, abs=1e-12
    )
    assert td_m["tau_int"] == pytest.approx(direct_conv.tau_int, abs=1e-12)


# ---------------------------------------------------------------------------
# R2.10: Contrasts, swap antisymmetry, paired/nested/block bootstrap
# ---------------------------------------------------------------------------


def test_r210_newcombe_wilson_no_significance_test_and_swap_antisymmetry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbid_fisher(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("fisher_exact must not be called for occupancy intervals")

    monkeypatch.setattr(stats, "fisher_exact", _forbid_fisher)

    base_req = {
        "sampling_basis": "independent",
        "event_mode": "binary",
        "unit_of_independence": "observation",
        "states": ["A"] * 3 + ["B"] * 7 + ["A"] * 8 + ["B"] * 2,
        "groups": ["left"] * 10 + ["right"] * 10,
        "target_state": "A",
        "contrasts": [{"left": "left", "right": "right"}],
        "alpha": 0.05,
    }
    fwd = execute_tool("descriptive.state_occupancy", base_req)
    swapped = execute_tool(
        "descriptive.state_occupancy",
        {**base_req, "contrasts": [{"left": "right", "right": "left"}]},
    )
    c_fwd = fwd["contrasts"][0]
    c_swp = swapped["contrasts"][0]
    ora_diff, ora_lo, ora_hi = _oracle_newcombe_wilson(3, 10, 8, 10, 0.05)
    assert c_fwd["direction"] == "right_minus_left"
    assert c_fwd["difference"] == pytest.approx(ora_diff, abs=1e-12)
    assert c_fwd["interval"]["method"] == "newcombe_wilson"
    assert c_fwd["interval"]["low"] == pytest.approx(ora_lo, abs=1e-12)
    assert c_fwd["interval"]["high"] == pytest.approx(ora_hi, abs=1e-12)
    assert "p_value" not in c_fwd
    assert "p_value" not in c_fwd["interval"]
    # Exact swap antisymmetry: diff -> -diff and [L, U] -> [-U, -L]
    assert c_swp["difference"] == pytest.approx(-c_fwd["difference"], abs=1e-12)
    assert c_swp["interval"]["low"] == pytest.approx(
        -c_fwd["interval"]["high"], abs=1e-12
    )
    assert c_swp["interval"]["high"] == pytest.approx(
        -c_fwd["interval"]["low"], abs=1e-12
    )


def test_r210_paired_identical_incomplete_and_swap_antisymmetry() -> None:
    # Identical paired observations -> diff = 0.0 and exact [0.0, 0.0]
    ident = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "paired",
            "event_mode": "binary",
            "unit_of_independence": "paired_unit",
            "states": ["A", "A", "B", "A", "B", "B"] * 2,
            "groups": ["L"] * 6 + ["R"] * 6,
            "pair_ids": [f"p{i}" for i in range(6)] * 2,
            "target_state": "A",
            "contrasts": [{"left": "L", "right": "R"}],
            "n_resamples": 500,
            "seed": 42,
        },
    )
    c_id = ident["contrasts"][0]
    assert c_id["difference"] == 0.0
    assert c_id["interval"]["method"] == "paired_unit_bootstrap"
    assert c_id["interval"]["low"] == 0.0
    assert c_id["interval"]["high"] == 0.0

    # Incomplete pairs + swap antisymmetry
    inc_req = {
        "sampling_basis": "paired",
        "event_mode": "binary",
        "unit_of_independence": "paired_unit",
        "states": ["B", "B", "A", "B", "A", "B", "A", "A", "A", "B", "A", "A"],
        "groups": ["L"] * 6 + ["R"] * 6,
        "pair_ids": [
            "p1",
            "p2",
            "p3",
            "p4",
            "p5",
            "p_only_L",
            "p1",
            "p2",
            "p3",
            "p4",
            "p5",
            "p_only_R",
        ],
        "target_state": "A",
        "contrasts": [{"left": "L", "right": "R"}],
        "n_resamples": 1000,
        "seed": 7,
    }
    inc_fwd = execute_tool("descriptive.state_occupancy", inc_req)
    inc_swp = execute_tool(
        "descriptive.state_occupancy",
        {**inc_req, "contrasts": [{"left": "R", "right": "L"}]},
    )
    cf = inc_fwd["contrasts"][0]
    cs = inc_swp["contrasts"][0]
    assert cf["matched_pair_count"] == 5
    assert cf["unmatched_left_unit_count"] == 1
    assert cf["unmatched_right_unit_count"] == 1
    assert "incomplete_pairs_excluded_from_paired_contrast" in inc_fwd["warnings"]
    # Matched pairs: L=[0,0,1,0,1] (mean 0.4), R=[1,1,1,0,1] (mean 0.8) -> diff = +0.4
    assert cf["difference"] == pytest.approx(0.4, abs=1e-12)
    assert cs["difference"] == pytest.approx(-0.4, abs=1e-12)
    assert cs["interval"]["low"] == pytest.approx(-cf["interval"]["high"], abs=1e-12)
    assert cs["interval"]["high"] == pytest.approx(-cf["interval"]["low"], abs=1e-12)

    # Inadequate matched pair support (<4) -> absent inference + per-pair evidence, no fallback
    low_sup = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "paired",
            "event_mode": "binary",
            "unit_of_independence": "paired_unit",
            "states": ["A", "B", "A", "A"],
            "groups": ["L", "L", "R", "R"],
            "pair_ids": ["p1", "p2", "p1", "p2"],
            "target_state": "A",
            "contrasts": [{"left": "L", "right": "R"}],
        },
    )
    cl = low_sup["contrasts"][0]
    assert cl["interval"]["low"] is None
    assert cl["interval"]["unavailable_reason"] == "insufficient_independent_support"
    assert len(cl["per_unit_evidence"]["matched_pairs"]) == 2


def test_r210_nested_duplicated_frames_invariant_and_no_frame_fallback() -> None:
    # 5 parents in L, 5 parents in R: duplicating every frame 5x must NOT change nested CI
    l_states = ["A", "B", "B", "A", "B"]
    r_states = ["A", "A", "A", "B", "A"]
    l_units = [f"l{i}" for i in range(5)]
    r_units = [f"r{i}" for i in range(5)]

    req_1x = {
        "sampling_basis": "nested",
        "event_mode": "binary",
        "unit_of_independence": "parent",
        "states": l_states + r_states,
        "groups": ["L"] * 5 + ["R"] * 5,
        "unit_ids": l_units + r_units,
        "target_state": "A",
        "contrasts": [{"left": "L", "right": "R"}],
        "n_resamples": 1000,
        "seed": 123,
    }
    req_5x = {
        **req_1x,
        "states": l_states * 5 + r_states * 5,
        "groups": ["L"] * 25 + ["R"] * 25,
        "unit_ids": l_units * 5 + r_units * 5,
    }
    res_1x = execute_tool("descriptive.state_occupancy", req_1x)
    res_5x = execute_tool("descriptive.state_occupancy", req_5x)
    res_swp = execute_tool(
        "descriptive.state_occupancy",
        {**req_5x, "contrasts": [{"left": "R", "right": "L"}]},
    )
    c1 = res_1x["contrasts"][0]
    c5 = res_5x["contrasts"][0]
    cs = res_swp["contrasts"][0]
    assert c5["interval"]["method"] == "nested_unit_bootstrap"
    assert c5["interval"]["left_unit_count"] == 5
    assert c5["interval"]["right_unit_count"] == 5
    assert c5["difference"] == pytest.approx(c1["difference"], abs=1e-12)
    assert c5["interval"]["low"] == pytest.approx(c1["interval"]["low"], abs=1e-12)
    assert c5["interval"]["high"] == pytest.approx(c1["interval"]["high"], abs=1e-12)
    assert cs["interval"]["low"] == pytest.approx(-c5["interval"]["high"], abs=1e-12)
    assert cs["interval"]["high"] == pytest.approx(-c5["interval"]["low"], abs=1e-12)

    # Requesting independent Wilson on nested data must NOT fall back to frames
    refused = execute_tool(
        "descriptive.state_occupancy",
        {**req_5x, "interval_method": "newcombe_wilson"},
    )
    assert refused["contrasts"][0]["interval"]["low"] is None
    assert (
        refused["contrasts"][0]["interval"]["unavailable_reason"]
        == "independent_binomial_interval_inapplicable_for_nested"
    )


def test_r210_block_bootstrap_disconnected_segments_sensitivity_and_confirmatory_family() -> (
    None
):
    # Two disconnected segments per group, each with 8 frames -> varying block sizes + swap antisymmetry
    l_states = ["A", "A", "B", "B", "B", "B", "A", "B"] + [
        "B",
        "B",
        "A",
        "B",
        "B",
        "A",
        "B",
        "B",
    ]
    r_states = ["A", "A", "A", "B", "A", "A", "A", "B"] + [
        "A",
        "B",
        "A",
        "A",
        "A",
        "A",
        "B",
        "A",
    ]
    l_segs = ["s1"] * 8 + ["s2"] * 8
    r_segs = ["s1"] * 8 + ["s2"] * 8
    l_durs = [1.0] * 16
    r_durs = [1.0] * 16

    req = {
        "sampling_basis": "time_series",
        "event_mode": "binary",
        "unit_of_independence": "block",
        "states": l_states + r_states,
        "groups": ["L"] * 16 + ["R"] * 16,
        "segment_ids": l_segs + r_segs,
        "durations": l_durs + r_durs,
        "target_state": "A",
        "contrasts": [{"left": "L", "right": "R"}],
        "block_duration": 2.0,
        "sensitivity_block_durations": [1.0, 2.0, 4.0, 8.0],
        "n_resamples": 1000,
        "seed": 99,
        "replica_aggregation": "pooled_time",
    }
    res = execute_tool("descriptive.state_occupancy", req)
    swp = execute_tool(
        "descriptive.state_occupancy",
        {**req, "contrasts": [{"left": "R", "right": "L"}]},
    )
    c = res["contrasts"][0]
    cs = swp["contrasts"][0]
    assert c["interval"]["method"] == "block_bootstrap"
    assert c["interval"]["left_unit_count"] == 8
    assert c["interval"]["right_unit_count"] == 8
    assert cs["interval"]["low"] == pytest.approx(-c["interval"]["high"], abs=1e-12)
    assert cs["interval"]["high"] == pytest.approx(-c["interval"]["low"], abs=1e-12)

    sens = {entry["block_duration"]: entry for entry in c["block_sensitivity"]}
    assert set(sens) == {1.0, 2.0, 4.0, 8.0}
    assert sens[1.0]["left_block_count"] == 16
    assert sens[2.0]["left_block_count"] == 8
    assert sens[4.0]["left_block_count"] == 4
    # At block_duration=8.0 across two 8-unit disconnected segments -> 2 blocks (<4) -> unavailable!
    assert sens[8.0]["left_block_count"] == 2
    assert sens[8.0]["ci_low"] is None
    assert sens[8.0]["unavailable_reason"] == "insufficient_independent_support"

    # Confirmatory family with Bonferroni widens CI for 2 contrasts
    fam_req = {
        "sampling_basis": "independent",
        "event_mode": "binary",
        "unit_of_independence": "observation",
        "states": ["A", "B"] * 5 + ["A"] * 8 + ["B"] * 2 + ["A"] * 2 + ["B"] * 8,
        "groups": ["ctrl"] * 10 + ["hi"] * 10 + ["lo"] * 10,
        "target_state": "A",
        "contrasts": [
            {"left": "ctrl", "right": "hi"},
            {"left": "ctrl", "right": "lo"},
        ],
        "confirmatory_family": {"name": "screen", "adjustment": "bonferroni"},
        "alpha": 0.05,
    }
    fam_res = execute_tool("descriptive.state_occupancy", fam_req)
    unadj = execute_tool(
        "descriptive.state_occupancy",
        {k: v for k, v in fam_req.items() if k != "confirmatory_family"},
    )
    c_adj = fam_res["contrasts"][0]
    c_raw = unadj["contrasts"][0]
    assert c_adj["confirmatory_family"]["adjusted_alpha"] == pytest.approx(0.025)
    assert c_adj["interval"]["alpha"] == pytest.approx(0.025)
    assert (c_adj["interval"]["high"] - c_adj["interval"]["low"]) > (
        c_raw["interval"]["high"] - c_raw["interval"]["low"]
    )


# ---------------------------------------------------------------------------
# R2.11: Externally weighted occupancy and concentration count
# ---------------------------------------------------------------------------


def test_r211_weighted_oracle_scale_invariance_and_invalid_weights() -> None:
    # A, B with weights 1, 3 -> A = 25%, concentration_count = 1.6
    # 5e307 gives [5e307, 1.5e308]: finite float64 weights whose raw sum (2e308) overflows float64!
    for scale in (1.0, 7.5, 1e-200, 1e200, 5e307):
        res = execute_tool(
            "descriptive.state_occupancy",
            {
                "sampling_basis": "weighted",
                "event_mode": "exclusive",
                "unit_of_independence": "unknown",
                "states": ["A", "B"],
                "weights": [1.0 * scale, 3.0 * scale],
                "categories": ["A", "B"],
                "weight_source": "mbar_reweighting",
                "weight_normalization": "sum_to_one",
            },
        )
        grp = res["groups"][0]
        assert grp["weighting"]["concentration_count"] == pytest.approx(1.6, rel=1e-12)
        assert _state_by_name(grp, "A")["fraction"] == pytest.approx(0.25, rel=1e-12)
        assert _state_by_name(grp, "B")["fraction"] == pytest.approx(0.75, rel=1e-12)
        assert grp["exclusive_fraction_sum"] == pytest.approx(1.0, abs=1e-12)
        # Never fabricate independent interval from effective count
        st_a = _state_by_name(grp, "A")
        assert st_a["interval"]["low"] is None
        assert (
            st_a["interval"]["unavailable_reason"]
            == "weighted_effective_count_not_independent_interval"
        )
        # Raw composition preserved (50% / 50%)
        raw_a = next(r for r in grp["raw_composition"] if r["state"] == "A")
        assert raw_a["fraction"] == pytest.approx(0.5)

    # Zero total, negative, missing, and nonfinite weights NEVER substitute uniform weights
    for bad_weights, expected_reason in (
        ([0.0, 0.0], "zero_total_weight"),
        ([-1.0, 3.0], "invalid_weights"),
        ([1.0, None], "missing_weights"),
        (None, "missing_weights"),
    ):
        bad_res = execute_tool(
            "descriptive.state_occupancy",
            {
                "sampling_basis": "weighted",
                "event_mode": "exclusive",
                "unit_of_independence": "unknown",
                "states": ["A", "B"],
                "weights": bad_weights,
                "categories": ["A", "B"],
            },
        )
        grp = bad_res["groups"][0]
        assert grp["weighting"]["weighted_available"] is False
        assert grp["weighting"]["unavailable_reason"] == expected_reason
        assert _state_by_name(grp, "A")["fraction"] is None
        # Raw unweighted view still preserved!
        raw_a = next(r for r in grp["raw_composition"] if r["state"] == "A")
        assert raw_a["fraction"] == pytest.approx(0.5)

    # Nonfinite weights in direct Python call (NaN and Inf)
    for bad_nf in ([1.0, float("nan")], [1.0, float("inf")]):
        nf = state_occupancy(
            sampling_basis="weighted",
            event_mode="exclusive",
            unit_of_independence="unknown",
            states=["A", "B"],
            weights=bad_nf,
            categories=["A", "B"],
        )
        assert nf.groups[0]["weighting"]["unavailable_reason"] == "nonfinite_weights"
        assert nf.groups[0]["states"][0]["fraction"] is None
        assert nf.groups[0]["raw_composition"][0]["fraction"] == pytest.approx(0.5)

    # Explicit missing_weight_policy='exclude' excludes missing-weight row while preserving raw view
    excl_w = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "weighted",
            "event_mode": "exclusive",
            "unit_of_independence": "unknown",
            "states": ["A", "B", "A"],
            "weights": [1.0, 3.0, None],
            "categories": ["A", "B"],
            "missing_weight_policy": "exclude",
        },
    )
    ew_grp = excl_w["groups"][0]
    assert ew_grp["reconciliation"]["excluded_by_reason"] == {"missing_weight": 1}
    assert ew_grp["weighting"]["concentration_count"] == pytest.approx(1.6, rel=1e-12)
    assert _state_by_name(ew_grp, "A")["fraction"] == pytest.approx(0.25, rel=1e-12)
    raw_a_ew = next(r for r in ew_grp["raw_composition"] if r["state"] == "A")
    assert raw_a_ew["fraction"] == pytest.approx(2.0 / 3.0)


def test_r209_r210_replica_bootstrap_frame_blocks_and_boundaries() -> None:
    # Replica boundary never bridges [1, 2) between r1 and r2
    rep_bound = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "time_series",
            "event_mode": "binary",
            "unit_of_independence": "replica",
            "states": ["A", "A", "B", "B"],
            "times": [0.0, 1.0, 2.0, 3.0],
            "replica_ids": ["r1", "r1", "r2", "r2"],
            "target_state": "A",
        },
    )
    # r1: [0,1)=1.0 A; r2: [2,3)=1.0 B -> total eligible=2.0 (NOT 3.0!)
    assert rep_bound["groups"][0]["reconciliation"][
        "eligible_duration"
    ] == pytest.approx(2.0)
    assert rep_bound["groups"][0]["states"][0]["pooled_time_fraction"] == pytest.approx(
        0.5
    )

    # times + durations overlap exclusion
    td_ov = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "time_series",
            "event_mode": "binary",
            "unit_of_independence": "replica",
            "states": ["A", "B", "A"],
            "times": [0.0, 1.0, 4.0],
            "durations": [2.0, 2.0, 1.0],
            "target_state": "A",
        },
    )
    assert td_ov["groups"][0]["reconciliation"]["excluded_duration_by_reason"] == {
        "ambiguous_overlapping_interval": 4.0
    }
    assert td_ov["groups"][0]["reconciliation"]["eligible_duration"] == pytest.approx(
        1.0
    )

    # Replica bootstrap contrast (>=4 replicas per group) + exact swap antisymmetry
    l_states: list[str] = []
    l_durs: list[float] = []
    l_reps: list[str] = []
    for idx, frac_pos in enumerate((1.0, 1.0, 2.0, 1.0, 2.0)):
        l_states.extend(["A", "B"])
        l_durs.extend([frac_pos, 4.0 - frac_pos])
        l_reps.extend([f"lr{idx}", f"lr{idx}"])
    r_states: list[str] = []
    r_durs: list[float] = []
    r_reps: list[str] = []
    for idx, frac_pos in enumerate((3.0, 3.0, 2.0, 4.0, 3.0)):
        r_states.extend(["A", "B"])
        r_durs.extend([frac_pos, 4.0 - frac_pos])
        r_reps.extend([f"rr{idx}", f"rr{idx}"])
    for agg in ("equal_replica", "pooled_time"):
        rep_req = {
            "sampling_basis": "time_series",
            "event_mode": "binary",
            "unit_of_independence": "replica",
            "states": l_states + r_states,
            "durations": l_durs + r_durs,
            "replica_ids": l_reps + r_reps,
            "groups": ["L"] * len(l_states) + ["R"] * len(r_states),
            "target_state": "A",
            "replica_aggregation": agg,
            "contrasts": [{"left": "L", "right": "R"}],
            "n_resamples": 500,
            "seed": 17,
        }
        fwd = execute_tool("descriptive.state_occupancy", rep_req)
        swp = execute_tool(
            "descriptive.state_occupancy",
            {**rep_req, "contrasts": [{"left": "R", "right": "L"}]},
        )
        cf = fwd["contrasts"][0]
        cs = swp["contrasts"][0]
        assert cf["interval"]["method"] == "replica_bootstrap"
        assert cf["difference"] == pytest.approx(0.4, abs=1e-12)
        assert cs["difference"] == pytest.approx(-cf["difference"], abs=1e-12)
        assert cs["interval"]["low"] == pytest.approx(
            -cf["interval"]["high"], abs=1e-12
        )
        assert cs["interval"]["high"] == pytest.approx(
            -cf["interval"]["low"], abs=1e-12
        )

    # Frame-ordered block_size bootstrap without timestamps + swap antisymmetry
    fb_req = {
        "sampling_basis": "time_series",
        "event_mode": "binary",
        "unit_of_independence": "block",
        "states": (["A", "B", "B", "B"] * 4) + (["A", "A", "A", "B"] * 4),
        "groups": ["L"] * 16 + ["R"] * 16,
        "target_state": "A",
        "block_size": 2,
        "sensitivity_block_sizes": [1, 2, 4, 8],
        "contrasts": [{"left": "L", "right": "R"}],
        "n_resamples": 500,
        "seed": 23,
    }
    fb_fwd = execute_tool("descriptive.state_occupancy", fb_req)
    fb_swp = execute_tool(
        "descriptive.state_occupancy",
        {**fb_req, "contrasts": [{"left": "R", "right": "L"}]},
    )
    cfb = fb_fwd["contrasts"][0]
    csfb = fb_swp["contrasts"][0]
    assert cfb["interval"]["method"] == "block_bootstrap"
    assert cfb["difference"] == pytest.approx(0.5, abs=1e-12)
    assert csfb["interval"]["low"] == pytest.approx(-cfb["interval"]["high"], abs=1e-12)
    assert csfb["interval"]["high"] == pytest.approx(-cfb["interval"]["low"], abs=1e-12)
    # Refusal of independent-frame Wilson on time_series
    no_fb = execute_tool(
        "descriptive.state_occupancy", {**fb_req, "interval_method": "wilson"}
    )
    assert no_fb["contrasts"][0]["interval"]["low"] is None
    assert (
        no_fb["contrasts"][0]["interval"]["unavailable_reason"]
        == "independent_binomial_interval_inapplicable_for_time_series"
    )


# ---------------------------------------------------------------------------
# R2.12: Wire contract, durable run persistence, cold readback, and columnar mode
# ---------------------------------------------------------------------------


def test_r212_durable_execution_cold_readback_and_columnar_scale(
    tmp_path: Path,
) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    example = TOOL_CONTRACTS["descriptive.state_occupancy"]["example_request"]

    with TestClient(create_app(settings=settings)) as client:
        detail = client.get("/api/v1/tools/descriptive.state_occupancy")
        assert detail.status_code == 200, detail.text
        contract_payload = detail.json()
        assert contract_payload["request_schema"]["additionalProperties"] is False

        direct_exec = client.post(
            "/api/v1/tools/descriptive.state_occupancy/execute",
            json=example,
        )
        assert direct_exec.status_code == 200, direct_exec.text
        direct_result = direct_exec.json()["result"]
        assert direct_result["method_version"] == "1.0.0"

        ws = client.post("/api/v1/workspaces", json={"name": "Occupancy WS"}).json()
        run_req = {
            "schema_version": "1.0",
            "workspace_id": ws["workspace_id"],
            "tool_id": "descriptive.state_occupancy",
            "inputs": {
                **example,
                "states": [*example["states"], "Unknown"],
                "groups": [*example["groups"], "variant"],
            },
        }
        created = client.post("/api/v1/runs", json=run_req)
        assert created.status_code == 200, created.text
        run = created.json()
        assert run["status"] == "completed"
        assert run["population"]["rows_total"] == 11
        assert run["population"]["rows_used"] == 10
        assert run["population"]["rows_excluded"] == 1
        assert run["population"]["exclusion_reasons"] == {"unknown_state": 1}

        # Verify transport ranges: fractions in [0,1], signed differences in [-1,1]
        for grp in run["result"]["groups"]:
            for st in grp["states"]:
                assert 0.0 <= st["fraction"] <= 1.0
                assert 0.0 <= st["interval"]["low"] <= st["interval"]["high"] <= 1.0
        for contrast in run["result"]["contrasts"]:
            assert -1.0 <= contrast["difference"] <= 1.0
            assert (
                -1.0
                <= contrast["interval"]["low"]
                <= contrast["interval"]["high"]
                <= 1.0
            )

        # Query materialized inputs and outputs
        assert (
            client.get(f"/api/v1/runs/{run['run_id']}/inputs/states").status_code == 200
        )
        out_groups = client.get(f"/api/v1/runs/{run['run_id']}/outputs/groups")
        assert out_groups.status_code == 200, out_groups.text
        assert out_groups.json()["total"] == 2
        out_contrasts = client.get(f"/api/v1/runs/{run['run_id']}/outputs/contrasts")
        assert out_contrasts.status_code == 200, out_contrasts.text
        assert out_contrasts.json()["total"] == 1

        # Rerun succeeds identically
        rerun_resp = client.post(f"/api/v1/runs/{run['run_id']}/rerun")
        assert rerun_resp.status_code == 200, rerun_resp.text
        assert rerun_resp.json()["result"] == run["result"]

    # Cold reopen reproduces persisted run identically
    with TestClient(create_app(settings=settings)) as reopened:
        fetched = reopened.get(f"/api/v1/runs/{run['run_id']}")
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["result"] == run["result"]

    # Columnar Arrow arrays > 10,000 rows execute cleanly with is_columnar=True
    n_big = 12_000
    col_res = execute_tool(
        "descriptive.state_occupancy",
        {
            "sampling_basis": "independent",
            "event_mode": "binary",
            "unit_of_independence": "observation",
            "states": pa.array(["A" if i % 4 == 0 else "B" for i in range(n_big)]),
            "groups": pa.array(["L" if i < 6_000 else "R" for i in range(n_big)]),
            "target_state": "A",
            "contrasts": [{"left": "L", "right": "R"}],
        },
        is_columnar=True,
        max_columnar_rows=100_000,
    )
    assert col_res["eligible_count"] == n_big
    assert col_res["groups"][0]["states"][0]["fraction"] == pytest.approx(0.25)
    assert col_res["contrasts"][0]["difference"] == pytest.approx(0.0)
