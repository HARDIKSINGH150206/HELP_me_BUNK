"""Shared test setup: obviously fake settings, and a clean settings cache."""

from collections.abc import Iterator

import pytest
import structlog

from app.core.config import get_settings

# Low-entropy fakes: never real values (CLAUDE.md hard rule 1).
FAKE_ENV = {
    "APP_ENV": "dev",
    "DATABASE_URL": "postgresql+asyncpg://test:test@localhost:5432/test",
    "REDIS_URL": "redis://localhost:6379/0",
    "TZ_DISPLAY": "Asia/Kolkata",
    "SENTRY_DSN_API": "",
    "APP_ORIGIN": "http://localhost:5173",
    "SESSION_SECRET": "test-session-value-" + "a" * 20,
    "AUDIT_IP_SALT": "test-salt",
    "ERP_SEAL_PUBLIC_KEY": "test-public-key",
    "TELEGRAM_BOT_TOKEN": "test-bot",
    "TELEGRAM_WEBHOOK_SECRET": "test-webhook",
    "ERP_CREDENTIAL_MODE": "token_only",
}


@pytest.fixture(autouse=True)
def fake_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    for key, value in FAKE_ENV.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    yield FAKE_ENV
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def reset_structlog() -> Iterator[None]:
    """`configure_logging()` binds structlog to the current stdout, which `capsys`
    closes after the test; later tests that log would write to a closed file."""
    yield
    structlog.reset_defaults()
