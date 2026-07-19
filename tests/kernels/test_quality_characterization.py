from __future__ import annotations

import json
from pathlib import Path

import pytest

from bms_stats_toolkit.tools.quality.capability import (
    individuals_capability,
    process_capability,
)
from bms_stats_toolkit.tools.quality.individuals_limits import individuals_limits


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "legacy"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_individuals_chart_matches_frozen_legacy_numerical_reference() -> None:
    fixture = _fixture("control_chart_individuals.json")
    result = individuals_limits(fixture["input"]["values"])
    expected = fixture["expected"]

    assert result.method == fixture["formula_family"]
    assert result.method_version == "1.0.0"
    assert result.center_line == pytest.approx(expected["center_line"])
    assert result.sample_sigma == pytest.approx(expected["sample_sigma"])
    assert result.upper_limit == pytest.approx(expected["upper_limit"])
    assert result.lower_limit == pytest.approx(expected["lower_limit"])
    assert list(result.violations) == expected["violations"]
    assert result.n == expected["n"]
    assert "overall_sample_standard_deviation" in result.warnings


def test_individuals_capability_matches_frozen_legacy_numerical_reference() -> None:
    fixture = _fixture("capability_individuals.json")
    inputs = fixture["input"]
    result = individuals_capability(
        inputs["values"],
        lower_specification=inputs["lower_specification"],
        upper_specification=inputs["upper_specification"],
        target=inputs["target"],
    )
    expected = fixture["expected"]

    assert result.method == fixture["formula_family"]
    assert result.method_version == "1.0.0"
    for field in (
        "mean",
        "within_sigma",
        "overall_sigma",
        "cp",
        "cpk",
        "pp",
        "ppk",
        "ppm_total",
    ):
        assert getattr(result, field) == pytest.approx(expected[field])
    assert result.n == expected["n"]
    assert result.nonconforming_count == 0
    assert result.is_capable is True
    assert result.is_centered is True
    assert "moving_range_d2_1_128" in result.warnings


def test_subgroup_capability_characterizes_retained_legacy_subgroup_sigma() -> None:
    result = process_capability(
        [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
        0.0,
        7.0,
        target=3.5,
        subgroup_size=3,
    )

    assert result.method == "subgroup_capability_with_unweighted_subgroup_sample_sigma"
    assert result.method_version == "1.0.0"
    assert result.mean == pytest.approx(3.5)
    assert result.within_sigma == pytest.approx(1.0)
    assert result.overall_sigma == pytest.approx(1.8708286933869707)
    assert result.cp == pytest.approx(1.1666666666666667)
    assert result.cpk == pytest.approx(1.1666666666666667)
    assert result.pp == pytest.approx(0.6236095644623235)
    assert result.ppk == pytest.approx(0.6236095644623235)
    assert result.is_capable is False
    assert result.is_centered is True
    assert "unweighted_subgroup_sample_standard_deviations" in result.warnings


def test_zero_variation_capability_is_explicitly_undefined_not_nonfinite() -> None:
    result = individuals_capability([2.0, 2.0, 2.0], 1.0, 3.0)

    assert result.within_sigma == 0.0
    assert result.overall_sigma == 0.0
    assert result.cp is None
    assert result.cpk is None
    assert result.pp is None
    assert result.ppk is None
    assert result.is_capable is False
    assert "zero_variation_indices_undefined" in result.warnings


@pytest.mark.parametrize(
    ("function", "args", "message"),
    [
        (individuals_limits, ([1.0],), "at least"),
        (individuals_limits, ([1.0, float("nan")],), "finite"),
        (individuals_capability, ([1.0, 2.0], 2.0, 2.0), "greater"),
        (individuals_capability, ([1.0, float("inf")], 0.0, 3.0), "finite"),
    ],
)
def test_quality_kernels_reject_ambiguous_or_degenerate_inputs(
    function, args, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        function(*args)


def test_quality_kernels_reject_boolean_numeric_coercion() -> None:
    with pytest.raises(ValueError, match="numeric"):
        individuals_limits([True, 2.0])
    with pytest.raises(ValueError, match="numeric"):
        individuals_capability([1.0, 2.0], True, 3.0)
