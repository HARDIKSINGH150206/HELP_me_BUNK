"""Shared test setup: obviously fake settings, and a clean settings cache."""

import base64
from collections.abc import Iterator

import pytest
import structlog
from nacl.public import PrivateKey

from app.core.config import get_settings, get_worker_erp_settings

# A fixed, plainly fake sealed-box pair so tests can seal and unseal.
_TEST_KEY = PrivateKey(bytes(range(32)))
TEST_SEAL_PRIVATE_KEY = base64.b64encode(bytes(_TEST_KEY)).decode()
TEST_SEAL_PUBLIC_KEY = base64.b64encode(bytes(_TEST_KEY.public_key)).decode()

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
    "ERP_SEAL_PUBLIC_KEY": TEST_SEAL_PUBLIC_KEY,
    "TELEGRAM_BOT_TOKEN": "test-bot",
    "TELEGRAM_WEBHOOK_SECRET": "test-webhook",
    "TELEGRAM_BOT_USERNAME": "helpmebunk_test_bot",
    "ERP_CREDENTIAL_MODE": "token_only",
    # worker-erp (WorkerErpSettings). Fake hosts: tests never reach an ERP (hard rule 2).
    "ERP_SEAL_PRIVATE_KEY": TEST_SEAL_PRIVATE_KEY,
    "ERP_AUTH_URL": "http://erp-auth.test",
    "ERP_API_URL": "http://erp-api.test",
    "ERP_TOKEN_TTL_SECONDS": "3300",
}


@pytest.fixture(autouse=True)
def fake_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    for key, value in FAKE_ENV.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    get_worker_erp_settings.cache_clear()
    yield FAKE_ENV
    get_settings.cache_clear()
    get_worker_erp_settings.cache_clear()


@pytest.fixture(autouse=True)
def reset_structlog() -> Iterator[None]:
    """`configure_logging()` binds structlog to the current stdout, which `capsys`
    closes after the test; later tests that log would write to a closed file."""
    yield
    structlog.reset_defaults()
