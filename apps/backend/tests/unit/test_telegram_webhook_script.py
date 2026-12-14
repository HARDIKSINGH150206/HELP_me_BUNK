"""`make telegram-webhook` (P6-01): setWebhook with the secret, HTTPS only, no token printed."""

import json

import httpx
import pytest

from app.bot.client import TelegramClient, make_http_client
from scripts.telegram_webhook import run, webhook_url

TOKEN = "999:fake-script-token"  # deliberately fake


def test_webhook_url_is_the_api_route() -> None:  # BOT-04
    assert webhook_url("https://bunk.example/") == "https://bunk.example/api/v1/telegram/webhook"


def test_webhook_url_must_be_https() -> None:  # BOT-04: Telegram only delivers to HTTPS
    with pytest.raises(SystemExit):
        webhook_url("http://localhost:5173")


async def test_set_registers_url_secret_and_allowed_updates() -> None:  # BOT-04
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/bot{TOKEN}/setWebhook"
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": True})

    client = TelegramClient(make_http_client(httpx.MockTransport(handler)), TOKEN)
    out = await run("set", client, "https://bunk.example", "hook-secret")
    assert bodies[0]["url"] == "https://bunk.example/api/v1/telegram/webhook"
    assert bodies[0]["secret_token"] == "hook-secret"
    assert bodies[0]["allowed_updates"] == ["message", "callback_query", "my_chat_member"]
    assert TOKEN not in out and "hook-secret" not in out


async def test_info_prints_only_safe_fields() -> None:  # SEC-04
    def handler(_request: httpx.Request) -> httpx.Response:
        info = {"url": "https://bunk.example/x", "pending_update_count": 2, "ip_address": "1.2.3.4"}
        return httpx.Response(200, json={"ok": True, "result": info})

    client = TelegramClient(make_http_client(httpx.MockTransport(handler)), TOKEN)
    out = await run("info", client, "https://bunk.example", "hook-secret")
    assert "pending_update_count: 2" in out
    assert "1.2.3.4" not in out and TOKEN not in out
