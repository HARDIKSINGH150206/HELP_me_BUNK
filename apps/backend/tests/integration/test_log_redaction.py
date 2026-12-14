"""SRS SEC-04 (P8-02): logs never contain passwords, tokens, cookies, ERP responses, roll
numbers or attendance values.

One test runs the whole flow through the real api, worker-erp and worker-bot code: register,
log in, link the ERP through the API and run the worker job against the mock ERP, sync,
read attendance, simulate, export, link Telegram through the webhook, send a password-like
message and /status, log out. Every log line (structlog on stdout and stderr, and the
standard library's loggers at DEBUG) is captured and searched for each sensitive value.
"""

import json
import logging
import os
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from arq.jobs import Job
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.api.telegram import SECRET_HEADER
from app.core.config import ApiSettings, get_settings
from app.core.erp_token import token_key
from app.core.logging import configure_logging
from app.core.queue import DEFAULT_QUEUE, ERP_QUEUE, get_queue
from app.core.redis import get_redis
from app.core.sessions import COOKIE_NAME
from app.db.models import User
from app.db.session import get_db
from app.jobs import bot as bot_jobs
from app.jobs import erp as erp_jobs
from app.main import create_app
from tests.conftest import FAKE_ENV

pytestmark = pytest.mark.integration

ORIGIN = FAKE_ENV["APP_ORIGIN"]
APP_PASSWORD = "app-pass-Zq81-not-in-logs"  # invented
ERP_USERNAME = "test0001"  # the mock ERP's username, which is also the roll number (auid)
ERP_PASSWORD = "mock-password"  # the mock ERP's fixed fake password (A-44)
ERP_STUDENT_ID = "2001"  # the mock's student id (A-33: never logged)
PASSWORD_MESSAGE = f"{ERP_USERNAME} hunter2-in-chat"  # BOT-13
CHAT = 9_100_001


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_message(
        self, chat_id: int, text: str, reply_markup: Any = None
    ) -> dict[str, Any]:
        self.sent.append(text)
        return {}

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        return None


@pytest.fixture
async def queue(redis: Redis) -> AsyncIterator[ArqRedis]:
    pool = await create_pool(
        RedisSettings.from_dsn(os.environ["TEST_REDIS_URL"]), default_queue_name=DEFAULT_QUEUE
    )
    yield pool
    await pool.aclose()


@pytest.fixture(autouse=True)
async def clean(engine: AsyncEngine) -> AsyncIterator[None]:
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users CASCADE"))
    yield
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users CASCADE"))


@pytest.fixture
def api(engine: AsyncEngine, redis: Redis, queue: ArqRedis) -> FastAPI:
    app = create_app()

    async def db() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    def settings() -> ApiSettings:
        return get_settings().model_copy(update={"ERP_CREDENTIAL_MODE": "token_only"})

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_redis] = lambda: redis
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_settings] = settings
    return app


def client(app: FastAPI, **headers: str) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=("192.0.2.7", 50000))
    return httpx.AsyncClient(transport=transport, base_url="https://test", headers=headers)


async def queued_args(queue: ArqRedis, job_id: str) -> tuple[Any, ...]:
    info = await Job(job_id, queue, _queue_name=ERP_QUEUE).info()
    assert info is not None
    return tuple(info.args)


def update(update_id: int, text_: str) -> dict[str, Any]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": 1,
            "chat": {"id": CHAT, "type": "private"},
            "from": {"id": CHAT},
            "text": text_,
        },
    }


async def test_full_flow_logs_nothing_sensitive(  # SEC-04
    api: FastAPI,
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    ctx: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_logging(logging.DEBUG)
    caplog.set_level(logging.DEBUG)
    ctx["redis"] = queue
    telegram = FakeTelegram()

    async with client(api, Origin=ORIGIN) as web:
        # Account and session.
        body = {
            "username": "student_9",
            "email": "s9@example.test",
            "password": APP_PASSWORD,
            "password_confirm": APP_PASSWORD,
        }
        assert (await web.post("/api/v1/auth/register", json=body)).status_code == 201
        login = await web.post(
            "/api/v1/auth/login", json={"username": "student_9", "password": APP_PASSWORD}
        )
        assert login.status_code == 200
        cookie = login.cookies.get(COOKIE_NAME) or web.cookies.get(COOKIE_NAME)
        assert cookie
        async with AsyncSession(engine) as db:
            user_id = await db.scalar(select(User.id).where(User.username == "student_9"))
        assert isinstance(user_id, uuid.UUID)

        # ERP link through the API, then the worker job against the mock ERP.
        link = await web.post(
            "/api/v1/erp/link",
            json={"erp_username": ERP_USERNAME, "erp_password": ERP_PASSWORD, "consent": True},
        )
        assert link.status_code == 202
        link_job = link.json()["job_id"]
        args = await queued_args(queue, link_job)
        ciphertext = args[3]
        await erp_jobs.link_erp(ctx, *args)
        raw_token = await redis.get(token_key(user_id))
        assert raw_token is not None
        erp_token = json.loads(raw_token)["token"]

        # A manual sync.
        sync = await web.post("/api/v1/sync")
        assert sync.status_code == 202
        await erp_jobs.sync_user(ctx, *(await queued_args(queue, sync.json()["job_id"])))

        # Reads, simulate and export.
        attendance = (await web.get("/api/v1/attendance")).json()
        assert attendance["subjects"]
        for path in ("/api/v1/attendance/semester", "/api/v1/calendar/today", "/api/v1/me/export"):
            assert (await web.get(path)).status_code == 200
        subject_id = attendance["subjects"][0]["subject_id"]
        simulated = await web.post(
            "/api/v1/attendance/simulate", json={"subject_id": subject_id, "count": 1}
        )
        assert simulated.status_code == 200

        # Telegram: a deep link, then /start through the webhook and worker-bot.
        deep_link = (await web.post("/api/v1/telegram/link")).json()["deep_link"]
        code = deep_link.rsplit("=", 1)[1]

    bot_ctx = {
        "engine": engine,
        "app_redis": redis,
        "telegram": telegram,
        "app_origin": ORIGIN,
        "tz": "Asia/Kolkata",
        "redis": queue,
        "mode": "token_only",
    }
    secret = {SECRET_HEADER: FAKE_ENV["TELEGRAM_WEBHOOK_SECRET"]}
    async with client(api, **secret) as tg:
        for i, text_ in enumerate((f"/start {code}", PASSWORD_MESSAGE, "/status"), start=1):
            assert (
                await tg.post("/api/v1/telegram/webhook", json=update(i, text_))
            ).status_code == 200
            job = await Job(f"tg-update:{i}", queue, _queue_name=DEFAULT_QUEUE).info()
            assert job is not None
            await bot_jobs.handle_update(bot_ctx, *job.args)
    assert any(t.startswith("Connected!") for t in telegram.sent)
    assert any("looks like you sent a password" in t for t in telegram.sent)
    assert any(t.startswith("Attendance") for t in telegram.sent)

    async with client(api, Origin=ORIGIN) as web:
        web.cookies.set(COOKIE_NAME, cookie)
        assert (await web.post("/api/v1/auth/logout")).status_code == 204

    captured = capsys.readouterr()
    logs = "\n".join((captured.out, captured.err, caplog.text))

    # The capture works: the flow's own events are there.
    for event in ("erp_job_succeeded", "telegram_update_queued", "bot_update_handled"):
        assert event in logs, event

    sensitive: dict[str, str] = {
        "app password": APP_PASSWORD,
        "ERP password": ERP_PASSWORD,
        "ERP token": erp_token,
        "session cookie": cookie,
        "sealed ERP password": ciphertext if isinstance(ciphertext, str) else ciphertext.hex(),
        "Telegram bot token": FAKE_ENV["TELEGRAM_BOT_TOKEN"],
        "webhook secret": FAKE_ENV["TELEGRAM_WEBHOOK_SECRET"],
        "Telegram link code": code,
        "password-like chat message": "hunter2-in-chat",
        "roll number (ERP username)": ERP_USERNAME,
    }
    for s in attendance["subjects"]:
        sensitive[f"{s['course_code']} P/T"] = f"{s['present']}/{s['total']}"
        if s["percent_tenths"] is not None:
            sensitive[f"{s['course_code']} percent"] = s["percent"]
    leaks = [name for name, value in sensitive.items() if value and value in logs]
    assert leaks == [], f"sensitive values in the logs: {leaks}"

    # ERP internal identifiers (A-33) and attendance counts as log fields.
    assert not re.search(rf"\b{ERP_STUDENT_ID}\b", logs)
    for key in ("password", "token", "cookie", "secret", "erp_user_id", "erp_student_id"):
        assert f'"{key}"' not in logs, key
    assert not re.search(r'"(present|total|percent|percent_tenths)":', logs)
