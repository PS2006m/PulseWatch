from pulsewatch_common.settings import BaseServiceSettings
from pydantic import Field


class IdentitySettings(BaseServiceSettings):
    DATABASE_URL: str = Field(validation_alias="IDENTITY_DATABASE_URL")
    INTERNAL_BASE_URL: str = ""  # defaults to SITE_URL
    LOGIN_EMAILS_PER_DAY: int = 200
    # one key per edge, shared with exactly one other service
    EDGE_KEY_IDENTITY_NOTIFIER: str
    EDGE_KEY_IDENTITY_MONITORS: str


_settings: IdentitySettings | None = None


def get_settings() -> IdentitySettings:
    global _settings
    if _settings is None:
        _settings = IdentitySettings()
    return _settings


def set_settings(value: IdentitySettings | None) -> None:
    """Tests (and nothing else) replace the settings object."""
    global _settings
    _settings = value
