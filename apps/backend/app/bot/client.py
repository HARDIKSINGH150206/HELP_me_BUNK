"""Thin Telegram Bot API client over HTTPX (A-16; ARCHITECTURE §5 `bot/`).

One `httpx.AsyncClient` per process (`make_http_client`). The bot token is part
of every request URL (`/bot<token>/<method>`), so neither a URL nor an httpx
exception may reach a log or an exception chain (CLAUDE.md hard rule 6): errors
name the method only, and are raised outside the `except` block that caught the
httpx error so they carry no `__context__`.
"""

import logging
from typing import Any

import httpx
import structlog

API_BASE = "https://api.telegram.org"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
MAX_TEXT = 4096  # Bot API limit for message text

# httpx logs "HTTP Request: POST <full URL>" at INFO, and the URL holds the token.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

log = structlog.get_logger()


class TelegramError(Exception):
    """A failed Bot API call. Carries the method, HTTP status and Telegram's
    description, never the URL or token."""

    def __init__(self, method: str, status: int | None, description: str = "") -> None:
        super().__init__(f"telegram {method} failed (status {status})")
        self.method = method
        self.status = status
        self.description = description


class TelegramBlocked(TelegramError):
    """403: the user blocked the bot or deleted the chat (BOT-20, handled in P6-05)."""


class TelegramRateLimited(TelegramError):
    """429: Telegram asks us to wait `retry_after` seconds."""

    def __init__(self, method: str, retry_after: int) -> None:
        super().__init__(method, 429, "Too Many Requests")
        self.retry_after = retry_after


class TelegramUnavailable(TelegramError):
    """Network error, timeout, 5xx or an unreadable body: worth retrying later."""


def make_http_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT, follow_redirects=False, verify=True, transport=transport
    )


class TelegramClient:
    def __init__(self, http: httpx.AsyncClient, token: str, api_base: str = API_BASE) -> None:
        self._http = http
        self._token = token
        self._base = api_base.rstrip("/")

    async def send_message(
        self, chat_id: int, text: str, reply_markup: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """sendMessage in HTML parse mode (UI-UX §6.2). Callers escape every value that
        isn't ours (subject names, holiday names) with `bot.templates.esc` (A-60)."""
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:MAX_TEXT],
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self._as_dict(await self._call("sendMessage", payload))

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text[:MAX_TEXT],
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        await self._call("editMessageText", payload)

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text is not None:
            payload["text"] = text
        await self._call("answerCallbackQuery", payload)

    async def set_webhook(
        self, url: str, secret_token: str, allowed_updates: list[str], max_connections: int = 40
    ) -> None:
        await self._call(
            "setWebhook",
            {
                "url": url,
                "secret_token": secret_token,
                "allowed_updates": allowed_updates,
                "max_connections": max_connections,
            },
        )

    async def delete_webhook(self) -> None:
        await self._call("deleteWebhook", {"drop_pending_updates": False})

    async def get_webhook_info(self) -> dict[str, Any]:
        return self._as_dict(await self._call("getWebhookInfo", {}))

    async def _call(self, method: str, payload: dict[str, Any]) -> Any:
        failed = False
        try:
            response = await self._http.post(
                f"{self._base}/bot{self._token}/{method}", json=payload
            )
        except httpx.HTTPError:
            failed = True
        if failed:
            log.warning("telegram_unavailable", method=method)
            raise TelegramUnavailable(method, None)

        body: Any = None
        try:
            body = response.json()
        except ValueError:
            pass
        ok = isinstance(body, dict) and body.get("ok") is True
        if ok and 200 <= response.status_code < 300:
            return body.get("result")

        description = body.get("description", "") if isinstance(body, dict) else ""
        description = str(description)[:200]
        status = response.status_code
        log.warning("telegram_error", method=method, status=status)
        if status == 403:
            raise TelegramBlocked(method, status, description)
        if status == 429:
            params = body.get("parameters") if isinstance(body, dict) else None
            retry = params.get("retry_after") if isinstance(params, dict) else None
            raise TelegramRateLimited(method, retry if isinstance(retry, int) else 5)
        if status >= 500 or body is None:
            raise TelegramUnavailable(method, status, description)
        raise TelegramError(method, status, description)

    @staticmethod
    def _as_dict(result: Any) -> dict[str, Any]:
        return result if isinstance(result, dict) else {}
