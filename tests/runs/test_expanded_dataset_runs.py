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


def test_upgraded_tools_support_optional_dataset_bindings_and_reruns(
    tmp_path: Path,
) -> None:
    records: list[dict[str, object]] = []
    for idx in range(12):
        grp = "cohort_a" if idx < 6 else "cohort_b"
        shift = 3.0 if idx >= 6 else 0.0
        records.append(
            {
                "item_id": f"item_{idx}",
                "cohort": grp,
                "f1": float(idx) * 0.4 + shift,
                "f2": float(idx % 4) * 0.7 - shift * 0.5,
                "f3": float((idx * 3) % 5) * 0.3 + shift * 0.2,
                "before": 10.0 + idx * 0.5,
                "after": 11.2 + idx * 0.55 + (0.4 if idx % 2 == 0 else -0.1),
                "y_bin": 1 if idx >= 6 else 0,
                "score_primary": 0.1 + idx * 0.075,
                "score_alt": 0.15 + idx * 0.065 + (0.05 if idx >= 6 else -0.05),
            }
        )
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    with TestClient(create_app(settings=settings)) as client:
        imported = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "Upgraded dataset bindings fixture",
                "records": records,
            },
        )
        assert imported.status_code == 201, imported.text
        version_id = imported.json()["dataset_version_id"]
        dataset = client.get(f"/api/v1/datasets/{version_id}").json()
        cols = {item["display_name"]: item["column_id"] for item in dataset["columns"]}

        # 1. PCA with optional sample_labels and group_labels bound to dataset columns
        pca_run = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "dataset_version_id": version_id,
                "tool_id": "multivariate.pca",
                "variables": {
                    "matrix": [cols["f1"], cols["f2"], cols["f3"]],
                    "sample_labels": [cols["item_id"]],
                    "group_labels": [cols["cohort"]],
                },
                "parameters": {"n_components": 2, "standardize": True},
            },
        )
        assert pca_run.status_code == 200, pca_run.text
        pca_res = pca_run.json()["result"]
        assert pca_res["sample_labels"] == [f"item_{i}" for i in range(12)]
        assert pca_res["group_labels"] == ["cohort_a"] * 6 + ["cohort_b"] * 6
        assert len(pca_res["group_summaries"]) == 2
        assert all(row["rx"] is not None for row in pca_res["group_summaries"])

        # 2. Wilcoxon signed-rank with dataset-bound pair_labels
        wilcox_run = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "dataset_version_id": version_id,
                "tool_id": "inference.wilcoxon_signed_rank",
                "variables": {
                    "before": [cols["before"]],
                    "after": [cols["after"]],
                    "pair_labels": [cols["item_id"]],
                },
                "parameters": {"alternative": "two_sided"},
            },
        )
        assert wilcox_run.status_code == 200, wilcox_run.text
        wilcox_res = wilcox_run.json()["result"]
        assert wilcox_res["sign_convention"] == "before minus after"
        assert wilcox_res["plot_pairs_delta_convention"] == "after minus before"
        assert len(wilcox_res["plot_pairs"]) == 12
        assert wilcox_res["plot_pairs"][0]["label"] == "item_0"

        # 3. Classification metrics with dataset-bound comparison_series
        cls_run = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "dataset_version_id": version_id,
                "tool_id": "ranking.classification_metrics",
                "variables": {
                    "labels": [cols["y_bin"]],
                    "scores": [cols["score_primary"]],
                    "comparison_series": [cols["score_alt"]],
                },
                "parameters": {},
            },
        )
        assert cls_run.status_code == 200, cls_run.text
        cls_res = cls_run.json()["result"]
        assert cls_res["score_label"] == "score_primary"
        assert len(cls_res["comparison_results"]) == 1
        assert cls_res["comparison_results"][0]["label"] == "score_alt"


def test_state_occupancy_supports_dataset_role_and_columns_bindings_and_reruns(
    tmp_path: Path,
) -> None:
    records = [
        {
            "states": "open" if idx in (0, 1, 2, 5, 6, 7, 8) else "closed",
            "groups": "baseline" if idx < 5 else "variant",
            "observation_ids": f"obs_{idx}",
            "ev_open": 1 if idx in (0, 1, 2, 5, 6, 7, 8) else 0,
        }
        for idx in range(10)
    ]
    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    with TestClient(create_app(settings=settings)) as client:
        imported = client.post(
            "/api/v1/datasets/import",
            json={
                "workspace_id": "ws_default",
                "name": "State occupancy bindings fixture",
                "records": records,
            },
        )
        assert imported.status_code == 201, imported.text
        vid = imported.json()["dataset_version_id"]
        dataset = client.get(f"/api/v1/datasets/{vid}").json()
        cols = {item["display_name"]: item["column_id"] for item in dataset["columns"]}

        params = {
            "sampling_basis": "independent",
            "event_mode": "exclusive",
            "unit_of_independence": "observation",
            "categories": ["open", "closed"],
            "target_state": "open",
            "contrasts": [
                {
                    "left": "baseline",
                    "right": "variant",
                    "label": "variant_minus_baseline",
                }
            ],
            "interval_method": "auto",
            "alpha": 0.05,
        }
        r_roles = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "dataset_version_id": vid,
                "tool_id": "descriptive.state_occupancy",
                "variables": {
                    "states": [cols["states"]],
                    "groups": [cols["groups"]],
                    "observation_ids": [cols["observation_ids"]],
                },
                "parameters": params,
            },
        )
        assert r_roles.status_code == 200, r_roles.text
        p_roles = r_roles.json()
        assert p_roles["status"] == "completed"
        assert p_roles["dataset_version_id"] == vid
        assert "inputs" not in p_roles["request"]
        assert p_roles["result"]["eligible_count"] == 10

        r_cols = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": "ws_default",
                "dataset_version_id": vid,
                "tool_id": "descriptive.state_occupancy",
                "variables": {
                    "columns": [
                        cols["states"],
                        cols["groups"],
                        cols["observation_ids"],
                    ]
                },
                "parameters": params,
            },
        )
        assert r_cols.status_code == 200, r_cols.text
        assert r_cols.json()["result"] == p_roles["result"]

        rerun = client.post(f"/api/v1/runs/{p_roles['run_id']}/rerun")
        assert rerun.status_code == 200, rerun.text
        assert rerun.json()["result"] == p_roles["result"]
        assert rerun.json()["rerun_of_run_id"] == p_roles["run_id"]
