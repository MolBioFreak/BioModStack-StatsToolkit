"""Explicit startup/manual reconciliation of interrupted durable runs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from typing import Any

from bms_stats_toolkit.persistence.analytics import AnalyticsStore
from bms_stats_toolkit.persistence.artifacts import ArtifactStore
from bms_stats_toolkit.persistence.metadata import MetadataStore, canonical_json
from bms_stats_toolkit.services.coordination import MutationGate


class ReconciliationService:
    """Verify recorded evidence without recomputation or destructive cleanup."""

    def __init__(
        self,
        metadata: MetadataStore,
        artifacts: ArtifactStore,
        analytics: AnalyticsStore,
        coordination: MutationGate,
        *,
        grace_seconds: int,
    ) -> None:
        self.metadata = metadata
        self.artifacts = artifacts
        self.analytics = analytics
        self.coordination = coordination
        self.grace_seconds = grace_seconds

    def reconcile(self) -> dict[str, Any]:
        cutoff = (
            (datetime.now(UTC) - timedelta(seconds=self.grace_seconds))
            .isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )
        finalized: list[str] = []
        recovery_required: list[str] = []
        codes: dict[str, int] = {}
        with self.coordination.mutation():
            candidates = self.metadata.list_nonterminal_runs_before(cutoff)
            for candidate in candidates:
                run_id = str(candidate["run_id"])
                try:
                    self._finalize_recorded(candidate)
                except Exception as exc:
                    code = self._failure_code(exc)
                    current = self.metadata.get_run(run_id)
                    if current is not None and current["status"] not in {
                        "completed",
                        "rejected",
                        "failed",
                        "recovery_required",
                    }:
                        self.metadata.transition_run(
                            run_id,
                            str(current["status"]),
                            "recovery_required",
                            actor="reconciler",
                            event_code="run.recovery_required",
                            detail={"code": code},
                        )
                        recovery_required.append(run_id)
                        codes[code] = codes.get(code, 0) + 1
                else:
                    finalized.append(run_id)
            physical = set(self.artifacts.inventory())
            catalogued = {
                str(item["relative_path"])
                for item in self.metadata.list_all_artifacts()
            }
            registered = set(self.analytics.registered_relations())
            referenced = self.metadata.relation_keys()
        return {
            "examined": len(candidates),
            "finalized": len(finalized),
            "recovery_required": len(recovery_required),
            "finalized_ids": finalized[:100],
            "recovery_required_ids": recovery_required[:100],
            "codes": dict(sorted(codes.items())),
            "orphan_inventory": {
                "artifact_objects": len(physical - catalogued),
                "relations": len(registered - referenced),
            },
        }

    def _finalize_recorded(self, run: dict[str, Any]) -> None:
        if run["status"] != "materializing":
            raise RuntimeError("incomplete_stage")
        run_id = str(run["run_id"])
        artifacts = self.metadata.list_artifacts_for_run(run_id)
        results = [item for item in artifacts if item["kind"] == "result"]
        if len(results) != 1:
            raise RuntimeError("result_manifest_incomplete")
        result_receipt = results[0]
        with self.artifacts.completion_guard(), self.analytics.completion_guard():
            payload = self.artifacts.read_verified(result_receipt)
            try:
                envelope = json.loads(payload)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise RuntimeError("result_manifest_invalid") from exc
            if (
                not isinstance(envelope, dict)
                or envelope.get("run_id") != run_id
                or envelope.get("status") != "completed"
                or not isinstance(envelope.get("population"), dict)
                or not isinstance(envelope.get("result"), dict)
            ):
                raise RuntimeError("result_manifest_invalid")
            population = envelope["population"]
            warnings = envelope.get("warnings", [])
            self.metadata.finalize_run(
                run_id,
                expected_revision=int(run["revision"]),
                result_artifact_id=str(result_receipt["artifact_id"]),
                result_hash=str(result_receipt["sha256"]),
                artifact_verifier=self.artifacts.verify,
                relation_verifier=lambda receipt: bool(
                    self.analytics.verify_relation(
                        str(receipt["duckdb_relation_key"]),
                        expected_rows=int(receipt["item_count"]),
                    )["ok"]
                ),
                actor="reconciler",
                updates={
                    "compact_summary_json": canonical_json(
                        {
                            key: value
                            for key, value in envelope["result"].items()
                            if value is None
                            or isinstance(value, (bool, int, float))
                            or (isinstance(value, str) and len(value) <= 256)
                        }
                    ),
                    "completed_at": envelope.get("completed_at"),
                    "rows_total": int(population.get("rows_total", 0)),
                    "rows_used": int(population.get("rows_used", 0)),
                    "rows_excluded": int(population.get("rows_excluded", 0)),
                    "warning_count": len(warnings) if isinstance(warnings, list) else 0,
                    "error_count": 0,
                },
            )

    @staticmethod
    def _failure_code(exc: Exception) -> str:
        message = str(exc)
        if message in {
            "incomplete_stage",
            "result_manifest_incomplete",
            "result_manifest_invalid",
        }:
            return message
        if "artifact" in message.lower() or "hash" in message.lower():
            return "artifact_verification_failed"
        if "relation" in message.lower() or "duckdb" in message.lower():
            return "relation_verification_failed"
        return "recorded_evidence_incomplete"
