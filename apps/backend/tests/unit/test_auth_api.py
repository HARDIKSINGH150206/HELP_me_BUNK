"""Auth checks that need no Postgres or Redis: input rules, Origin, missing session."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import APIRouter, FastAPI

from app.api.deps import CurrentSession
from app.core.security import sign
from app.core.sessions import COOKIE_NAME
from app.main import create_app
from tests.conftest import FAKE_ENV

ORIGIN = FAKE_ENV["APP_ORIGIN"]
REGISTER = "/api/v1/auth/register"


def _app() -> FastAPI:
    app = create_app()
    router = APIRouter()

    @router.get("/whoami")
    async def whoami(session: CurrentSession) -> dict[str, str]:
        return {"user_id": str(session.user_id)}

    @router.post("/echo")
    async def echo() -> dict[str, str]:
        return {"ok": "yes"}

    app.include_router(router, prefix="/api/v1/test")
    return app


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=_app())
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as c:
        yield c


def _body(**overrides: str) -> dict[str, Any]:
    body = {
        "username": "student_1",
        "email": "student@example.test",
        "password": "a-long-test-passphrase",
        "password_confirm": "a-long-test-passphrase",
    }
    return body | overrides


async def _field_errors(client: httpx.AsyncClient, body: dict[str, Any]) -> dict[str, str]:
    resp = await client.post(REGISTER, json=body, headers={"Origin": ORIGIN})
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    fields: dict[str, str] = error["fields"]
    return fields


async def test_common_password_rejected(client: httpx.AsyncClient) -> None:  # AUTH-03
    body = _body(password="password1", password_confirm="password1")
    assert await _field_errors(client, body) == {"password": "breached"}


async def test_short_password_rejected(client: httpx.AsyncClient) -> None:  # AUTH-03
    body = _body(password="x7Kq2pL", password_confirm="x7Kq2pL")
    assert await _field_errors(client, body) == {"password": "string_too_short"}


async def test_long_password_rejected(client: httpx.AsyncClient) -> None:  # AUTH-03
    long = "x7Kq2pL!" * 17  # 136 chars
    body = _body(password=long, password_confirm=long)
    assert (await _field_errors(client, body))["password"] == "string_too_long"


async def test_password_equal_to_username_rejected(client: httpx.AsyncClient) -> None:  # AUTH-03
    body = _body(username="quiet_owl_77", password="Quiet_Owl_77", password_confirm="Quiet_Owl_77")
    assert await _field_errors(client, body) == {"password": "same_as_username"}


async def test_password_confirm_must_match(client: httpx.AsyncClient) -> None:  # AUTH-01
    body = _body(password_confirm="a-long-test-passphrasf")
    assert await _field_errors(client, body) == {"password_confirm": "mismatch"}


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("username", "ab", "string_too_short"),
        ("username", "a" * 33, "string_too_long"),
        ("username", "bad-name", "username_chars"),
        ("email", "not-an-email", "email_invalid"),
        ("email", "a@" + "b" * 250 + ".in", "string_too_long"),
    ],
)
async def test_field_rules(  # SRS 6.2
    client: httpx.AsyncClient, field: str, value: str, error: str
) -> None:
    assert (await _field_errors(client, _body(**{field: value})))[field] == error


async def test_unknown_fields_rejected(client: httpx.AsyncClient) -> None:  # SRS 6.2
    fields = await _field_errors(client, _body(is_admin="true"))
    assert fields == {"is_admin": "extra_forbidden"}


async def test_foreign_origin_is_forbidden(client: httpx.AsyncClient) -> None:  # AUTH-11
    resp = await client.post("/api/v1/test/echo", headers={"Origin": "https://evil.example"})
    assert resp.status_code == 403
    assert resp.json() == {"error": {"code": "FORBIDDEN", "message": "You can't do that."}}


async def test_missing_origin_is_forbidden(client: httpx.AsyncClient) -> None:  # AUTH-11
    resp = await client.post("/api/v1/test/echo")
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN"
    assert "x-request-id" in resp.headers


async def test_matching_origin_passes(client: httpx.AsyncClient) -> None:  # AUTH-11
    resp = await client.post("/api/v1/test/echo", headers={"Origin": ORIGIN})
    assert resp.status_code == 200


async def test_reads_need_no_origin(client: httpx.AsyncClient) -> None:  # AUTH-11
    assert (await client.get("/api/v1/health")).status_code == 200


async def test_telegram_webhook_is_exempt(client: httpx.AsyncClient) -> None:  # AUTH-11, BOT-03
    # No Origin header, as Telegram sends: the route's own secret check answers, not the
    # Origin check. An authentic but unreadable body is a 200 and touches no Redis.
    headers = {"X-Telegram-Bot-Api-Secret-Token": FAKE_ENV["TELEGRAM_WEBHOOK_SECRET"]}
    resp = await client.post("/api/v1/telegram/webhook", json={}, headers=headers)
    assert resp.status_code == 200


async def test_protected_route_needs_a_session(client: httpx.AsyncClient) -> None:  # AUTHZ-01
    resp = await client.get("/api/v1/test/whoami")
    assert resp.status_code == 401
    assert resp.json() == {"error": {"code": "AUTH_REQUIRED", "message": "Please log in."}}


async def test_forged_cookie_is_no_session(client: httpx.AsyncClient) -> None:  # AUTHZ-01
    forged = sign("some-session-id", "not-the-server-secret-" + "x" * 20)
    resp = await client.get("/api/v1/test/whoami", headers={"Cookie": f"{COOKIE_NAME}={forged}"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "AUTH_REQUIRED"


async def test_logout_needs_a_session(client: httpx.AsyncClient) -> None:  # AUTHZ-01
    resp = await client.post("/api/v1/auth/logout", headers={"Origin": ORIGIN})
    assert resp.status_code == 401
