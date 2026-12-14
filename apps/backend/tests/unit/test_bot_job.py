"""worker-bot's handle_update (SRS BOT-03, BOT-04; ARCHITECTURE §8.3)."""

from typing import Any

import pytest
from arq import Retry

from app.bot.client import TelegramBlocked, TelegramRateLimited, TelegramUnavailable
from app.jobs.bot import UNAVAILABLE_RETRY_S, handle_update


class FakeTelegram:
    def __init__(self, error: Exception | None = None) -> None:
        self.answered: list[str] = []
        self.error = error

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        if self.error is not None:
            raise self.error
        self.answered.append(callback_query_id)


def callback(chat_type: str = "private") -> dict[str, Any]:
    msg = {"message_id": 1, "date": 1, "chat": {"id": 42, "type": chat_type}}
    return {"update_id": 5, "callback_query": {"id": "cb5", "from": {"id": 42}, "message": msg}}


async def test_callback_queries_are_answered() -> None:  # BOT-04: buttons never spin
    telegram = FakeTelegram()
    await handle_update({"telegram": telegram}, callback())
    assert telegram.answered == ["cb5"]


async def test_group_updates_are_dropped_again_in_the_worker() -> None:  # BOT-03
    telegram = FakeTelegram()
    await handle_update({"telegram": telegram}, callback("group"))
    assert telegram.answered == []


async def test_unreadable_update_is_dropped() -> None:  # BOT-04
    telegram = FakeTelegram()
    await handle_update({"telegram": telegram}, {"nope": 1})
    assert telegram.answered == []


async def test_rate_limit_defers_the_job() -> None:  # BOT-04
    ctx = {"telegram": FakeTelegram(TelegramRateLimited("answerCallbackQuery", 9))}
    with pytest.raises(Retry) as caught:
        await handle_update(ctx, callback())
    assert caught.value.defer_score == 9000


async def test_unavailable_defers_the_job() -> None:  # BOT-04
    ctx = {"telegram": FakeTelegram(TelegramUnavailable("answerCallbackQuery", 502))}
    with pytest.raises(Retry) as caught:
        await handle_update(ctx, callback())
    assert caught.value.defer_score == UNAVAILABLE_RETRY_S * 1000


async def test_blocked_bot_does_not_fail_the_job() -> None:  # BOT-20 (handled fully in P6-05)
    ctx = {"telegram": FakeTelegram(TelegramBlocked("answerCallbackQuery", 403))}
    await handle_update(ctx, callback())


def test_worker_bot_needs_the_bot_token(monkeypatch: pytest.MonkeyPatch) -> None:  # SEC-01
    from pydantic import ValidationError

    from app.core.config import WorkerBotSettings

    monkeypatch.setenv("SMTP_URL", "smtp://mailpit:1025")
    monkeypatch.setenv("MAIL_FROM", "bot@example.test")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "change-me")
    with pytest.raises(ValidationError, match="TELEGRAM_BOT_TOKEN"):
        WorkerBotSettings()
