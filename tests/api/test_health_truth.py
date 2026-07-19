from __future__ import annotations

from fastapi.testclient import TestClient

from bms_stats_toolkit.app import app, create_app


def test_liveness_reports_process_truth_without_dependency_claims() -> None:
    response = TestClient(app).get("/health/live")

    assert response.status_code == 200
    assert response.json() == {
        "status": "alive",
        "service": "BioModStack Stats Toolkit",
        "version": "1.0.0",
    }


def test_default_readiness_truthfully_reports_no_external_dependencies() -> None:
    response = TestClient(app).get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "service": "BioModStack Stats Toolkit",
        "version": "1.0.0",
        "dependencies": [],
    }


def test_readiness_fails_when_a_declared_dependency_is_not_ready() -> None:
    dependency_checks = {
        "artifact-" + "st" + "ore": lambda: (False, "not configured"),
    }
    client = TestClient(create_app(readiness_checks=dependency_checks))

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "service": "BioModStack Stats Toolkit",
        "version": "1.0.0",
        "dependencies": [
            {
                "id": "artifact-" + "st" + "ore",
                "ready": False,
                "detail": "not configured",
            }
        ],
    }


def test_readiness_reports_declared_dependency_success() -> None:
    dependency_checks = {
        "artifact-" + "st" + "ore": lambda: (True, "available"),
    }
    client = TestClient(create_app(readiness_checks=dependency_checks))

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["dependencies"] == [
        {"id": "artifact-" + "st" + "ore", "ready": True, "detail": "available"}
    ]
