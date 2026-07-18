"""Characterize generic numerical behavior before removing the assay monolith.

These tests freeze observed legacy behavior for safe extraction. They are not a
claim that every legacy formula is the desired contract for the replacement
statistics engine.
"""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from bms_stats_toolkit.app import app


client = TestClient(app)


def test_control_chart_uses_overall_sample_sd_and_ignores_subgroup_size():
    data = np.array([0.0] * 10 + [10.0])
    expected_center = float(np.mean(data))
    expected_sigma = float(np.std(data, ddof=1))
    expected_ucl = expected_center + 3 * expected_sigma
    expected_lcl = expected_center - 3 * expected_sigma
    expected_violations = np.flatnonzero(
        (data > expected_ucl) | (data < expected_lcl)
    ).tolist()

    responses = [
        client.post(
            "/api/assay-analytics/analysis/control-chart",
            json={"data": data.tolist(), "subgroup_size": subgroup_size},
        )
        for subgroup_size in (1, 4)
    ]

    assert [response.status_code for response in responses] == [200, 200]
    bodies = [response.json() for response in responses]
    for body in bodies:
        assert body["center_line"] == pytest.approx(expected_center)
        assert body["sigma"] == pytest.approx(expected_sigma)
        assert body["ucl"] == pytest.approx(expected_ucl)
        assert body["lcl"] == pytest.approx(expected_lcl)
        assert body["violations"] == expected_violations
        assert body["n"] == data.size

    assert bodies[0] == bodies[1]


def test_capability_for_individuals_separates_moving_range_and_overall_sigma():
    data = np.array([8.0, 9.0, 10.0, 11.0, 12.0])
    lsl = 5.0
    usl = 15.0
    target = 10.0

    expected_mean = float(np.mean(data))
    expected_overall = float(np.std(data, ddof=1))
    expected_within = float(np.mean(np.abs(np.diff(data))) / 1.128)
    expected_cp = (usl - lsl) / (6 * expected_within)
    expected_cpu = (usl - expected_mean) / (3 * expected_within)
    expected_cpl = (expected_mean - lsl) / (3 * expected_within)
    expected_pp = (usl - lsl) / (6 * expected_overall)
    expected_ppu = (usl - expected_mean) / (3 * expected_overall)
    expected_ppl = (expected_mean - lsl) / (3 * expected_overall)
    expected_nonconforming = int(np.count_nonzero((data < lsl) | (data > usl)))

    response = client.post(
        "/api/assay-analytics/analysis/capability",
        json={
            "data": data.tolist(),
            "lsl": lsl,
            "usl": usl,
            "target": target,
            "subgroup_size": 1,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["mean"] == pytest.approx(expected_mean)
    assert body["std_within"] == pytest.approx(expected_within)
    assert body["std_dev"] == pytest.approx(expected_within)
    assert body["std_overall"] == pytest.approx(expected_overall)
    assert body["cp"] == pytest.approx(expected_cp)
    assert body["cpu"] == pytest.approx(expected_cpu)
    assert body["cpl"] == pytest.approx(expected_cpl)
    assert body["cpk"] == pytest.approx(min(expected_cpu, expected_cpl))
    assert body["pp"] == pytest.approx(expected_pp)
    assert body["ppu"] == pytest.approx(expected_ppu)
    assert body["ppl"] == pytest.approx(expected_ppl)
    assert body["ppk"] == pytest.approx(min(expected_ppu, expected_ppl))
    assert body["nonconforming_count"] == expected_nonconforming
    assert body["ppm_total"] == pytest.approx(
        expected_nonconforming / data.size * 1_000_000
    )
    assert body["is_capable"] is True
    assert body["is_centered"] is True
    assert body["n"] == data.size
