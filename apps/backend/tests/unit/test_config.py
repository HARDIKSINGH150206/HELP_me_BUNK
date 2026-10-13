import pytest
from pydantic import ValidationError

from app.core.config import (
    ApiSettings,
    SchedulerSettings,
    WorkerErpSettings,
    get_settings,
    get_worker_erp_settings,
)


def test_valid_settings_load() -> None:  # SEC-01
    settings = get_settings()
    assert settings.APP_ENV == "dev"
    assert settings.ERP_CREDENTIAL_MODE == "token_only"


@pytest.mark.parametrize("name", ["DATABASE_URL", "SESSION_SECRET", "TELEGRAM_BOT_TOKEN"])
def test_missing_secret_fails(monkeypatch: pytest.MonkeyPatch, name: str) -> None:  # SEC-01
    monkeypatch.delenv(name)
    with pytest.raises(ValidationError) as exc:
        get_settings()
    assert name in str(exc.value)


@pytest.mark.parametrize("value", ["change-me", "CHANGE-ME", "changeme", "placeholder", "", "  "])
def test_placeholder_secret_fails(monkeypatch: pytest.MonkeyPatch, value: str) -> None:  # SEC-01
    monkeypatch.setenv("AUDIT_IP_SALT", value)
    with pytest.raises(ValidationError) as exc:
        get_settings()
    assert "AUDIT_IP_SALT" in str(exc.value)


def test_error_message_hides_the_value(monkeypatch: pytest.MonkeyPatch) -> None:  # SEC-01, rule 6
    monkeypatch.setenv("SESSION_SECRET", "short-but-visible-value")
    with pytest.raises(ValidationError) as exc:
        get_settings()
    assert "SESSION_SECRET" in str(exc.value)
    assert "short-but-visible-value" not in str(exc.value)


def test_short_session_secret_fails(monkeypatch: pytest.MonkeyPatch) -> None:  # SEC-01
    monkeypatch.setenv("SESSION_SECRET", "a" * 31)
    with pytest.raises(ValidationError):
        get_settings()


def test_empty_sentry_dsn_allowed_in_dev_but_placeholder_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # SEC-01
    monkeypatch.setenv("SENTRY_DSN_API", "")
    assert get_settings().SENTRY_DSN_API == ""
    get_settings.cache_clear()
    monkeypatch.setenv("SENTRY_DSN_API", "change-me")
    with pytest.raises(ValidationError):
        get_settings()


@pytest.mark.parametrize("env", ["staging", "production"])
def test_sentry_dsn_required_outside_dev(
    monkeypatch: pytest.MonkeyPatch, env: str
) -> None:  # SEC-01
    monkeypatch.setenv("APP_ENV", env)
    monkeypatch.setenv("SENTRY_DSN_API", "")
    with pytest.raises(ValidationError) as exc:
        get_settings()
    assert "SENTRY_DSN_API" in str(exc.value)
    get_settings.cache_clear()
    monkeypatch.setenv("SENTRY_DSN_API", "https://public@sentry.example.invalid/1")
    assert get_settings().APP_ENV == env


@pytest.mark.parametrize("prefix", ["postgres://", "postgresql://"])
def test_database_url_normalised_to_asyncpg(monkeypatch: pytest.MonkeyPatch, prefix: str) -> None:
    monkeypatch.setenv("DATABASE_URL", prefix + "u:p@db:5432/app")
    assert get_settings().DATABASE_URL == "postgresql+asyncpg://u:p@db:5432/app"


def test_invalid_enum_values_fail(monkeypatch: pytest.MonkeyPatch) -> None:  # SEC-01
    monkeypatch.setenv("ERP_CREDENTIAL_MODE", "maybe")
    with pytest.raises(ValidationError):
        get_settings()


def test_api_settings_have_no_erp_private_key_or_url() -> None:  # ERP-07, rule 4, SEC-05
    fields = set(ApiSettings.model_fields)
    assert "ERP_SEAL_PRIVATE_KEY" not in fields
    assert "ERP_AUTH_URL" not in fields
    assert "ERP_API_URL" not in fields


def test_api_ignores_private_key_in_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # ERP-07, rule 4
    monkeypatch.setenv("ERP_SEAL_PRIVATE_KEY", "test-private")
    assert not hasattr(get_settings(), "ERP_SEAL_PRIVATE_KEY")


def test_api_rejects_malformed_public_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # SEC-01, SEC-05
    monkeypatch.setenv("ERP_SEAL_PUBLIC_KEY", "not-a-key-value")
    with pytest.raises(ValidationError) as exc:
        get_settings()
    assert "ERP_SEAL_PUBLIC_KEY" in str(exc.value)
    assert "not-a-key-value" not in str(exc.value)


def test_worker_erp_settings_load() -> None:  # SEC-05, SYNC-11
    settings = get_worker_erp_settings()
    assert settings.ERP_CREDENTIAL_MODE == "token_only"
    assert settings.ERP_TOKEN_TTL_SECONDS == 3300
    assert settings.ERP_MAX_CONCURRENCY == 5


def test_worker_erp_settings_have_no_public_key() -> None:  # SEC-05
    assert "ERP_SEAL_PUBLIC_KEY" not in WorkerErpSettings.model_fields


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("ERP_SEAL_PRIVATE_KEY", "change-me"),
        ("ERP_SEAL_PRIVATE_KEY", "not-a-key-value"),
        ("ERP_AUTH_URL", "change-me"),
        ("ERP_TOKEN_TTL_SECONDS", "0"),
        ("ERP_TOKEN_TTL_SECONDS", "change-me"),
        ("ERP_CREDENTIAL_MODE", "maybe"),
    ],
)
def test_worker_erp_settings_reject_bad_values(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:  # SEC-01
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError) as exc:
        get_worker_erp_settings()
    assert name in str(exc.value)


def test_scheduler_settings_have_no_keys_or_erp_urls() -> None:  # SEC-05, rule 4; A-50
    assert SchedulerSettings().ERP_CREDENTIAL_MODE == "token_only"
    for name in ("ERP_SEAL_PRIVATE_KEY", "ERP_SEAL_PUBLIC_KEY", "ERP_AUTH_URL", "ERP_API_URL"):
        assert name not in SchedulerSettings.model_fields


@pytest.mark.parametrize("value", ["", "both"])
def test_scheduler_rejects_a_missing_or_unknown_mode(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:  # SEC-01, SYNC-10
    monkeypatch.setenv("ERP_CREDENTIAL_MODE", value)
    with pytest.raises(ValidationError):
        SchedulerSettings()
