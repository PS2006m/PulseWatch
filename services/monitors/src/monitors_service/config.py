from pulsewatch_common.settings import BaseServiceSettings
from pydantic import Field


class MonitorsSettings(BaseServiceSettings):
    DATABASE_URL: str = Field(validation_alias="MONITORS_DATABASE_URL")
    INTERNAL_BASE_URL: str = ""  # defaults to SITE_URL
    EDGE_KEY_IDENTITY_MONITORS: str
    MAX_MONITORS_PER_USER: int = 20
    MAX_TOTAL_MONITORS: int = 300


_settings: MonitorsSettings | None = None


def get_settings() -> MonitorsSettings:
    global _settings
    if _settings is None:
        _settings = MonitorsSettings()
    return _settings


def set_settings(value: MonitorsSettings | None) -> None:
    """Tests (and nothing else) replace the settings object."""
    global _settings
    _settings = value
