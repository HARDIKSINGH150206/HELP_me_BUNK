"""What worker-bot does with an update (SRS BOT-02, BOT-12, OPS-04; ARCHITECTURE §8.3).

P6-02: `/start <code>` links the chat; an unlinked chat gets only the link
message (BOT-12); the first message of the day from a linked chat records bot
activity (OPS-04). Commands arrive with P6-03.
"""

from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import templates
from app.bot.client import TelegramClient
from app.bot.models import Update
from app.services import activity, telegram_link


@dataclass(frozen=True)
class BotContext:
    db: AsyncSession
    redis: Redis
    telegram: TelegramClient
    web_url: str
    tz: str


def split_command(text: str) -> tuple[str | None, str]:
    """`"/start@MyBot abc"` → `("/start", "abc")`; plain text → `(None, text)`."""
    stripped = text.strip()
    if not stripped.startswith("/"):
        return None, stripped
    head, _, rest = stripped.partition(" ")
    return head.split("@", 1)[0].lower(), rest.strip()


async def handle(ctx: BotContext, update: Update) -> None:
    chat = update.chat
    if chat is None:
        return
    if update.callback_query is not None:
        # Buttons arrive with P6-03; answer so the button never spins.
        await ctx.telegram.answer_callback_query(update.callback_query.id)
        return
    if update.message is None:
        return  # my_chat_member: P6-05 (BOT-20)

    command, arg = split_command(update.message.text or "")
    if command == "/start" and arg:
        user_id = await telegram_link.consume_code(ctx.db, ctx.redis, arg, chat.id)
        if user_id is None:
            await ctx.telegram.send_message(chat.id, templates.link_invalid(ctx.web_url))
            return
        await ctx.telegram.send_message(chat.id, templates.linked())
        await activity.record_bot_activity(ctx.db, ctx.redis, user_id, ctx.tz)
        return

    user_id = await telegram_link.user_for_chat(ctx.db, chat.id)
    if user_id is None:  # BOT-12
        await ctx.telegram.send_message(chat.id, templates.unlinked(ctx.web_url))
        return
    await activity.record_bot_activity(ctx.db, ctx.redis, user_id, ctx.tz)  # OPS-04
    if command == "/start":
        await ctx.telegram.send_message(chat.id, templates.already_linked())
