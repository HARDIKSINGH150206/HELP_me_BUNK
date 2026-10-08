import base64
import stat
from pathlib import Path

import pytest
from nacl.public import PrivateKey

from app.core.config import ApiSettings, WorkerErpSettings
from scripts.env_dev import FAKE_TELEGRAM_BOT_TOKEN, run
from scripts.keys import generate_key_pair

EXAMPLE = Path(__file__).resolve().parents[4] / ".env.example"


def _read(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text().splitlines():
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            values[name] = value
    return values


def test_creates_env_that_the_api_accepts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # SEC-01
    env = tmp_path / ".env"
    assert run(EXAMPLE, env) == 0

    values = _read(env)
    assert values["APP_ENV"] == "dev"
    assert values["APP_ORIGIN"] == "http://localhost:5173"
    assert values["ERP_CREDENTIAL_MODE"] == "token_only"
    assert values["ERP_TOKEN_TTL_SECONDS"] == "3300"  # provisional until P1-06
    assert values["TELEGRAM_BOT_TOKEN"] == FAKE_TELEGRAM_BOT_TOKEN
    assert values["SENTRY_DSN_API"] == ""
    assert stat.S_IMODE(env.stat().st_mode) == 0o600

    # What compose hands the api must pass the real settings validation.
    for name in ApiSettings.model_fields:
        if name in values:
            monkeypatch.setenv(name, values[name])
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@postgres:5432/db")
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/0")
    ApiSettings()

    # And what it hands worker-erp; compose fixes the ERP URLs to the mock.
    for name in WorkerErpSettings.model_fields.keys() - ApiSettings.model_fields.keys():
        if name in values:
            monkeypatch.setenv(name, values[name])
    monkeypatch.setenv("ERP_AUTH_URL", "http://mock-erp:8100")
    monkeypatch.setenv("ERP_API_URL", "http://mock-erp:8100")
    WorkerErpSettings()


def test_never_overwrites_a_value_already_set(tmp_path: Path) -> None:  # SEC-01
    env = tmp_path / ".env"
    env.write_text(
        "POSTGRES_PORT=55432\n"
        "POSTGRES_PASSWORD=mine\n"
        "SESSION_SECRET=change-me\n"
        "APP_ORIGIN=\n"
        "# APP_ENV=production\n"
    )
    assert run(EXAMPLE, env) == 0

    values = _read(env)
    assert values["POSTGRES_PORT"] == "55432"
    assert values["POSTGRES_PASSWORD"] == "mine"
    assert values["SESSION_SECRET"] not in ("", "change-me")
    assert values["APP_ORIGIN"] == "http://localhost:5173"
    assert "# APP_ENV=production" in env.read_text()


def test_second_run_changes_nothing(tmp_path: Path) -> None:  # SEC-01
    env = tmp_path / ".env"
    run(EXAMPLE, env)
    first = env.read_text()
    run(EXAMPLE, env)
    assert env.read_text() == first


def test_prints_names_never_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:  # rule 6
    env = tmp_path / ".env"
    run(EXAMPLE, env)
    out = capsys.readouterr()
    printed = out.out + out.err
    assert "SESSION_SECRET" in printed
    for value in _read(env).values():
        if len(value) >= 8:
            assert value not in printed


def test_generates_a_matching_sealed_box_key_pair(tmp_path: Path) -> None:  # SEC-05
    env = tmp_path / ".env"
    run(EXAMPLE, env)
    values = _read(env)
    private = PrivateKey(base64.b64decode(values["ERP_SEAL_PRIVATE_KEY"]))
    assert base64.b64decode(values["ERP_SEAL_PUBLIC_KEY"]) == bytes(private.public_key)


def test_leaves_a_half_set_key_pair_alone(tmp_path: Path) -> None:  # SEC-05
    public, _ = generate_key_pair()
    env = tmp_path / ".env"
    env.write_text(f"ERP_SEAL_PUBLIC_KEY={public}\nERP_SEAL_PRIVATE_KEY=change-me\n")
    run(EXAMPLE, env)
    values = _read(env)
    assert values["ERP_SEAL_PUBLIC_KEY"] == public
    assert values["ERP_SEAL_PRIVATE_KEY"] == "change-me"


@pytest.mark.parametrize("app_env", ["staging", "production"])
def test_refuses_a_non_dev_env(tmp_path: Path, app_env: str) -> None:  # SEC-01
    env = tmp_path / ".env"
    env.write_text(f"APP_ENV={app_env}\nSESSION_SECRET=change-me\n")
    before = env.read_text()
    assert run(EXAMPLE, env) == 1
    assert env.read_text() == before


def test_warns_about_url_unsafe_postgres_values_without_changing_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:  # SEC-01, rule 6
    env = tmp_path / ".env"
    env.write_text("POSTGRES_PASSWORD=pa@ss:word\n")
    assert run(EXAMPLE, env) == 0
    assert _read(env)["POSTGRES_PASSWORD"] == "pa@ss:word"
    err = capsys.readouterr().err
    assert "POSTGRES_PASSWORD" in err
    assert "pa@ss:word" not in err
