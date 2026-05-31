from __future__ import annotations

from fastapi import APIRouter

from bms_stats_toolkit.config import get_settings
from bms_stats_toolkit.services.stats_tools import describe_stats_tools
from bms_stats_toolkit.services.tool_integrations import assay_tool_registry, tools_by_category

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, object]:
    settings = get_settings()
    return {
        "status": "healthy",
        "service": settings.service_name,
        "version": settings.version,
        "component": "stats-toolkit",
    }


@router.get("/capabilities")
async def capabilities() -> dict[str, object]:
    tools = assay_tool_registry(include_runtime_status=True)
    return {
        "service": "BioModStack Stats Toolkit",
        "source_of_truth": "bms-stats-toolkit-add-on",
        "tool_count": len(tools),
        "tools": tools,
        "by_category": tools_by_category(tools),
    }


@router.get("/packages")
async def packages() -> dict[str, object]:
    tools = assay_tool_registry(include_runtime_status=True)
    return {"tools": tools, "by_category": tools_by_category(tools)}


@router.get("/api/system/stats-tools")
async def legacy_stats_tools_status() -> dict[str, object]:
    return describe_stats_tools()
