"""Construction boundary for the single shared Stats Toolkit service owner."""

from __future__ import annotations

from dataclasses import dataclass

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.persistence.analytics import AnalyticsStore
from bms_stats_toolkit.persistence.artifacts import ArtifactStore
from bms_stats_toolkit.persistence.metadata import MetadataStore
from bms_stats_toolkit.services.datasets import DatasetService
from bms_stats_toolkit.services.runs import RunService
from bms_stats_toolkit.services.workspaces import WorkspaceService


@dataclass
class ServiceContainer:
    settings: Settings
    metadata: MetadataStore
    artifacts: ArtifactStore
    analytics: AnalyticsStore
    workspaces: WorkspaceService
    datasets: DatasetService
    runs: RunService
    reconciliation_complete: bool = True

    @classmethod
    def build(cls, settings: Settings) -> "ServiceContainer":
        metadata = MetadataStore(
            settings.sqlite_path, application_version=settings.version
        )
        artifacts = ArtifactStore(settings.artifact_root)
        analytics = AnalyticsStore(settings.duckdb_path)
        datasets = DatasetService(metadata, artifacts, analytics, settings=settings)
        return cls(
            settings=settings,
            metadata=metadata,
            artifacts=artifacts,
            analytics=analytics,
            workspaces=WorkspaceService(metadata),
            datasets=datasets,
            runs=RunService(
                metadata,
                artifacts,
                analytics,
                application_version=settings.version,
                datasets=datasets,
            ),
        )

    def close(self) -> None:
        self.analytics.close()
