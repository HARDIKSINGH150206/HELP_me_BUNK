"""Process settings from environment variables (ARCHITECTURE §5, §10).

Each process gets only the settings it needs. The API settings have no ERP
private key and no ERP base URL: the api process never decrypts ERP passwords
and never calls the ERP (CLAUDE.md hard rule 4). Only worker-erp gets the
private key and the ERP URLs; worker-bot has only its email settings until P6-01.

A required value that is missing, empty or a placeholder stops the process at
startup (SRS SEC-01). Error messages name the variable, never its value.
"""

from functools import lru_cache
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, PositiveInt, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.mail import parse_smtp_url
from app.core.sealing import decode_key

PLACEHOLDERS = frozenset({"change-me", "changeme", "placeholder", "todo", "xxx"})


def _not_placeholder(value: str) -> str:
    if value.strip().lower() in PLACEHOLDERS or not value.strip():
        # The message deliberately omits the value.
        raise ValueError("is missing or still a placeholder")
    return value


Required = Annotated[str, AfterValidator(_not_placeholder)]


def _seal_key(value: str) -> str:
    decode_key(value)
    return value


# base64 of a raw 32-byte Curve25519 key (`make keys`, ARCHITECTURE §10).
SealKey = Annotated[Required, AfterValidator(_seal_key)]
CredentialMode = Literal["token_only", "stored"]  # decision D-01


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
    ERP_SEAL_PUBLIC_KEY: SealKey
    TELEGRAM_BOT_TOKEN: Required
    TELEGRAM_WEBHOOK_SECRET: Required
    # The bot's @username without the @, for the deep link t.me/<bot>?start=<code> (BOT-01).
    TELEGRAM_BOT_USERNAME: Annotated[Required, Field(pattern=r"^[A-Za-z0-9_]{5,32}$")]
    ERP_CREDENTIAL_MODE: CredentialMode


class WorkerErpSettings(CommonSettings):
    """Settings for worker-erp: the only process with the private key and the ERP URLs
    (hard rule 4). No public key: the worker never seals."""

    APP_ORIGIN: Required  # contact URL in the ERP User-Agent (A-45)
    ERP_SEAL_PRIVATE_KEY: SealKey
    ERP_AUTH_URL: Required
    ERP_API_URL: Required
    ERP_CREDENTIAL_MODE: CredentialMode
    ERP_TOKEN_TTL_SECONDS: PositiveInt  # measured lifetime minus 5 minutes (SYNC-11, P1-06)
    ERP_MAX_CONCURRENCY: PositiveInt = 5


class WorkerBotSettings(CommonSettings):
    """Settings for worker-bot: email (P3-04) and the Telegram bot (P6-01). No webhook
    secret: only the api checks incoming updates."""

    APP_ORIGIN: Required  # reset links and bot replies point at the web app
    TELEGRAM_BOT_TOKEN: Required
    ERP_CREDENTIAL_MODE: CredentialMode  # /sync and the bot_open auto-sync (SYNC-10)
    # Where admin alerts go (ARCHITECTURE §15; A-79). Empty turns them off.
    ADMIN_TELEGRAM_CHAT_ID: str = ""

    @field_validator("ADMIN_TELEGRAM_CHAT_ID")
    @classmethod
    def _chat_id(cls, value: str) -> str:
        if value != "" and not value.lstrip("-").isdigit():
            raise ValueError("ADMIN_TELEGRAM_CHAT_ID must be a Telegram chat id or empty")
        return value

    SMTP_URL: Required
    MAIL_FROM: Required

    @model_validator(mode="after")
    def _smtp_url_valid(self) -> Self:
        if parse_smtp_url(self.SMTP_URL).security == "plain" and self.APP_ENV != "dev":
            raise ValueError("SMTP_URL must use smtps:// or smtp+starttls:// outside dev")
        return self


class SchedulerSettings(CommonSettings):
    """Settings for the scheduler: cron only, so no keys and no ERP URLs. The mode
    decides whether scheduled syncs run at all (SYNC-09, SYNC-10; A-46)."""

    ERP_CREDENTIAL_MODE: CredentialMode


@lru_cache(maxsize=1)
def get_settings() -> ApiSettings:
    return ApiSettings()  # values come from the environment


@lru_cache(maxsize=1)
def get_worker_erp_settings() -> WorkerErpSettings:
    return WorkerErpSettings()
