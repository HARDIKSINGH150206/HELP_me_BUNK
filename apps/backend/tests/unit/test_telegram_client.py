"""TelegramClient over httpx.MockTransport (A-16). The token never leaves the URL."""

import json
import logging
from collections.abc import Callable

import httpx
import pytest

from app.bot.client import (
    TelegramBlocked,
    TelegramClient,
    TelegramError,
    TelegramRateLimited,
    TelegramUnavailable,
    make_http_client,
)

TOKEN = "123456:fake-test-token-value"  # deliberately fake


def client(handler: Callable[[httpx.Request], httpx.Response]) -> TelegramClient:
    return TelegramClient(make_http_client(httpx.MockTransport(handler)), TOKEN)


def ok(result: object = True) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


async def test_send_message_posts_html_to_the_method() -> None:  # A-16, A-60
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return ok({"message_id": 7})

    result = await client(handler).send_message(42, "hi", {"inline_keyboard": []})
    assert result == {"message_id": 7}
    assert seen[0].url.path == f"/bot{TOKEN}/sendMessage"
    body = json.loads(seen[0].content)
    assert body["chat_id"] == 42 and body["text"] == "hi"
    assert body["parse_mode"] == "HTML"
    assert body["reply_markup"] == {"inline_keyboard": []}


async def test_long_text_is_cut_to_the_bot_api_limit() -> None:  # A-16
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return ok({})

    await client(handler).send_message(1, "x" * 5000)
    assert len(str(bodies[0]["text"])) == 4096


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (
            403,
            {"ok": False, "description": "Forbidden: bot was blocked by the user"},
            TelegramBlocked,
        ),
        (400, {"ok": False, "description": "Bad Request: chat not found"}, TelegramError),
        (502, None, TelegramUnavailable),
        (200, {"ok": False, "description": "odd"}, TelegramError),
    ],
)
async def test_errors_are_typed(status: int, body: object, error: type[Exception]) -> None:  # A-16
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body) if body is not None else httpx.Response(status)

    with pytest.raises(error) as caught:
        await client(handler).send_message(1, "x")
    assert type(caught.value) is error


async def test_rate_limit_carries_retry_after() -> None:  # A-16
    def handler(_request: httpx.Request) -> httpx.Response:
        body = {"ok": False, "error_code": 429, "parameters": {"retry_after": 17}}
        return httpx.Response(429, json=body)

    with pytest.raises(TelegramRateLimited) as caught:
        await client(handler).answer_callback_query("cb")
    assert caught.value.retry_after == 17


async def test_network_error_hides_the_token(caplog: pytest.LogCaptureFixture) -> None:  # SEC-04
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    caplog.set_level(logging.DEBUG)
    with pytest.raises(TelegramUnavailable) as caught:
        await client(handler).send_message(1, "x")
    exc = caught.value
    assert TOKEN not in str(exc) and TOKEN not in repr(exc)
    assert exc.__context__ is None and exc.__cause__ is None
    assert TOKEN not in caplog.text


async def test_errors_never_carry_the_token() -> None:  # SEC-04
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"ok": False, "description": "Bad Request"})

    with pytest.raises(TelegramError) as caught:
        await client(handler).edit_message_text(1, 2, "x")
    assert TOKEN not in str(caught.value)
    assert caught.value.method == "editMessageText"


def test_httpx_request_logging_is_off() -> None:  # SEC-04: httpx logs full URLs at INFO
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING


async def test_set_webhook_sends_secret_and_allowed_updates() -> None:  # BOT-04
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/setWebhook")
        bodies.append(json.loads(request.content))
        return ok()

    await client(handler).set_webhook("https://app.example/hook", "s3", ["message"])
    assert bodies[0]["secret_token"] == "s3"
    assert bodies[0]["allowed_updates"] == ["message"]
