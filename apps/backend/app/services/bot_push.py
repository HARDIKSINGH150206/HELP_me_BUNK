"""Messages the bot sends unasked: alerts after a sync (BOT-15) and the 07:30
morning briefing (BOT-16), both with the time of their data (BOT-18) and held
during quiet hours (BOT-20). A chat that blocked the bot is marked inactive and
skipped (P6-05; A-64).
"""

import uuid
from datetime import date

import structlog
from arq.connections import ArqRedis
from sqlalchemy import select

from app.attendance import rules
from app.bot import templates as t
from app.bot.client import TelegramBlocked
from app.core import clock
from app.core.errors import AppError
from app.core.queue import DEFAULT_QUEUE
from app.db.models import TelegramLink, User
from app.services import attendance, calendar, telegram_link
from app.services.bot_context import BotContext
from app.services.bot_replies import today as today_reply
from app.services.bot_replies import updated_at

log = structlog.get_logger()

SEND_ALERTS = "send_alerts"
SEND_BRIEFINGS = "send_briefings"
SEND_BRIEFING = "send_briefing"


async def _chat(ctx: BotContext, user_id: uuid.UUID, flag: str) -> int | None:
    """The chat for an unasked message: linked, active, the flag on, account alive."""
    column = TelegramLink.alerts_on if flag == "alerts" else TelegramLink.briefing_on
    chat_id: int | None = await ctx.db.scalar(
        select(TelegramLink.chat_id)
        .join(User, User.id == TelegramLink.user_id)
        .where(
            TelegramLink.user_id == user_id,
            TelegramLink.active.is_(True),
            column.is_(True),
            User.deleted_at.is_(None),
        )
    )
    return chat_id


async def _deliver(ctx: BotContext, chat_id: int, texts: list[str]) -> None:
    try:
        for text in texts:
            await ctx.telegram.send_message(chat_id, text, t.menu())
    except TelegramBlocked:
        await telegram_link.set_active(ctx.db, chat_id, False)
        log.info("bot_chat_blocked")


async def send_alerts(
    ctx: BotContext, user_id: uuid.UUID, alerts: list[tuple[uuid.UUID, str]]
) -> None:
    """BOT-15: one message per subject that entered BELOW or EDGE. A subject whose
    status changed again before the message went (held overnight) is skipped."""
    chat_id = await _chat(ctx, user_id, "alerts")
    if chat_id is None:
        return
    try:
        cur = await attendance.current(ctx.db, user_id)
    except AppError:
        return
    if cur.synced_at is None:
        return
    names = t.short_names((s.course_code, s.name) for s in cur.subjects)
    time = updated_at(cur.synced_at, clock.now_ist())
    by_id = {s.subject_id: s for s in cur.subjects}
    texts = []
    for subject_id, status in alerts:
        s = by_id.get(subject_id)
        if s is None or s.status.value != status:
            continue
        name = names[s.course_code]
        percent = t.pct(s.percent_tenths)
        if s.status is rules.Status.BELOW:
            texts.append(
                t.alert_below(
                    name, percent, s.present, s.total, s.must_attend, cur.target_pct, time
                )
            )
        elif s.status is rules.Status.EDGE:
            texts.append(t.alert_edge(name, percent, s.present, s.total, cur.target_pct, time))
    await _deliver(ctx, chat_id, texts)


async def briefing_users(ctx: BotContext) -> list[uuid.UUID]:
    """Students who get the 07:30 briefing: briefing on, chat active, account alive."""
    rows = await ctx.db.scalars(
        select(TelegramLink.user_id)
        .join(User, User.id == TelegramLink.user_id)
        .where(
            TelegramLink.briefing_on.is_(True),
            TelegramLink.active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    return list(rows)


async def queue_briefings(ctx: BotContext, queue: ArqRedis, day: date) -> int:
    """`send_briefings` (07:30 IST): one `send_briefing` job per student, once a day."""
    users = await briefing_users(ctx)
    for user_id in users:
        await queue.enqueue_job(
            SEND_BRIEFING,
            str(user_id),
            _job_id=f"briefing:{user_id}:{day.isoformat()}",
            _queue_name=DEFAULT_QUEUE,
        )
    return len(users)


async def send_briefing(ctx: BotContext, user_id: uuid.UUID) -> None:
    """BOT-16: today's classes with safe/attend marks, skipped on days without classes
    and when there is no data yet."""
    chat_id = await _chat(ctx, user_id, "briefing")
    if chat_id is None:
        return
    try:
        cur = await attendance.current(ctx.db, user_id)
        day = await calendar.today(ctx.db, user_id)
    except AppError:
        return
    if cur.synced_at is None or not cur.subjects or day.holiday is not None or not day.classes:
        return
    [block] = await today_reply(ctx.db, user_id, ctx.web_url)
    time = updated_at(cur.synced_at, clock.now_ist())
    await _deliver(ctx, chat_id, [t.briefing(time, block)])
