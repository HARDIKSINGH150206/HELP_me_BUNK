"""Password reset against real Postgres and Redis, with a fake queue and mailer
(SRS AUTH-10, AUTH-07; DECISIONS A-40)."""

import re
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.queue import get_queue
from app.jobs.email import send_password_reset
from app.services.password_reset import SUBJECT
from tests.integration.conftest import FakeClock
from tests.integration.test_auth import (
    ORIGIN,
    PASSWORD,
    _app,
    _login,
    _register,
    _user,
    _whoami,
    audit_rows,
    ip_hash,
)

pytestmark = pytest.mark.integration

NEW_PASSWORD = "another-long-passphrase"
EMAIL = "student_1@example.test"


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple[Any, ...]]] = []

    async def enqueue_job(self, function: str, *args: Any) -> None:
        self.jobs.append((function, args))


class FakeMailer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    async def send(self, to: str, subject: str, body: str) -> None:
        self.sent.append((to, subject, body))


@pytest.fixture
def queue() -> FakeQueue:
    return FakeQueue()


@pytest.fixture
def mailer() -> FakeMailer:
    return FakeMailer()


@pytest.fixture
async def app(
    engine: AsyncEngine, redis: Redis, fake_clock: FakeClock, queue: FakeQueue
) -> FastAPI:
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users CASCADE"))
    app = _app(engine, redis)
    app.dependency_overrides[get_queue] = lambda: queue
    return app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="https://test", headers={"Origin": ORIGIN}
    ) as c:
        yield c


async def _request(client: httpx.AsyncClient, email: str = EMAIL) -> httpx.Response:
    return await client.post("/api/v1/auth/password-reset/request", json={"email": email})


async def _confirm(
    client: httpx.AsyncClient, token: str, password: str = NEW_PASSWORD
) -> httpx.Response:
    body = {"token": token, "password": password, "password_confirm": password}
    return await client.post("/api/v1/auth/password-reset/confirm", json=body)


async def _run_jobs(
    queue: FakeQueue, engine: AsyncEngine, redis: Redis, mailer: FakeMailer
) -> None:
    """Do what worker-bot would do with each queued job."""
    ctx = {"engine": engine, "app_redis": redis, "mailer": mailer, "app_origin": ORIGIN}
    for function, args in queue.jobs:
        assert function == "send_password_reset"
        await send_password_reset(ctx, *args)
    queue.jobs.clear()


def _token(mailer: FakeMailer) -> str:
    _, _, body = mailer.sent[-1]
    match = re.search(r"https?://\S+", body)
    assert match is not None
    link = urlsplit(match.group())
    assert f"{link.scheme}://{link.netloc}" == ORIGIN
    assert link.path == "/reset"
    return parse_qs(link.query)["token"][0]


async def _reset_link(
    client: httpx.AsyncClient,
    queue: FakeQueue,
    engine: AsyncEngine,
    redis: Redis,
    mailer: FakeMailer,
) -> str:
    assert (await _request(client)).status_code == 202
    await _run_jobs(queue, engine, redis, mailer)
    return _token(mailer)


async def test_unknown_email_gets_202_and_nothing_is_sent(  # AUTH-10, AUTH-05
    client: httpx.AsyncClient, queue: FakeQueue
) -> None:
    await _register(client)
    unknown = await _request(client, "nobody@example.test")
    known = await _request(client)
    assert unknown.status_code == known.status_code == 202
    assert unknown.content == known.content == b""
    assert queue.jobs == [("send_password_reset", queue.jobs[0][1])]  # only the known email


async def test_reset_flow(  # AUTH-10
    client: httpx.AsyncClient,
    queue: FakeQueue,
    engine: AsyncEngine,
    redis: Redis,
    mailer: FakeMailer,
) -> None:
    await _register(client)
    old_cookie = client.cookies.get("hmb_session")
    assert old_cookie is not None

    token = await _reset_link(client, queue, engine, redis, mailer)
    ((to, subject, body),) = mailer.sent
    assert (to, subject) == (EMAIL, SUBJECT)
    assert "student_1" not in body  # only the link, no other account data
    assert token not in str(await redis.keys("*"))  # only its hash is stored

    resp = await _confirm(client, token)
    assert resp.status_code == 204
    assert (await _whoami(client, old_cookie)).status_code == 401  # sessions ended
    assert (await _login(client, password=PASSWORD)).status_code == 401
    assert (await _login(client, password=NEW_PASSWORD)).status_code == 200

    user_id = (await _user(engine, "student_1")).id
    h = ip_hash("127.0.0.1")  # httpx.ASGITransport's default client address
    assert ("password_reset", user_id, h) in await audit_rows(engine)  # ACC-04


async def test_token_is_single_use(  # AUTH-10
    client: httpx.AsyncClient,
    queue: FakeQueue,
    engine: AsyncEngine,
    redis: Redis,
    mailer: FakeMailer,
) -> None:
    await _register(client)
    token = await _reset_link(client, queue, engine, redis, mailer)
    assert (await _confirm(client, token)).status_code == 204
    resp = await _confirm(client, token, "yet-another-passphrase")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "RESET_TOKEN_INVALID"


async def test_unknown_token(client: httpx.AsyncClient) -> None:  # AUTH-10
    resp = await _confirm(client, "not-a-real-token")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "RESET_TOKEN_INVALID"


async def test_token_expires_after_30_minutes(  # AUTH-10
    client: httpx.AsyncClient,
    queue: FakeQueue,
    engine: AsyncEngine,
    redis: Redis,
    mailer: FakeMailer,
    fake_clock: FakeClock,
) -> None:
    await _register(client)
    first = await _reset_link(client, queue, engine, redis, mailer)
    fake_clock.advance(30 * 60 - 1)
    assert (await _confirm(client, first)).status_code == 204

    second = await _reset_link(client, queue, engine, redis, mailer)
    fake_clock.advance(30 * 60)
    resp = await _confirm(client, second, "yet-another-passphrase")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "RESET_TOKEN_INVALID"


async def test_only_the_latest_link_works(  # AUTH-10, A-40
    client: httpx.AsyncClient,
    queue: FakeQueue,
    engine: AsyncEngine,
    redis: Redis,
    mailer: FakeMailer,
) -> None:
    await _register(client)
    first = await _reset_link(client, queue, engine, redis, mailer)
    second = await _reset_link(client, queue, engine, redis, mailer)
    assert (await _confirm(client, first)).status_code == 400
    assert (await _confirm(client, second)).status_code == 204


async def test_three_emails_per_account_per_hour(  # AUTH-10, A-40
    client: httpx.AsyncClient,
    queue: FakeQueue,
    engine: AsyncEngine,
    redis: Redis,
    mailer: FakeMailer,
    fake_clock: FakeClock,
) -> None:
    await _register(client)
    for _ in range(4):
        assert (await _request(client)).status_code == 202
        await _run_jobs(queue, engine, redis, mailer)
        fake_clock.advance(60)
    assert len(mailer.sent) == 3

    fake_clock.advance(3600 - 4 * 60)  # the first email leaves the hour
    assert (await _request(client)).status_code == 202
    await _run_jobs(queue, engine, redis, mailer)
    assert len(mailer.sent) == 4


async def test_rejected_password_keeps_the_link(  # AUTH-10, AUTH-03
    client: httpx.AsyncClient,
    queue: FakeQueue,
    engine: AsyncEngine,
    redis: Redis,
    mailer: FakeMailer,
) -> None:
    await _register(client)
    token = await _reset_link(client, queue, engine, redis, mailer)
    for password, reason in [
        ("short", "string_too_short"),
        ("password123", "breached"),
        ("student_1", "same_as_username"),
    ]:
        resp = await _confirm(client, token, password)
        assert resp.status_code == 422
        assert resp.json()["error"]["fields"]["password"] == reason
    assert (await _confirm(client, token)).status_code == 204


async def test_confirm_mismatch(client: httpx.AsyncClient) -> None:  # AUTH-10
    body = {"token": "t", "password": NEW_PASSWORD, "password_confirm": NEW_PASSWORD + "x"}
    resp = await client.post("/api/v1/auth/password-reset/confirm", json=body)
    assert resp.status_code == 422
    assert resp.json()["error"]["fields"]["password_confirm"] == "mismatch"


async def test_reset_request_limit_per_ip(client: httpx.AsyncClient) -> None:  # AUTH-07
    for i in range(10):
        assert (await _request(client, f"nobody_{i}@example.test")).status_code == 202
    resp = await _request(client, "nobody_10@example.test")
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "RATE_LIMITED"


async def test_reset_needs_origin(client: httpx.AsyncClient) -> None:  # AUTH-11
    for path, body in [
        ("request", {"email": EMAIL}),
        ("confirm", {"token": "t", "password": NEW_PASSWORD, "password_confirm": NEW_PASSWORD}),
    ]:
        resp = await client.post(
            f"/api/v1/auth/password-reset/{path}", json=body, headers={"Origin": ""}
        )
        assert resp.status_code == 403
