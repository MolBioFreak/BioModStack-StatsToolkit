from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from bms_stats_toolkit.app import create_app
from bms_stats_toolkit.config import Settings


def _make_settings(tmp_path: Path) -> Settings:
    return Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")


def test_run_create_and_patch_title_notes_and_figure_settings_preserve_immutable_artifacts(
    tmp_path: Path,
) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    with TestClient(app) as client:
        req = {
            "schema_version": "1.0",
            "workspace_id": "ws_default",
            "tool_id": "inference.mann_whitney_u",
            "inputs": {
                "group1": [1.0, 2.0, 3.0, 4.0],
                "group2": [5.0, 6.0, 7.0, 8.0],
            },
            "title": "  Myo5A vs Myo5B Charge Shift  ",
            "notes": "  Core panel comparison across teleost orders.  ",
        }
        r1 = client.post("/api/v1/runs", json=req, headers={"Idempotency-Key": "k-label-1"})
        assert r1.status_code == 200, r1.text
        created = r1.json()
        run_id = created["run_id"]
        assert created["title"] == "Myo5A vs Myo5B Charge Shift"
        assert created["notes"] == "Core panel comparison across teleost orders."
        assert created["figure_settings"] == {}
        assert isinstance(created["revision"], int) and created["revision"] >= 1

        # Replaying with the same scientific inputs & same Idempotency-Key but without title/notes
        # must hit idempotency replay (title/notes do not perturb canonical_request_hash).
        req_plain = {k: v for k, v in req.items() if k not in {"title", "notes"}}
        r_replay = client.post(
            "/api/v1/runs", json=req_plain, headers={"Idempotency-Key": "k-label-1"}
        )
        assert r_replay.status_code == 200
        assert r_replay.json()["run_id"] == run_id

        # Capture immutable result artifact before PATCH
        artifact_id = created["storage_receipt"]["artifact_id"]
        artifact_sha = created["storage_receipt"]["sha256"]
        raw_before = client.get(f"/api/v1/artifacts/{artifact_id}").content

        # List runs exposes title & notes
        listed = client.get("/api/v1/runs", params={"workspace_id": "ws_default"}).json()
        matched = [row for row in listed["runs"] if row["run_id"] == run_id]
        assert len(matched) == 1
        assert matched[0]["title"] == "Myo5A vs Myo5B Charge Shift"
        assert matched[0]["notes"] == "Core panel comparison across teleost orders."

        # PATCH title, notes, and figure_settings_patch for panel 0
        rev1 = created["revision"]
        p1 = client.patch(
            f"/api/v1/runs/{run_id}",
            json={
                "title": "Updated Charge Figure",
                "notes": "Figure 1A: Mann-Whitney U on GTD surface charge.",
                "figure_settings_patch": {
                    "0:group-comparison": {
                        "title": "GTD Net Charge by Paralog",
                        "subtitle": "Pan-teleost panel",
                        "caption": "Boxes show IQR; Mann-Whitney U two-sided.",
                        "xLabel": "Paralog",
                        "yLabel": "Net surface charge (e)",
                        "palette": "viridis",
                        "fontSize": 14,
                    }
                },
                "expected_revision": rev1,
            },
        )
        assert p1.status_code == 200, p1.text
        updated = p1.json()
        assert updated["title"] == "Updated Charge Figure"
        assert updated["notes"] == "Figure 1A: Mann-Whitney U on GTD surface charge."
        assert updated["revision"] == rev1 + 1
        assert updated["figure_settings"]["0:group-comparison"]["title"] == "GTD Net Charge by Paralog"
        assert updated["figure_settings"]["0:group-comparison"]["caption"] == "Boxes show IQR; Mann-Whitney U two-sided."

        # Stale expected_revision triggers 409 conflict
        conflict = client.patch(
            f"/api/v1/runs/{run_id}",
            json={"title": "Stale write", "expected_revision": rev1},
        )
        assert conflict.status_code == 409

        # Partial patch on a second panel preserves panel 0; null clears a panel
        p2 = client.patch(
            f"/api/v1/runs/{run_id}",
            json={
                "figure_settings_patch": {
                    "1:distribution-compare": {"title": "Distribution Panel", "binCount": 25},
                }
            },
        )
        assert p2.status_code == 200
        assert set(p2.json()["figure_settings"]) == {"0:group-comparison", "1:distribution-compare"}

        p3 = client.patch(
            f"/api/v1/runs/{run_id}",
            json={"figure_settings_patch": {"1:distribution-compare": None}},
        )
        assert p3.status_code == 200
        assert set(p3.json()["figure_settings"]) == {"0:group-comparison"}

        # Clearing title & notes with empty strings resets to None
        p4 = client.patch(f"/api/v1/runs/{run_id}", json={"title": "   ", "notes": ""})
        assert p4.status_code == 200
        assert p4.json()["title"] is None
        assert p4.json()["notes"] is None

        # Immutable result artifact is byte-for-byte identical
        refetched = client.get(f"/api/v1/runs/{run_id}").json()
        assert refetched["storage_receipt"]["sha256"] == artifact_sha
        assert client.get(f"/api/v1/artifacts/{artifact_id}").content == raw_before
        assert "figure_settings" not in json.loads(raw_before)


def test_run_metadata_patch_validation_and_portable_roundtrip(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    with TestClient(app) as client:
        ws = client.post("/api/v1/workspaces", json={"name": "Exportable"}).json()
        ws_id = ws["workspace_id"]
        created = client.post(
            "/api/v1/runs",
            json={
                "schema_version": "1.0",
                "workspace_id": ws_id,
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [10.0, 11.0, 12.0, 13.0], "population_mean": 10.0},
                "title": "One-sample check",
                "notes": "Kept across export/import.",
            },
        ).json()
        run_id = created["run_id"]

        # Validation errors
        assert client.patch("/api/v1/runs/run_missing", json={"title": "x"}).status_code == 404
        assert client.patch(f"/api/v1/runs/{run_id}", json={}).status_code == 422
        assert client.patch(f"/api/v1/runs/{run_id}", json={"unknown": 1}).status_code == 422
        assert client.patch(f"/api/v1/runs/{run_id}", json={"title": "x" * 201}).status_code == 422
        assert (
            client.patch(
                f"/api/v1/runs/{run_id}",
                json={"figure_settings": {"0:x": {"badField": 1}}},
            ).status_code
            == 422
        )

        # Save figure settings and verify portable export -> import preserves everything
        p = client.patch(
            f"/api/v1/runs/{run_id}",
            json={
                "figure_settings_patch": {
                    "0:summary": {"title": "Saved Portable Title", "caption": "Saved caption"}
                }
            },
        )
        assert p.status_code == 200

        export_resp = client.post(f"/api/v1/workspaces/{ws_id}/export", json={})
        assert export_resp.status_code == 201, export_resp.text
        downloaded = client.get(export_resp.json()["download_url"])
        assert downloaded.status_code == 200
        bundle_bytes = downloaded.content

    app2 = create_app(settings=_make_settings(tmp_path / "dest"))
    with TestClient(app2) as client2:
        imp = client2.post(
            "/api/v1/workspaces/import",
            content=bundle_bytes,
            headers={
                "Content-Type": "application/vnd.bms-stats-workspace",
                "Idempotency-Key": "imp-labels-1",
            },
        )
        assert imp.status_code == 201, imp.text
        imp_ws = imp.json()["workspace_id"]
        runs = client2.get("/api/v1/runs", params={"workspace_id": imp_ws}).json()["runs"]
        assert len(runs) == 1
        assert runs[0]["title"] == "One-sample check"
        assert runs[0]["notes"] == "Kept across export/import."
        detail = client2.get(f"/api/v1/runs/{runs[0]['run_id']}").json()
        assert detail["figure_settings"]["0:summary"] == {
            "title": "Saved Portable Title",
            "caption": "Saved caption",
        }
