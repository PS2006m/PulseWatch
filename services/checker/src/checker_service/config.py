from pulsewatch_common.settings import BaseServiceSettings
from pydantic import Field, model_validator


class CheckerSettings(BaseServiceSettings):
    DATABASE_URL: str = Field(validation_alias="CHECKER_DATABASE_URL")
    INTERNAL_BASE_URL: str  # where the main project answers (the notifier lives there)
    CRON_SECRET: str  # shared secret the scheduler pinger sends as a Bearer token
    EDGE_KEY_CHECKER_NOTIFIER: str

    CHECK_INTERVAL_SECONDS: int = 60
    CHECK_TIMEOUT_SECONDS: int = 10
    CHECK_CONCURRENCY: int = 300  # async I/O is cheap; equals the global monitor cap so nobody queues behind anybody
    TICK_BUDGET_SECONDS: int = 5  # stop STARTING checks after this long (a check then needs <= ~30 s; Vercel limit is 60 s)
    RETRY_GAP_SECONDS: float = 5.0
    ALERT_EMAILS_PER_USER_PER_DAY: int = 30

    SAFE_BROWSING_API_KEY: str = ""
    URLHAUS_AUTH_KEY: str = ""
    VIRUSTOTAL_API_KEY: str = ""
    REPUTATION_RECHECK_HOURS: int = 12
    REPUTATION_DEV_STUB: bool = False  # local development only; refused unless SITE_URL is localhost

    RAW_RETENTION_DAYS: int = 7
    ROLLUP_RETENTION_DAYS: int = 90

    @model_validator(mode="after")
    def _no_dev_stub_in_production(self):
        if self.REPUTATION_DEV_STUB and not self.is_local:
            raise ValueError("REPUTATION_DEV_STUB is only allowed when SITE_URL is localhost")
        return self


_settings: CheckerSettings | None = None


def get_settings() -> CheckerSettings:
    global _settings
    if _settings is None:
        _settings = CheckerSettings()
    return _settings


def set_settings(value: CheckerSettings | None) -> None:
    """Tests (and nothing else) replace the settings object."""
    global _settings
    _settings = value
