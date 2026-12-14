"""Sentry scrubbing (SRS SEC-04; ARCHITECTURE §15; A-78) and the bot reply timing (PERF-02)."""

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import sentry_sdk
from fastapi import Request
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from app.core.monitoring import FILTERED, init_sentry, scrub_event
from app.main import create_app
from tests.conftest import FAKE_ENV

SECRET = "hunter2-very-secret"


def test_scrub_event_removes_what_sec04_forbids() -> None:  # SEC-04
    event: dict[str, Any] = {
        "request": {
            "method": "POST",
            "url": "https://bunk.example/api/v1/erp/link?auid=test0001",
            "query_string": "auid=test0001",
            "data": {"erp_password": SECRET},
            "cookies": {"hmb_session": SECRET},
            "headers": {
                "Cookie": f"hmb_session={SECRET}",
                "Authorization": f"Bearer {SECRET}",
                "X-Telegram-Bot-Api-Secret-Token": SECRET,
                "User-Agent": "Mozilla/5.0",
            },
        },
        "user": {"id": "u1", "ip_address": "192.0.2.1", "email": "s@example.test"},
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": f"bad password {SECRET}",
                    "stacktrace": {"frames": [{"function": "f", "vars": {"password": SECRET}}]},
                }
            ]
        },
        "breadcrumbs": {
            "values": [
                {
                    "category": "httplib",
                    "data": {"url": f"https://api.telegram.org/bot{SECRET}/sendMessage"},
                },
                {"category": "query", "data": {"present": 26, "total": 35, "text": SECRET}},
            ]
        },
        "extra": {"token": SECRET, "percent": "74.3", "chat_id": 42},
        "logentry": {"message": f"login {SECRET}"},
    }
    out = json.dumps(scrub_event(event))
    assert SECRET not in out
    assert "test0001" not in out and "192.0.2.1" not in out and "s@example.test" not in out
    assert '"present": 26' not in out and "74.3" not in out
    assert event["request"]["url"] == "https://bunk.example/api/v1/erp/link"
    assert event["request"]["headers"] == {"User-Agent": "Mozilla/5.0"}
    assert event["exception"]["values"][0]["type"] == "ValueError"  # still debuggable
    assert event["exception"]["values"][0]["value"] == FILTERED
    assert event["breadcrumbs"]["values"][0]["data"]["url"] == "https://api.telegram.org"


def test_sentry_is_off_without_a_dsn() -> None:  # ARCH §15: dev needs no account
    assert init_sentry("", "dev", "api") is False


class Captured(Transport):
    def __init__(self, options: Any = None) -> None:
        super().__init__(options)
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)


@pytest.fixture
def captured() -> Iterator[Captured]:
    transport = Captured()
    assert init_sentry("https://public@sentry.example.invalid/1", "staging", "api")
    sentry_sdk.get_client().transport = transport
    yield transport
    sentry_sdk.get_client().close()
    sentry_sdk.init()  # back to the no-op client


async def test_a_crash_reaches_sentry_without_secrets(captured: Captured) -> None:  # SEC-04
    app = create_app()

    async def boom(request: Request) -> None:
        password = SECRET  # a local variable that must not be sent
        raise RuntimeError(f"failed for {password}")

    app.add_api_route("/api/v1/test/boom", boom, methods=["POST"])
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        response = await client.post(
            f"/api/v1/test/boom?token={SECRET}",
            json={"password": SECRET},
            headers={
                "Origin": FAKE_ENV["APP_ORIGIN"],
                "Cookie": f"hmb_session={SECRET}",
                "Authorization": f"Bearer {SECRET}",
            },
        )
    assert response.status_code == 500
    sentry_sdk.flush()
    events = [
        item.payload.json
        for env in captured.envelopes
        for item in env.items
        if item.type == "event" and item.payload.json is not None
    ]
    assert events, "the crash should be reported"
    sent = json.dumps(events)
    assert SECRET not in sent
    assert "RuntimeError" in sent
    assert events[0]["tags"]["component"] == "api"


async def test_bot_logs_the_reply_time(capsys: pytest.CaptureFixture[str]) -> None:  # PERF-02
    from app.core.logging import configure_logging
    from app.jobs.bot import handle_update

    class FakeTelegram:
        async def answer_callback_query(self, *_: Any, **__: Any) -> None:
            return None

    configure_logging()
    # An expired button: answered at once, no database needed.
    msg = {"message_id": 1, "date": 1, "chat": {"id": 1, "type": "private"}}
    raw = {"update_id": 7, "callback_query": {"id": "c", "from": {"id": 1}, "message": msg}}
    ctx = {
        "telegram": FakeTelegram(),
        "engine": None,
        "app_redis": None,
        "app_origin": "x",
        "tz": "Asia/Kolkata",
    }
    from app.core import clock

    await handle_update(ctx, raw, clock.now() - 0.25)
    lines = capsys.readouterr().out.splitlines()
    line = next(x for x in lines if "bot_update_handled" in x)
    assert json.loads(line)["reply_ms"] >= 250
