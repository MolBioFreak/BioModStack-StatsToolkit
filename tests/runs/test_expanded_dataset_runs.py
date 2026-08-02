from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from fastapi.testclient import TestClient

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.execution import TOOL_CONTRACTS


def _records() -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for subject in range(6):
        for within in range(3):
            dose = float(within) + subject * 0.2
            batch = "batch_a" if subject % 2 == 0 else "batch_b"
            noise = (-0.18, 0.07, 0.11)[(subject + within) % 3]
            records.append(
                {
                    "response": 10.0
                    + 1.45 * dose
                    + 0.65 * (subject % 2)
                    + 0.28 * subject
                    + noise,
                    "group": ("control", "low", "high")[within],
                    "factor_a": "a0" if subject % 2 == 0 else "a1",
                    "factor_b": ("b0", "b1", "b2")[within],
                    "subject": f"subject_{subject}",
                    "within": ("before", "middle", "after")[within],
                    "dose": dose,
                    "batch": batch,
                    "sample1": 2.0 + dose + noise,
                    "sample2": 3.4 + 0.8 * dose - noise,
                    "before": 8.0 + subject + within * 0.1,
                    "after": 7.4 + subject + within * 0.14 + noise,
                    "p_value": 0.002 + (subject * 3 + within) * 0.035,
                    "label": f"comparison_{subject}_{within}",
                }
            )
    return records


_BINDINGS: dict[str, dict[str, str | list[str]]] = {
    "inference.one_way_anova": {"values": "response", "groups": "group"},
    "inference.factorial_anova": {
        "values": "response",
        "factor_a": "factor_a",
        "factor_b": "factor_b",
    },
    "inference.repeated_measures_anova": {
        "values": "response",
        "subject_ids": "subject",
        "within_levels": "within",
    },
    "inference.adjust_p_values": {"p_values": "p_value", "labels": "label"},
    "models.multiple_ols": {
        "response": "response",
        "numeric_predictors": ["dose"],
        "categorical_predictors": ["batch"],
    },
    "models.linear_mixed_effects": {
        "response": "response",
        "group_ids": "subject",
        "numeric_predictors": ["dose"],
    },
    "inference.mann_whitney_u": {"group1": "sample1", "group2": "sample2"},
    "inference.wilcoxon_signed_rank": {"before": "before", "after": "after"},
    "inference.kruskal_wallis": {"values": "response", "groups": "group"},
    "inference.permutation_test": {"sample1": "sample1", "sample2": "sample2"},
    "inference.bootstrap_interval": {"sample1": "sample1"},
    "models.robust_linear": {
        "response": "response",
        "numeric_predictors": ["dose"],
        "categorical_predictors": ["batch"],
    },
}


def test_all_expanded_methods_execute_and_rerun_from_immutable_dataset_roles(
    tmp_path: Path,
) -> None:
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    with TestClient(create_app(settings=settings)) as client:
        imported = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "Expanded methods acceptance fixture",
                "records": _records(),
            },
        )
        assert imported.status_code == 201, imported.text
        version_id = imported.json()["dataset_version_id"]
        dataset = client.get(f"/api/v1/datasets/{version_id}").json()
        columns = {
            item["display_name"]: item["column_id"] for item in dataset["columns"]
        }

        for tool_id, role_sources in _BINDINGS.items():
            variables: dict[str, list[str]] = {}
            parameters = deepcopy(TOOL_CONTRACTS[tool_id]["example_request"])
            for role, source in role_sources.items():
                sources = source if isinstance(source, list) else [source]
                variables[role] = [columns[item] for item in sources]
                parameters.pop(role, None)
            executed = client.post(
                "/api/v1/runs",
                json={
                    "schema_version": "1.0",
                    "workspace_id": "ws_default",
                    "dataset_version_id": version_id,
                    "tool_id": tool_id,
                    "variables": variables,
                    "parameters": parameters,
                },
            )
            assert executed.status_code == 200, (tool_id, executed.text)
            payload = executed.json()
            assert payload["status"] == "completed"
            assert payload["dataset_version_id"] == version_id
            assert "inputs" not in payload["request"]
            assert payload["request"]["variables"] == variables
            rerun = client.post(f"/api/v1/runs/{payload['run_id']}/rerun")
            assert rerun.status_code == 200, (tool_id, rerun.text)
            rerun_payload = rerun.json()
            assert rerun_payload["status"] == "completed"
            assert rerun_payload["result"] == payload["result"]
            assert rerun_payload["rerun_of_run_id"] == payload["run_id"]
