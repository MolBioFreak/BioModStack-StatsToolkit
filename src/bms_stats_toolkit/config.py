"""Neutral platform metadata."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    service_name: str = "BioModStack Stats Toolkit"
    version: str = "1.0.0"


def get_settings() -> Settings:
    return Settings()
