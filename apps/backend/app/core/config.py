"""Process settings from environment variables (ARCHITECTURE §5, §10).

Each process gets only the settings it needs. The API settings have no ERP
private key and no ERP base URL: the api process never decrypts ERP passwords
and never calls the ERP (CLAUDE.md hard rule 4). Worker settings are added with
the workers; worker-bot has only its email settings until P6-01.

A required value that is missing, empty or a placeholder stops the process at
startup (SRS SEC-01). Error messages name the variable, never its value.
"""

from functools import lru_cache
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.mail import parse_smtp_url

PLACEHOLDERS = frozenset({"change-me", "changeme", "placeholder", "todo", "xxx"})


def _not_placeholder(value: str) -> str:
    if value.strip().lower() in PLACEHOLDERS or not value.strip():
        # The message deliberately omits the value.
        raise ValueError("is missing or still a placeholder")
    return value


Required = Annotated[str, AfterValidator(_not_placeholder)]


class DatabaseSettings(BaseSettings):
    """Only the database URL: what `alembic` needs, so a one-off migrate
    container gets no other secrets (ARCHITECTURE §14)."""

    # Environment variables only (ARCHITECTURE §10); docker compose loads .env for dev.
    model_config = SettingsConfigDict(
        extra="ignore",
        case_sensitive=True,
        hide_input_in_errors=True,
    )

    DATABASE_URL: Required

    @field_validator("DATABASE_URL")
    @classmethod
    def _asyncpg_url(cls, value: str) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+asyncpg://" + value.removeprefix(prefix)
        return value


class CommonSettings(DatabaseSettings):
    """Settings every process needs."""

    APP_ENV: Literal["dev", "staging", "production"]
    REDIS_URL: Required
    TZ_DISPLAY: Required = "Asia/Kolkata"
    # Required in staging and production. In dev, empty turns Sentry off (no account
    # needed); a placeholder is still rejected everywhere.
    SENTRY_DSN_API: str = ""

    @field_validator("SENTRY_DSN_API")
    @classmethod
    def _dsn_not_placeholder(cls, value: str) -> str:
        return value if value == "" else _not_placeholder(value)

    @model_validator(mode="after")
    def _sentry_required_outside_dev(self) -> Self:
        if self.APP_ENV != "dev" and self.SENTRY_DSN_API == "":
            raise ValueError("SENTRY_DSN_API is required when APP_ENV is staging or production")
        return self


class ApiSettings(CommonSettings):
    """Settings for the api process. No ERP private key, no ERP URLs (hard rule 4)."""

    APP_ORIGIN: Required
    SESSION_SECRET: Annotated[Required, Field(min_length=32)]
    AUDIT_IP_SALT: Required
    ERP_SEAL_PUBLIC_KEY: Required
    TELEGRAM_BOT_TOKEN: Required
    TELEGRAM_WEBHOOK_SECRET: Required
    ERP_CREDENTIAL_MODE: Literal["token_only", "stored"]


class WorkerBotSettings(CommonSettings):
    """Settings for worker-bot. Email only for now (P3-04); P6-01 adds the Telegram ones."""

    APP_ORIGIN: Required  # reset links point at the web app
    SMTP_URL: Required
    MAIL_FROM: Required

    @model_validator(mode="after")
    def _smtp_url_valid(self) -> Self:
        if parse_smtp_url(self.SMTP_URL).security == "plain" and self.APP_ENV != "dev":
            raise ValueError("SMTP_URL must use smtps:// or smtp+starttls:// outside dev")
        return self


@lru_cache(maxsize=1)
def get_settings() -> ApiSettings:
    return ApiSettings()  # values come from the environment
