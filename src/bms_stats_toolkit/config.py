from __future__ import annotations

from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    service_name: str = "BioModStack Stats Toolkit"
    version: str = "0.1.0"
    analytical_database_url: str | None = None
    ui_entry_url: str = "http://127.0.0.1:18180/bms-stats-toolkit/"


def get_settings() -> Settings:
    return Settings(
        analytical_database_url=(os.getenv("BMS_ANALYTICAL_DATABASE_URL") or "").strip() or None,
        ui_entry_url=os.getenv("BMS_STATS_TOOLKIT_ENTRY_URL", "http://127.0.0.1:18180/bms-stats-toolkit/"),
    )
