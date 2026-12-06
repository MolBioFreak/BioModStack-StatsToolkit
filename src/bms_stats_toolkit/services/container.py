"""Construction boundary for the single shared Stats Toolkit service owner."""

from __future__ import annotations

from dataclasses import dataclass

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.persistence.analytics import AnalyticsStore
from bms_stats_toolkit.persistence.artifacts import ArtifactStore
from bms_stats_toolkit.persistence.metadata import MetadataStore
from bms_stats_toolkit.services.coordination import MutationGate
from bms_stats_toolkit.services.datasets import DatasetService
from bms_stats_toolkit.services.portable import PortableWorkspaceService
from bms_stats_toolkit.services.reconciliation import ReconciliationService
from bms_stats_toolkit.services.recovery import RecoveryService
from bms_stats_toolkit.services.runs import RunService
from bms_stats_toolkit.services.upgrade_backup import create_pre_migration_backup
from bms_stats_toolkit.services.workspaces import WorkspaceService


@dataclass
class ServiceContainer:
    settings: Settings
    metadata: MetadataStore
    artifacts: ArtifactStore
    analytics: AnalyticsStore
    coordination: MutationGate
    workspaces: WorkspaceService
    datasets: DatasetService
    runs: RunService
    reconciler: ReconciliationService
    recovery: RecoveryService
    portable: PortableWorkspaceService
    reconciliation_complete: bool = False
    reconciliation_report: dict[str, object] | None = None
    pre_migration_backup: dict[str, object] | None = None

    @classmethod
    def build(cls, settings: Settings) -> "ServiceContainer":
        pre_migration_backup = create_pre_migration_backup(settings)
        metadata = MetadataStore(
            settings.sqlite_path, application_version=settings.version
        )
        artifacts = ArtifactStore(settings.artifact_root)
        analytics = AnalyticsStore(settings.duckdb_path, artifact_store=artifacts)
        coordination = MutationGate(
            timeout_seconds=settings.write_barrier_timeout_seconds
        )
        datasets = DatasetService(
            metadata,
            artifacts,
            analytics,
            settings=settings,
            coordination=coordination,
        )
        runs = RunService(
            metadata,
            artifacts,
            analytics,
            application_version=settings.version,
            source_revision=settings.source_revision,
            image_digest=settings.image_digest,
            datasets=datasets,
            coordination=coordination,
            max_columnar_rows=settings.max_columnar_rows,
        )
        reconciler = ReconciliationService(
            metadata,
            artifacts,
            analytics,
            coordination,
            grace_seconds=settings.recovery_grace_seconds,
        )
        recovery = RecoveryService(
            settings, metadata, artifacts, analytics, coordination
        )
        portable = PortableWorkspaceService(
            settings=settings,
            metadata=metadata,
            analytics=analytics,
            artifacts=artifacts,
            coordination=coordination,
        )
        container = cls(
            settings=settings,
            metadata=metadata,
            artifacts=artifacts,
            analytics=analytics,
            coordination=coordination,
            workspaces=WorkspaceService(metadata, coordination),
            datasets=datasets,
            runs=runs,
            reconciler=reconciler,
            recovery=recovery,
            portable=portable,
            pre_migration_backup=pre_migration_backup,
        )
        try:
            container.reconciliation_report = reconciler.reconcile()
            container.reconciliation_complete = True
        except Exception:
            container.close()
            raise
        return container

    def close(self) -> None:
        self.recovery.close()
        self.artifacts.close()
        self.analytics.close()
        self.metadata.close()
