from fastapi.testclient import TestClient

from bms_stats_toolkit.app import app


def test_health_endpoint():
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert body["component"] == "stats-toolkit"


def test_assay_tools_endpoint_is_available():
    response = TestClient(app).get("/api/assay-analytics/tools")
    assert response.status_code == 200
    body = response.json()
    assert "tools" in body
    assert body["tools"]


def test_analytical_store_status_is_metadata_only():
    response = TestClient(app).get("/api/assay-analytics/analytical-store/status")
    assert response.status_code == 200
    body = response.json()
    assert body["database_name"] == "bms_analytical_data"
    assert body["separate_from_protein_workflow_db"] is True
