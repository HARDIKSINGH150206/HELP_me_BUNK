"""What worker-bot does with an update (SRS BOT-02, BOT-05, BOT-12, OPS-04; ARCHITECTURE §8.3).

`/start <code>` links the chat (P6-02); an unlinked chat gets only the link
message (BOT-12). A linked chat's command or menu button is answered by
`services/bot_replies.py`, every reply carrying the persistent menu (BOT-05),
and its first message of the day records bot activity (OPS-04).

P6-03: `/status`, `/today`, `/semester`, `/help` (part 1), `/bunk`, `/plan`
and their inline buttons (part 2). `/sync` and `/settings` come in part 3;
until then they get the not-understood reply, as free text does until P6-04,
except a typed date range, which is the answer to /plan's "Pick dates".
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID

import structlog
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import dates, templates
from app.bot.client import TelegramClient, TelegramError
from app.bot.models import CallbackQuery, Update
from app.core import clock
from app.services import activity, bot_plan, bot_replies, telegram_link
from app.services.bot_plan import Out

log = structlog.get_logger()


@dataclass(frozen=True)
class BotContext:
    db: AsyncSession
    redis: Redis
    telegram: TelegramClient
    web_url: str
    tz: str


Reply = Callable[[BotContext, UUID, str], Awaitable[list[Out]]]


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


def _texts(texts: list[str]) -> list[Out]:
    return [Out(text) for text in texts]


async def _help(_ctx: BotContext, _user_id: UUID, _arg: str) -> list[Out]:
    return [Out(templates.help_text())]


async def _already_linked(_ctx: BotContext, _user_id: UUID, _arg: str) -> list[Out]:
    return [Out(templates.already_linked())]


async def _status(ctx: BotContext, user_id: UUID, _arg: str) -> list[Out]:
    return _texts(await bot_replies.status(ctx.db, user_id, ctx.web_url))


async def _today(ctx: BotContext, user_id: UUID, _arg: str) -> list[Out]:
    return _texts(await bot_replies.today(ctx.db, user_id, ctx.web_url))


async def _semester(ctx: BotContext, user_id: UUID, _arg: str) -> list[Out]:
    return _texts(await bot_replies.semester(ctx.db, user_id, ctx.web_url))


async def _bunk(ctx: BotContext, user_id: UUID, arg: str) -> list[Out]:
    return await bot_plan.bunk_command(ctx.db, user_id, ctx.web_url, arg)


async def _plan(ctx: BotContext, user_id: UUID, arg: str) -> list[Out]:
    return await bot_plan.plan_command(ctx.db, user_id, ctx.web_url, arg)


COMMANDS: dict[str, Reply] = {
    "/start": _already_linked,
    "/help": _help,
    "/status": _status,
    "/today": _today,
    "/semester": _semester,
    "/bunk": _bunk,
    "/plan": _plan,
}


def _is_date_range(text: str) -> bool:
    """A typed range such as `10-10 to 12-10`, the reply to "Pick dates" (UI-UX §6.2).
    Only text with a digit counts, so words like "today" are left to P6-04."""
    return any(ch.isdigit() for ch in text) and (
        dates.parse_range(text, clock.now_ist().date()) is not None
    )


async def _send(ctx: BotContext, chat_id: int, messages: list[Out]) -> None:
    for out in messages:
        keyboard = templates.menu() if out.keyboard is None else out.keyboard
        await ctx.telegram.send_message(chat_id, out.text, keyboard)


async def _safely(ctx: BotContext, what: str, build: Awaitable[list[Out]]) -> list[Out]:
    """Run a reply builder; an unexpected error becomes the UI-UX §8 message. Telegram
    errors propagate so the job is retried."""
    try:
        return await build
    except TelegramError:
        raise
    except Exception as exc:
        await ctx.db.rollback()
        log.error("bot_reply_failed", command=what, error_type=type(exc).__name__)
        return [Out(templates.internal_error())]


async def _callback(ctx: BotContext, query: CallbackQuery, chat_id: int) -> None:
    """Inline buttons (BOT-07, BOT-08). Buttons older than 24 hours expire (UI-UX §6.3)."""
    sent_at = query.message.date if query.message is not None else 0
    if clock.now() - sent_at > templates.BUTTON_TTL_S:
        await ctx.telegram.answer_callback_query(query.id, templates.button_expired())
        return
    await ctx.telegram.answer_callback_query(query.id)
    user_id = await telegram_link.user_for_chat(ctx.db, chat_id)
    if user_id is None:  # BOT-12
        await ctx.telegram.send_message(chat_id, templates.unlinked(ctx.web_url))
        return
    await activity.record_bot_activity(ctx.db, ctx.redis, user_id, ctx.tz)
    data = query.data or ""
    build: Awaitable[list[Out]] | None = None
    if data == "bkl":
        build = bot_plan.subject_picker(ctx.db, user_id, ctx.web_url)
    elif data.startswith("bk:") and (parsed := bot_plan.parse_bunk_data(data)) is not None:
        build = bot_plan.bunk_result(ctx.db, user_id, ctx.web_url, *parsed)
    elif data.startswith("pl:"):
        build = bot_plan.plan_preset(ctx.db, user_id, ctx.web_url, data[3:])
    if build is None:
        log.info("bot_callback_unknown")
        return
    await _send(ctx, chat_id, await _safely(ctx, data.split(":", 1)[0], build))


async def handle(ctx: BotContext, update: Update) -> None:
    chat = update.chat
    if chat is None:
        return
    if update.callback_query is not None:
        await _callback(ctx, update.callback_query, chat.id)
        return
    if update.message is None:
        return  # my_chat_member: P6-05 (BOT-20)

    command, arg = command_of(update.message.text or "")
    if command == "/start" and arg:
        linked_user = await telegram_link.consume_code(ctx.db, ctx.redis, arg, chat.id)
        if linked_user is None:
            await ctx.telegram.send_message(chat.id, templates.link_invalid(ctx.web_url))
            return
        await _send(ctx, chat.id, [Out(templates.linked())])
        await activity.record_bot_activity(ctx.db, ctx.redis, linked_user, ctx.tz)
        return

    user_id = await telegram_link.user_for_chat(ctx.db, chat.id)
    if user_id is None:  # BOT-12
        await ctx.telegram.send_message(chat.id, templates.unlinked(ctx.web_url))
        return
    await activity.record_bot_activity(ctx.db, ctx.redis, user_id, ctx.tz)  # OPS-04

    reply = COMMANDS.get(command) if command is not None else None
    if reply is None and command is None and _is_date_range(arg):
        reply, command = _plan, "/plan"
    if reply is None:
        await _send(ctx, chat.id, [Out(templates.not_understood())])
        return
    await _send(ctx, chat.id, await _safely(ctx, command or "", reply(ctx, user_id, arg)))
