"""Base settings. Every service subclasses this and declares ONLY the variables it needs, so a service
cannot accidentally read (or be handed) another service's secrets."""

from urllib.parse import urlsplit

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class BaseServiceSettings(BaseSettings):
    # Values come from the process environment (Vercel project settings, or `--env-file` locally).
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)

    DATABASE_URL: str  # each service reads its own variable name, see the subclasses
    SITE_URL: str = "https://pulsewatch.example"
    COOKIE_SECURE: bool = True

    @model_validator(mode="after")
    def _site_url_sane(self):
        if urlsplit(self.SITE_URL).scheme not in ("http", "https"):
            raise ValueError("SITE_URL must be an http(s) URL")
        return self

    @property
    def internal_base(self) -> str:
        """Where the other services answer (internal calls go through the site's own routing table)."""
        return (getattr(self, "INTERNAL_BASE_URL", "") or self.SITE_URL).rstrip("/")

    @property
    def is_local(self) -> bool:
        return self.site_host in ("localhost", "127.0.0.1")

    @property
    def site_host(self) -> str:
        return (urlsplit(self.SITE_URL).hostname or "").lower()

    @property
    def site_origin(self) -> str:
        p = urlsplit(self.SITE_URL)
        return f"{p.scheme}://{p.netloc}"

    @property
    def sqlalchemy_url(self) -> str:
        u = self.DATABASE_URL
        if u.startswith("postgres://"):
            u = "postgresql://" + u[len("postgres://") :]
        if u.startswith("postgresql://"):
            u = "postgresql+psycopg://" + u[len("postgresql://") :]
        return u
