from __future__ import annotations

import json
import re
from pathlib import Path

import pytest


FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "legacy"
FORBIDDEN_COUPLING_IDENTIFIER = re.compile(
    r"(?:^|_)(?:aggregates?|annotations?|api|ax(?:is|es)|captions?|charts?|colors?|contracts?|"
    r"d3|echarts?|encodings?|endpoints?|facets?|figures?|fills?|fonts?|formats?|heights?|"
    r"highcharts?|http_methods?|http_verbs?|jpe?g|labels?|layers?|layouts?|legends?|marks?|"
    r"matplotlib|mimes?|openapi|opacit(?:y|ies)|pdf|plots?|plot"
    r"ly|png|presentations?|projections?|"
    r"render(?:er|ing)?s?|resolves?|responses?|route_names?|routes?|scales?|schemas?|seaborn|"
    r"series|shapes?|sizes?|specs?|strokes?|styles?|svg|templates?|themes?|titles?|tooltips?|"
    r"traces?|transforms?|urls?|vega|views?|visuali[sz](?:ation)?s?|webp|widths?)(?:$|_)",
    re.IGNORECASE,
)


def _canonical_identifier(value: object) -> str:
    text = str(value).strip()
    text = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", text)
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()


def _is_renderer_coupled_value(value: object) -> bool:
    if not isinstance(value, str):
        return False
    normalized = value.strip()
    casefolded = normalized.casefold()
    return bool(
        FORBIDDEN_COUPLING_IDENTIFIER.search(_canonical_identifier(normalized))
        or casefolded.startswith(("/", "http://", "https://"))
        or re.fullmatch(
            r"DELETE|GET|HEAD|OPTIONS|PATCH|POST|PUT",
            normalized,
            re.IGNORECASE,
        )
        or re.search(
            r"(?:^|\s)(?:DELETE|GET|HEAD|OPTIONS|PATCH|POST|PUT)(?:\s*:\s*|\s+)(?:/|https?://)",
            normalized,
            re.IGNORECASE,
        )
    )


def _string_fragments(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [fragment for child in value for fragment in _string_fragments(child)]
    return []


def _fragment_list_is_renderer_coupling(value: list[object]) -> bool:
    fragments = _string_fragments(value)
    if not fragments:
        return False
    joined = "".join(fragments).strip()
    canonical = re.sub(r"[^a-z0-9]", "", joined.casefold())
    return bool(
        joined.startswith(("/", "http://", "https://"))
        or canonical in {"delete", "get", "head", "options", "patch", "post", "put"}
        or canonical in {"healthlive", "healthready", "apiv1capabilities"}
    )


def _renderer_coupling_paths(value: object, path: str = "$") -> list[str]:
    violations: list[str] = []
    if _is_renderer_coupled_value(value):
        violations.append(path)
    elif isinstance(value, dict):
        for key, child in value.items():
            key_path = f"{path}.{key}"
            if FORBIDDEN_COUPLING_IDENTIFIER.search(_canonical_identifier(key)):
                violations.append(key_path)
            violations.extend(_renderer_coupling_paths(child, key_path))
    elif isinstance(value, list):
        if _fragment_list_is_renderer_coupling(value):
            violations.append(path)
        for index, child in enumerate(value):
            violations.extend(_renderer_coupling_paths(child, f"{path}[{index}]"))
    return violations


@pytest.mark.parametrize(
    ("name", "expected_keys"),
    (
        (
            "control_chart_individuals.json",
            {
                "center_line",
                "sample_sigma",
                "upper_limit",
                "lower_limit",
                "violations",
                "n",
            },
        ),
        (
            "capability_individuals.json",
            {
                "mean",
                "within_sigma",
                "overall_sigma",
                "cp",
                "cpk",
                "pp",
                "ppk",
                "ppm_total",
                "n",
            },
        ),
    ),
)
def test_legacy_numerical_evidence_is_frozen_data_not_an_api_contract(
    name: str, expected_keys: set[str]
) -> None:
    document = json.loads((FIXTURE_ROOT / name).read_text(encoding="utf-8"))

    assert document["evidence_status"] == "characterized_extracted_kernel"
    assert document["source"]["commit"] == "d11e525cef5fc8ea78ba4d17c2b5b1f6fd88c332"
    assert (
        document["source"]["router_sha256"]
        == "0ddf2a6203aff0646abc2c4bf9e8806e6bd4aa3a78b17c0d05fb785a3d4462ed"
    )
    assert document["source"]["extracted_kernel"].startswith(
        "bms_stats_toolkit.tools.quality."
    )
    assert (
        document["source"]["characterization_test"]
        == "tests/kernels/test_quality_characterization.py"
    )
    assert set(document["expected"]) == expected_keys
    assert _renderer_coupling_paths(document) == []


@pytest.mark.parametrize(
    ("payload", "expected_path"),
    (
        ({"presentation": {"title": "legacy"}}, "$.presentation"),
        ({"metadata": {"label": "mean"}}, "$.metadata.label"),
        ({"metadata": {"kind": "plot" + "ly"}}, "$.metadata.kind"),
        ({"metadata": {"source": "/api/v1/capabilities"}}, "$.metadata.source"),
        ({"metadata": {"rendering": {"series": [1.0]}}}, "$.metadata.rendering"),
        ({"metadata": {"contract": "response_schema"}}, "$.metadata.contract"),
        ({"metadata": {"api_contract": {"method": "GET"}}}, "$.metadata.api_contract"),
        (
            {"metadata": {"response_contract": {"status": 200}}},
            "$.metadata.response_contract",
        ),
        ({"metadata": {"openapi": {"version": "3.1.0"}}}, "$.metadata.openapi"),
        ({"metadata": {"visualization": {"kind": "line"}}}, "$.metadata.visualization"),
        ({"metadata": {"renderer_format": "svg"}}, "$.metadata.renderer_format"),
        ({"metadata": {"format": "svg"}}, "$.metadata.format"),
        ({"metadata": {"identifier": "svg"}}, "$.metadata.identifier"),
        ({"metadata": {"identifier": "plot" + "ly-v2"}}, "$.metadata.identifier"),
        ({"nested": [{"layout": {"title": "legacy"}}]}, "$.nested[0].layout"),
        ({"metadata": ["plot" + "ly"]}, "$.metadata[0]"),
        ({"metadata": ["/api/v1/capabilities"]}, "$.metadata[0]"),
        ({"metadata": ["response_schema"]}, "$.metadata[0]"),
        ("openapi", "$"),
        ("response contract", "$"),
        ({"metadata": ["renderer format"]}, "$.metadata[0]"),
        ({"metadata": ["renderer-format"]}, "$.metadata[0]"),
        ({"metadata": ["presentation.format"]}, "$.metadata[0]"),
        ({"metadata": ["endpoint identifier"]}, "$.metadata[0]"),
        ({"metadata": ["endpointIdentifier"]}, "$.metadata[0]"),
        (
            {"metadata": {"response schema": {"status": 200}}},
            "$.metadata.response schema",
        ),
        (
            {"metadata": {"responseSchema": {"status": 200}}},
            "$.metadata.responseSchema",
        ),
        ({"metadata": {"api.contract": {"method": "GET"}}}, "$.metadata.api.contract"),
        ("HTTPS://example.invalid/legacy", "$"),
        ({"metadata": "HTTP://example.invalid/legacy"}, "$.metadata"),
        ("GET:/health/live", "$"),
        ("GET https://example.invalid/health/live", "$"),
        ("GET", "$"),
        ({"httpMethod": "GET", "routeName": "health/live"}, "$.httpMethod"),
        ({"method": "GET", "path": "health/live"}, "$.method"),
        ({"path": "api/v1/capabilities"}, "$.path"),
        ({"routeName": "health/live"}, "$.routeName"),
        ({"encoding": {"x": {"field": "value"}, "y": {"field": "mean"}}}, "$.encoding"),
        ({"xAxis": {"field": "value"}}, "$.xAxis"),
        ({"legend": {"position": "top"}}, "$.legend"),
        ({"caption": "legacy mean"}, "$.caption"),
        ({"mark": "line", "encodings": {"x": "value"}}, "$.mark"),
        ({"tooltip": {"field": "mean"}}, "$.tooltip"),
        ({"color": {"scale": {"scheme": "viridis"}}}, "$.color"),
        ({"facet": {"column": "group"}}, "$.facet"),
        ({"layer": [{"mark": "line"}]}, "$.layer"),
        ({"spec": {"mark": "bar"}}, "$.spec"),
        ({"theme": "dark"}, "$.theme"),
        ({"style": {"stroke": "red"}}, "$.style"),
        ({"format": "png"}, "$.format"),
        ({"identifier": "vega-lite"}, "$.identifier"),
        ({"renderer": "echarts"}, "$.renderer"),
        ({"width": 800, "height": 400}, "$.width"),
        ({"transform": [{"aggregate": "mean"}]}, "$.transform"),
    ),
)
def test_renderer_guard_rejects_recursive_presentation_renderer_and_api_coupling(
    payload: object, expected_path: str
) -> None:
    assert expected_path in _renderer_coupling_paths(payload)


@pytest.mark.parametrize(
    "payload",
    (
        ["G", "ET"],
        {
            "metadata": {
                "op": ["P", "O", "S", "T"],
                "dest": ["hea", "lth", "li", "ve"],
            }
        },
        {
            "metadata": {
                "op": ["G", "ET"],
                "dest": ["a", "pi", "v1", "capabi", "lities"],
            }
        },
        {"metadata": {"dest": [["hea", "lth"], ["rea", "dy"]]}},
    ),
)
def test_renderer_guard_rejects_split_and_nested_method_route_fragments(
    payload: object,
) -> None:
    assert _renderer_coupling_paths(payload), payload
