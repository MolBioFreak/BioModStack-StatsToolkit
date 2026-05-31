from __future__ import annotations

import os

STATS_TOOLS_COMPONENT = "stats-toolkit"
STATS_TOOLS_SERVICE_ID = "bms-stats-toolkit"
STATS_TOOLS_SERVICE_NAME = os.getenv("BMS_STATS_TOOLKIT_SERVICE", "bms-stats-toolkit-api")
STATS_TOOLS_CONTAINER_NAME = os.getenv("BMS_STATS_TOOLKIT_CONTAINER", "biomodstack-stats-toolkit-api")
STATS_TOOLS_OFFLINE_MESSAGE = "stats_toolkit_offline — start BioModStack Stats Toolkit add-on"


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def stats_tools_externalized() -> bool:
    return True


def stats_tools_available() -> bool:
    return not _truthy(os.getenv("BMS_STATS_TOOLKIT_FORCE_UNAVAILABLE"))


def describe_stats_tools() -> dict[str, object]:
    available = stats_tools_available()
    return {
        "component": STATS_TOOLS_COMPONENT,
        "service_id": STATS_TOOLS_SERVICE_ID,
        "service_name": STATS_TOOLS_SERVICE_NAME,
        "container_name": STATS_TOOLS_CONTAINER_NAME,
        "externalized": True,
        "optional_at_boot": True,
        "state": "running" if available else "degraded",
        "health": "healthy" if available else "degraded",
        "runtime_available": available,
        "runtime_note": None if available else STATS_TOOLS_OFFLINE_MESSAGE,
        "offline_message": STATS_TOOLS_OFFLINE_MESSAGE,
    }
