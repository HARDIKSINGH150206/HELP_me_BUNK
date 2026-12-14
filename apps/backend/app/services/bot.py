"""What worker-bot does with an update (SRS BOT-02, BOT-05, BOT-12, OPS-04; ARCHITECTURE §8.3).

`/start <code>` links the chat (P6-02); an unlinked chat gets only the link
message (BOT-12). A linked chat's command or menu button is answered by
`services/bot_replies.py`, every reply carrying the persistent menu (BOT-05),
and its first message of the day records bot activity (OPS-04).

P6-03 part 1: `/status`, `/today`, `/semester`, `/help`. `/bunk`, `/plan`,
`/sync` and `/settings` come in the next parts; until then they get the
not-understood reply, as free text does until P6-04.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID

import structlog
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import templates
from app.bot.client import TelegramClient, TelegramError
from app.bot.models import Update
from app.services import activity, bot_replies, telegram_link

log = structlog.get_logger()


@dataclass(frozen=True)
class BotContext:
    db: AsyncSession
    redis: Redis
    telegram: TelegramClient
    web_url: str
    tz: str


Reply = Callable[[BotContext, UUID], Awaitable[list[str]]]


def split_command(text: str) -> tuple[str | None, str]:
    """`"/start@MyBot abc"` → `("/start", "abc")`; plain text → `(None, text)`."""
    stripped = text.strip()
    if not stripped.startswith("/"):
        return None, stripped
    head, _, rest = stripped.partition(" ")
    return head.split("@", 1)[0].lower(), rest.strip()


def command_of(text: str) -> tuple[str | None, str]:
    """A command and its argument, from a typed command or a menu button (UI-UX §6.1)."""
    button = templates.MENU_COMMANDS.get(text.strip())
    return (button, "") if button is not None else split_command(text)


async def _help(_ctx: BotContext, _user_id: UUID) -> list[str]:
    return [templates.help_text()]


async def _already_linked(_ctx: BotContext, _user_id: UUID) -> list[str]:
    return [templates.already_linked()]


async def _status(ctx: BotContext, user_id: UUID) -> list[str]:
    return await bot_replies.status(ctx.db, user_id, ctx.web_url)


async def _today(ctx: BotContext, user_id: UUID) -> list[str]:
    return await bot_replies.today(ctx.db, user_id, ctx.web_url)


async def _semester(ctx: BotContext, user_id: UUID) -> list[str]:
    return await bot_replies.semester(ctx.db, user_id, ctx.web_url)


COMMANDS: dict[str, Reply] = {
    "/start": _already_linked,
    "/help": _help,
    "/status": _status,
    "/today": _today,
    "/semester": _semester,
}


async def _send(ctx: BotContext, chat_id: int, messages: list[str]) -> None:
    for text in messages:
        await ctx.telegram.send_message(chat_id, text, templates.menu())


async def handle(ctx: BotContext, update: Update) -> None:
    chat = update.chat
    if chat is None:
        return
    if update.callback_query is not None:
        # Buttons arrive with the next P6-03 parts; answer so the button never spins.
        await ctx.telegram.answer_callback_query(update.callback_query.id)
        return
    if update.message is None:
        return  # my_chat_member: P6-05 (BOT-20)

    command, arg = command_of(update.message.text or "")
    if command == "/start" and arg:
        linked_user = await telegram_link.consume_code(ctx.db, ctx.redis, arg, chat.id)
        if linked_user is None:
            await ctx.telegram.send_message(chat.id, templates.link_invalid(ctx.web_url))
            return
        await _send(ctx, chat.id, [templates.linked()])
        await activity.record_bot_activity(ctx.db, ctx.redis, linked_user, ctx.tz)
        return

    user_id = await telegram_link.user_for_chat(ctx.db, chat.id)
    if user_id is None:  # BOT-12
        await ctx.telegram.send_message(chat.id, templates.unlinked(ctx.web_url))
        return
    await activity.record_bot_activity(ctx.db, ctx.redis, user_id, ctx.tz)  # OPS-04

    reply = COMMANDS.get(command) if command is not None else None
    if reply is None:
        await _send(ctx, chat.id, [templates.not_understood()])
        return
    try:
        messages = await reply(ctx, user_id)
    except TelegramError:
        raise
    except Exception as exc:
        await ctx.db.rollback()
        log.error("bot_reply_failed", command=command, error_type=type(exc).__name__)
        messages = [templates.internal_error()]
    await _send(ctx, chat.id, messages)
