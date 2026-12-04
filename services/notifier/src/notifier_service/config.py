from pulsewatch_common.settings import BaseServiceSettings
from pydantic import Field


class NotifierSettings(BaseServiceSettings):
    DATABASE_URL: str = Field(validation_alias="NOTIFIER_DATABASE_URL")
    INTERNAL_BASE_URL: str = ""  # defaults to SITE_URL
    RESEND_API_KEY: str = ""  # empty = print mail to the console (local development)
    MAIL_FROM: str = "alerts@example.com"
    EDGE_KEY_IDENTITY_NOTIFIER: str
    EDGE_KEY_CHECKER_NOTIFIER: str


_settings: NotifierSettings | None = None


def get_settings() -> NotifierSettings:
    global _settings
    if _settings is None:
        _settings = NotifierSettings()
    return _settings


def set_settings(value: NotifierSettings | None) -> None:
    """Tests (and nothing else) replace the settings object."""
    global _settings
    _settings = value
