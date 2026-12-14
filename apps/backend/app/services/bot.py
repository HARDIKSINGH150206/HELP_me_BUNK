"""What worker-bot does with an update (SRS BOT-02, BOT-05, BOT-10, BOT-12, BOT-19,
OPS-04, SYNC-10; ARCHITECTURE §8.3).

`/start <code>` links the chat (P6-02); an unlinked chat gets only the link
message (BOT-12). A linked chat's command, menu button or inline button is
answered by `bot_replies` (status, today, semester), `bot_plan` (bunk, plan)
or `bot_sync` (sync, settings), every plain reply carrying the persistent menu
(BOT-05); its first message of the day records bot activity (OPS-04). Data
replies also start the [token_only] `bot_open` auto-sync when the data is over
2 hours old (SYNC-10). Free text goes through `bot/parser.py` (BOT-11, P6-04)
and gets the same replies as the commands.
"""

from collections.abc import Awaitable, Callable
from uuid import UUID

import structlog
from sqlalchemy import select

from app.bot import parser, templates
from app.bot.client import TelegramError
from app.bot.guards import looks_like_password
from app.bot.models import CallbackQuery, Update
from app.core import clock, ratelimit
from app.core.errors import AppError
from app.core.redis import reply as redis_reply
from app.db.models import ErpLink
from app.services import activity, bot_plan, bot_replies, bot_sync, telegram_link
from app.services.bot_context import BotContext as BotContext
from app.services.bot_plan import Out

log = structlog.get_logger()

# ctx, user, argument, chat
Reply = Callable[[BotContext, UUID, str, int], Awaitable[list[Out]]]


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


async def _help(_ctx: BotContext, _user_id: UUID, _arg: str, _chat: int) -> list[Out]:
    return [Out(templates.help_text())]


async def _already_linked(_ctx: BotContext, _user_id: UUID, _arg: str, _chat: int) -> list[Out]:
    return [Out(templates.already_linked())]


async def _status(ctx: BotContext, user_id: UUID, _arg: str, _chat: int) -> list[Out]:
    return _texts(await bot_replies.status(ctx.db, user_id, ctx.web_url))


async def _today(ctx: BotContext, user_id: UUID, _arg: str, _chat: int) -> list[Out]:
    return _texts(await bot_replies.today(ctx.db, user_id, ctx.web_url))


async def _semester(ctx: BotContext, user_id: UUID, _arg: str, _chat: int) -> list[Out]:
    return _texts(await bot_replies.semester(ctx.db, user_id, ctx.web_url))


async def _bunk(ctx: BotContext, user_id: UUID, arg: str, _chat: int) -> list[Out]:
    return await bot_plan.bunk_command(ctx.db, user_id, ctx.web_url, arg)


async def _plan(ctx: BotContext, user_id: UUID, arg: str, _chat: int) -> list[Out]:
    return await bot_plan.plan_command(ctx.db, user_id, ctx.web_url, arg)


async def _sync(ctx: BotContext, user_id: UUID, _arg: str, chat: int) -> list[Out]:
    return await bot_sync.sync_command(ctx, user_id, chat)


async def _settings(ctx: BotContext, user_id: UUID, _arg: str, _chat: int) -> list[Out]:
    return await bot_sync.settings_command(ctx, user_id)


COMMANDS: dict[str, Reply] = {
    "/start": _already_linked,
    "/help": _help,
    "/status": _status,
    "/today": _today,
    "/semester": _semester,
    "/bunk": _bunk,
    "/plan": _plan,
    "/sync": _sync,
    "/settings": _settings,
}
# Replies built from attendance data: these start the bot_open auto-sync (SYNC-10).
DATA_COMMANDS = frozenset({"/status", "/today", "/semester", "/bunk", "/plan"})


async def _free_text(ctx: BotContext, user_id: UUID, text: str) -> tuple[str, Reply] | None:
    """BOT-11: the command a free-text message means, or None if it isn't understood."""
    choices = await bot_plan.choices_for(ctx.db, user_id)
    await ctx.db.rollback()  # end the read before the auto-sync takes its lock
    intent = parser.parse(text, choices, clock.now_ist().date())
    if intent.kind == "status":
        return "/status", _status
    if intent.kind == "today":
        return "/today", _today
    if intent.kind == "plan":

        async def plan(ctx: BotContext, user_id: UUID, _arg: str, _chat: int) -> list[Out]:
            if intent.span is None:
                return bot_plan.plan_picker()
            return await bot_plan.plan_result(ctx.db, user_id, ctx.web_url, *intent.span)

        return "/plan", plan
    if intent.kind == "bunk":

        async def bunk(ctx: BotContext, user_id: UUID, _arg: str, _chat: int) -> list[Out]:
            return await bot_plan.free_bunk(ctx.db, user_id, ctx.web_url, intent)

        return "/bunk", bunk
    return None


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


async def _auto_sync(ctx: BotContext, user_id: UUID, chat_id: int) -> list[Out]:
    """SYNC-10 before a data reply. Called first: it ends the session's transaction."""
    return await _safely(ctx, "auto_sync", bot_sync.auto_sync(ctx, user_id, chat_id))


SLOW_DOWN_TTL_S = 3600  # BOT-14: one "slow down" reply an hour


async def _within_limit(ctx: BotContext, user_id: UUID | None, chat_id: int) -> bool:
    """BOT-14: 30 messages and button taps an hour per student (per chat before it is
    linked). Past that, one "slow down" reply an hour, then silence."""
    key = str(user_id) if user_id is not None else f"chat:{chat_id}"
    try:
        await ratelimit.hit(ctx.redis, ratelimit.BOT, key)
    except AppError:
        first = await redis_reply(
            ctx.redis.set(f"rl:bot_slow:{key}", "1", nx=True, ex=SLOW_DOWN_TTL_S)
        )
        if first:
            await ctx.telegram.send_message(chat_id, templates.slow_down())
        log.info("bot_rate_limited")
        return False
    return True


async def _password_check(ctx: BotContext, user_id: UUID, chat_id: int, text: str) -> bool:
    """BOT-13: warn and stop if the message looks like the student's ERP login.
    The text is never logged or stored."""
    username = await ctx.db.scalar(select(ErpLink.erp_username).where(ErpLink.user_id == user_id))
    if not looks_like_password(text, username):
        return False
    await ctx.telegram.send_message(chat_id, templates.password_warning(), templates.menu())
    log.info("bot_password_warning")
    return True


async def _callback(ctx: BotContext, query: CallbackQuery, chat_id: int) -> None:
    """Inline buttons (BOT-07, BOT-08, BOT-10, BOT-19). Buttons older than 24 hours
    expire (UI-UX §6.3)."""
    sent_at = query.message.date if query.message is not None else 0
    if clock.now() - sent_at > templates.BUTTON_TTL_S:
        await ctx.telegram.answer_callback_query(query.id, templates.button_expired())
        return
    await ctx.telegram.answer_callback_query(query.id)
    user_id = await telegram_link.user_for_chat(ctx.db, chat_id)
    if not await _within_limit(ctx, user_id, chat_id):
        return
    if user_id is None:  # BOT-12
        await ctx.telegram.send_message(chat_id, templates.unlinked(ctx.web_url))
        return
    await activity.record_bot_activity(ctx.db, ctx.redis, user_id, ctx.tz)
    data = query.data or ""

    if data.startswith("set:"):  # BOT-19: edits the settings message in place
        if query.message is not None:
            await bot_sync.settings_callback(
                ctx, user_id, chat_id, query.message.message_id, data[4:]
            )
        return

    build: Awaitable[list[Out]] | None = None
    if data == "st":
        build = _status(ctx, user_id, "", chat_id)
    elif data == "bkl":
        build = bot_plan.subject_picker(ctx.db, user_id, ctx.web_url)
    elif data.startswith("bk:") and (parsed := bot_plan.parse_bunk_data(data)) is not None:
        build = bot_plan.bunk_result(ctx.db, user_id, ctx.web_url, *parsed)
    elif data.startswith("pl:"):
        build = bot_plan.plan_preset(ctx.db, user_id, ctx.web_url, data[3:])
    if build is None:
        log.info("bot_callback_unknown")
        return
    syncing = await _auto_sync(ctx, user_id, chat_id)
    replies = await _safely(ctx, data.split(":", 1)[0], build)
    await _send(ctx, chat_id, replies + syncing)


async def handle(ctx: BotContext, update: Update) -> None:
    chat = update.chat
    if chat is None:
        return
    if update.callback_query is not None:
        await _callback(ctx, update.callback_query, chat.id)
        return
    if update.my_chat_member is not None:
        blocked = update.my_chat_member.blocked  # the student blocked or unblocked the bot
        if blocked is not None:
            await telegram_link.set_active(ctx.db, chat.id, not blocked)
        return
    if update.message is None:
        return

    text = update.message.text or ""
    command, arg = command_of(text)
    known_user = await telegram_link.user_for_chat(ctx.db, chat.id)
    if not await _within_limit(ctx, known_user, chat.id):
        return
    if command == "/start" and arg:
        linked_user = await telegram_link.consume_code(ctx.db, ctx.redis, arg, chat.id)
        if linked_user is None:
            await ctx.telegram.send_message(chat.id, templates.link_invalid(ctx.web_url))
            return
        await _send(ctx, chat.id, [Out(templates.linked())])
        await activity.record_bot_activity(ctx.db, ctx.redis, linked_user, ctx.tz)
        return

    user_id = known_user
    if user_id is None:  # BOT-12
        await ctx.telegram.send_message(chat.id, templates.unlinked(ctx.web_url))
        return
    await activity.record_bot_activity(ctx.db, ctx.redis, user_id, ctx.tz)  # OPS-04
    await telegram_link.set_active(ctx.db, chat.id, True)  # writing to us means unblocked
    if await _password_check(ctx, user_id, chat.id, text):
        return

    reply = COMMANDS.get(command) if command is not None else None
    if command is None:
        understood = await _free_text(ctx, user_id, arg)
        if understood is not None:
            command, reply = understood
    if reply is None or command is None:
        await _send(ctx, chat.id, [Out(templates.not_understood())])
        return
    syncing = await _auto_sync(ctx, user_id, chat.id) if command in DATA_COMMANDS else []
    replies = await _safely(ctx, command, reply(ctx, user_id, arg, chat.id))
    await _send(ctx, chat.id, replies + syncing)
