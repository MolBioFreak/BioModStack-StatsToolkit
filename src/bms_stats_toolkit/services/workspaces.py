"""Workspace catalog service."""

from __future__ import annotations

from typing import Any

from bms_stats_toolkit.persistence.metadata import MetadataStore


class WorkspaceService:
    def __init__(self, metadata: MetadataStore) -> None:
        self.metadata = metadata

    def create(self, name: str, description: str = "") -> dict[str, Any]:
        return self.metadata.create_workspace(name, description)

    def get(self, workspace_id: str) -> dict[str, Any] | None:
        return self.metadata.get_workspace(workspace_id)

    def list(self, *, offset: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        return self.metadata.list_workspaces(offset=offset, limit=limit)

    def default(self) -> dict[str, Any]:
        return self.metadata.get_default_workspace()
