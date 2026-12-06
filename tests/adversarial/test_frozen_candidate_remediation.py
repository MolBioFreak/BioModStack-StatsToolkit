from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.persistence.analytics import AnalyticsStore
from bms_stats_toolkit.persistence.artifacts import ArtifactStore
from bms_stats_toolkit.services.container import ServiceContainer


def _settings(tmp_path: Path) -> Settings:
    return Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")


def _parquet_bytes(table: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink)
    return sink.getvalue().to_pybytes()


def test_dataset_replay_recomputes_schema_and_content_fingerprints(
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    receipt = artifacts.put_bytes(
        _parquet_bytes(pa.table({"row_locator": ["a", "b"], "value": [2.0, 4.0]})),
        kind="dataset_parquet",
        media_type="application/vnd.apache.parquet",
    )
    analytics = AnalyticsStore(tmp_path / "analytics.duckdb")
    relation = analytics.register_dataset(
        dataset_version_id="dsv_adversarial",
        workspace_id="ws_default",
        artifact_store=artifacts,
        artifact=receipt,
    )

    analytics._connection.sql(
        f"UPDATE \"{relation}\" SET value=999 WHERE row_locator='a'"
    )
    analytics._connection.sql(
        f'ALTER TABLE "{relation}" ADD COLUMN hostile INTEGER DEFAULT 7'
    )

    verification = analytics.verify_relation(relation, expected_rows=2)
    assert verification["ok"] is False
    assert set(verification["mismatches"]) >= {
        "schema_fingerprint",
        "content_fingerprint",
    }
    with pytest.raises(RuntimeError, match="failed verification"):
        analytics.register_dataset(
            dataset_version_id="dsv_adversarial",
            workspace_id="ws_default",
            artifact_store=artifacts,
            artifact=receipt,
        )


def test_completion_verifies_every_run_owned_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = ServiceContainer.build(_settings(tmp_path))
    original_finalize = services.metadata.finalize_run

    def corrupt_unselected_output(run_id: str, **kwargs: object) -> dict[str, object]:
        output = next(
            item
            for item in services.metadata.list_run_outputs(run_id)
            if item["artifact_id"] is not None
        )
        artifact = services.metadata.get_artifact(output["artifact_id"])
        assert artifact is not None
        path = services.artifacts.root / artifact["relative_path"]
        path.write_bytes(b"X" * int(artifact["size_bytes"]))
        return original_finalize(run_id, **kwargs)

    monkeypatch.setattr(services.metadata, "finalize_run", corrupt_unselected_output)
    response = TestClient(
        create_app(settings=_settings(tmp_path), services=services),
        raise_server_exceptions=False,
    ).post(
        "/api/v1/tools/models.simple_ols/execute",
        json={"x_values": [1, 2, 3], "y_values": [2, 4, 6]},
    )

    assert response.status_code == 500
    payload = response.json()
    assert payload["status"] in {"failed", "recovery_required"}
    assert services.metadata.get_run(payload["run_id"])["status"] == payload["status"]


def _wire_artifact_backed_analytics(
    services: ServiceContainer, settings: Settings
) -> None:
    services.analytics.close()
    backed = AnalyticsStore(settings.duckdb_path, artifact_store=services.artifacts)
    services.analytics = backed
    services.datasets.analytics = backed
    services.runs.analytics = backed
    services.reconciler.analytics = backed
    services.recovery.analytics = backed
    services.portable.analytics = backed


def test_completion_recomputes_registered_relation_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = ServiceContainer.build(_settings(tmp_path))
    original_finalize = services.metadata.finalize_run

    def corrupt_input(run_id: str, **kwargs: object) -> dict[str, object]:
        run_input = services.metadata.list_run_inputs(run_id)[0]
        relation = run_input["duckdb_relation_key"]
        mode = services.analytics._connection.execute(
            "SELECT storage_mode FROM bms_run_input_registry WHERE relation_name=?",
            [relation],
        ).fetchone()[0]
        if mode == "parquet_artifact":
            artifact = services.metadata.get_artifact(
                str(run_input["row_locator_artifact_id"])
            )
            assert artifact is not None
            path = services.artifacts.root / artifact["relative_path"]
            path.write_bytes(b"X" * int(artifact["size_bytes"]))
        else:
            services.analytics._connection.sql(
                f'UPDATE "{relation}" SET value=999 WHERE ordinal=0'
            )
        return original_finalize(run_id, **kwargs)

    monkeypatch.setattr(services.metadata, "finalize_run", corrupt_input)
    response = TestClient(
        create_app(settings=_settings(tmp_path), services=services),
        raise_server_exceptions=False,
    ).post(
        "/api/v1/tools/inference.one_sample_t/execute",
        json={"values": [9, 10, 11, 12], "population_mean": 10},
    )

    assert response.status_code == 500
    payload = response.json()
    assert payload["status"] in {"failed", "recovery_required"}
    assert services.metadata.get_run(payload["run_id"])["status"] == payload["status"]


def test_artifact_backed_analytics_tamper_fails_completion_and_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    services = ServiceContainer.build(settings)
    _wire_artifact_backed_analytics(services, settings)
    original_finalize = services.metadata.finalize_run
    observed: dict[str, object] = {}

    def corrupt_backing_parquet(run_id: str, **kwargs: object) -> dict[str, object]:
        run_input = services.metadata.list_run_inputs(run_id)[0]
        relation = str(run_input["duckdb_relation_key"])
        tables = {
            str(row[0])
            for row in services.analytics._connection.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='main' AND table_type='BASE TABLE'"
            ).fetchall()
        }
        observed["physical_run_tables"] = [
            name for name in tables if name.startswith(("ri_", "ro_"))
        ]
        artifact = services.metadata.get_artifact(
            str(run_input["row_locator_artifact_id"])
        )
        assert artifact is not None
        path = services.artifacts.root / artifact["relative_path"]
        path.write_bytes(b"X" * int(artifact["size_bytes"]))
        observed["verify"] = services.analytics.verify_relation(
            relation, expected_rows=int(run_input["item_count"])
        )
        return original_finalize(run_id, **kwargs)

    monkeypatch.setattr(services.metadata, "finalize_run", corrupt_backing_parquet)
    response = TestClient(
        create_app(settings=settings, services=services),
        raise_server_exceptions=False,
    ).post(
        "/api/v1/tools/inference.one_sample_t/execute",
        json={"values": [9, 10, 11, 12], "population_mean": 10},
    )

    assert response.status_code == 500
    payload = response.json()
    assert payload["status"] in {"failed", "recovery_required"}
    assert services.metadata.get_run(payload["run_id"])["status"] == payload["status"]
    assert observed["physical_run_tables"] == []
    verify = observed["verify"]
    assert isinstance(verify, dict)
    assert verify["ok"] is False
    assert verify["reason"] == "relation_unavailable"
    assert verify["mismatches"] == ["relation"]


def test_closed_stores_fail_readiness_without_mutating_observational_capabilities(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    services = ServiceContainer.build(settings)
    client = TestClient(create_app(settings=settings, services=services))
    services.artifacts.close()
    services.analytics.close()

    ready = client.get("/health/ready")
    capabilities = client.get("/api/v1/capabilities")

    assert ready.status_code == 503
    dependencies = {item["id"]: item for item in ready.json()["dependencies"]}
    assert dependencies["artifacts"]["ready"] is False
    assert dependencies["duckdb"]["ready"] is False
    persistence = capabilities.json()["persistence"]
    assert persistence["artifacts"]["ready"] is True
    assert persistence["duckdb"]["ready"] is True


def test_internal_exception_text_never_crosses_public_error_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    services = ServiceContainer.build(settings)
    secret = "/private/secret/state.sqlite3 SELECT * FROM credentials password=hunter2"

    def fail_secret(**_: object) -> str:
        raise RuntimeError(secret)

    monkeypatch.setattr(services.analytics, "materialize_run_input", fail_secret)
    client = TestClient(
        create_app(settings=settings, services=services), raise_server_exceptions=False
    )
    response = client.post(
        "/api/v1/tools/inference.one_sample_t/execute",
        json={"values": [9, 10, 11], "population_mean": 10},
    )

    assert response.status_code == 500
    payload = response.json()
    assert secret not in response.text
    assert "/private/" not in response.text
    assert payload["detail"] == "The statistical execution could not be completed."
    assert payload["error"] == {
        "code": "execution_error",
        "message": "The statistical execution could not be completed.",
    }
    persisted = client.get(f"/api/v1/runs/{payload['run_id']}")
    assert persisted.status_code == 200
    assert secret not in persisted.text


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (
            "/api/v1/runs",
            {"workspace_id": "ws_default", "tool_id": "inference.one_sample_t"},
        ),
        (
            "/api/v1/runs",
            {
                "workspace_id": "ws_default",
                "tool_id": "inference.one_sample_t",
                "inputs": [],
            },
        ),
        (
            "/api/v1/runs",
            {
                "workspace_id": "ws_default",
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [9, 10, 11], "population_mean": 10},
                "hostile_extra": True,
            },
        ),
        ("/api/v1/tools/inference.one_sample_t/execute", {}),
        (
            "/api/v1/tools/inference.one_sample_t/execute",
            {"values": [9, "bad", 11], "population_mean": 10},
        ),
    ],
)
def test_parseable_semantic_rejections_are_durable(
    tmp_path: Path, path: str, body: object
) -> None:
    settings = _settings(tmp_path)
    services = ServiceContainer.build(settings)
    client = TestClient(create_app(settings=settings, services=services))
    before = len(services.metadata.list_runs(limit=500))

    response = client.post(
        path, content=json.dumps(body), headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    payload = response.json()
    assert payload["run_id"].startswith("run_")
    assert payload["status"] == "rejected"
    assert len(services.metadata.list_runs(limit=500)) == before + 1
    persisted = services.metadata.get_run(payload["run_id"])
    assert persisted is not None and persisted["status"] == "rejected"
    assert persisted["original_request_artifact_id"]
    assert persisted["error_artifact_id"]


def test_cross_workspace_run_and_artifact_ownership_remain_rejected(
    tmp_path: Path,
) -> None:
    services = ServiceContainer.build(_settings(tmp_path))
    other = services.workspaces.create("other")
    version = services.datasets.import_inline(
        workspace_id=other["workspace_id"], name="other data", records=[{"value": 1}]
    )

    with pytest.raises(ValueError, match="dataset version ownership"):
        services.metadata.create_run(
            workspace_id="ws_default",
            dataset_version_id=version["dataset_version_id"],
            tool_id="inference.one_sample_t",
            tool_version="1.0.0",
            request_hash="a" * 64,
            actor="test",
        )

    run = services.metadata.create_run(
        workspace_id="ws_default",
        tool_id="inference.one_sample_t",
        tool_version="1.0.0",
        request_hash="b" * 64,
        actor="test",
    )
    receipt = services.artifacts.put_json({"ok": False}, kind="error")
    with pytest.raises(ValueError, match="artifact ownership"):
        services.metadata.register_artifact(
            receipt.as_record(workspace_id=other["workspace_id"], run_id=run["run_id"])
        )
