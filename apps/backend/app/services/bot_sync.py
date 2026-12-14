"""`/sync`, the `bot_open` auto-sync, their follow-up message, and `/settings`
(SRS BOT-10, BOT-19, SYNC-01/02, SYNC-10, ERP-08; UI-UX §6.2, §8; A-62)."""

import uuid

import structlog
from arq.connections import ArqRedis
from sqlalchemy import select

from app.bot import templates as t
from app.core import clock
from app.core.errors import AppError
from app.db.models import SyncJob, TelegramLink
from app.services import account, attendance, sync_jobs, sync_notify, telegram_link
from app.services.bot_context import BotContext
from app.services.bot_plan import Out
from app.services.bot_replies import updated_at

log = structlog.get_logger()


async def _snapshot(ctx: BotContext, user_id: uuid.UUID) -> dict[str, int | None]:
    try:
        cur = await attendance.current(ctx.db, user_id)
    except AppError:
        return {}
    return {s.course_code: s.percent_tenths for s in cur.subjects}


async def _watch(
    ctx: BotContext, queue: ArqRedis, user_id: uuid.UUID, chat_id: int, job_id: uuid.UUID
) -> bool:
    """Watch the job for a follow-up. False if this chat was already watching it."""
    before = await _snapshot(ctx, user_id)
    fresh = await sync_notify.watch(ctx.redis, job_id, sync_notify.Watch(user_id, chat_id, before))
    status = await ctx.db.scalar(select(SyncJob.status).where(SyncJob.id == job_id))
    await ctx.db.rollback()
    if fresh and status in sync_jobs.FINISHED:
        # Finished before we watched it: worker-erp found no key, so queue it ourselves.
        await sync_notify.queue_notify(queue, job_id)
    return fresh


async def sync_command(ctx: BotContext, user_id: uuid.UUID, chat_id: int) -> list[Out]:
    """`/sync` (BOT-10): SYNC-01/02 and ERP-08, then a follow-up when it finishes."""
    if ctx.queue is None:
        return [Out(t.internal_error())]
    try:
        job_id = await sync_jobs.request_sync(
            ctx.db, ctx.redis, ctx.queue, ctx.mode, user_id, "bot"
        )
    except AppError as exc:
        await ctx.db.rollback()
        if exc.code == "ERP_NOT_LINKED":
            return [Out(t.erp_not_linked(ctx.web_url))]
        if exc.code == "ERP_SESSION_EXPIRED":
            return [Out(t.FAILURES[exc.code], t.refresh_on_web(ctx.web_url))]
        if exc.code == "SYNC_COOLDOWN":
            return [Out(t.esc(exc.message))]  # "You can sync again in 7 minutes." (UI-UX §8)
        if exc.code == "SERVICE_UNAVAILABLE":
            return [Out(t.internal_error())]
        raise
    await _watch(ctx, ctx.queue, user_id, chat_id, job_id)
    return [Out(t.syncing())]


async def auto_sync(ctx: BotContext, user_id: uuid.UUID, chat_id: int) -> list[Out]:
    """[token_only] SYNC-10 `bot_open`: refresh data over 2 hours old. Returns the
    "Syncing…" message the first time this chat watches the job, else nothing."""
    if ctx.queue is None:
        return []
    job_id = await sync_jobs.request_auto_sync(
        ctx.db, ctx.redis, ctx.queue, ctx.mode, user_id, "bot_open"
    )
    if job_id is None:
        return []
    fresh = await _watch(ctx, ctx.queue, user_id, chat_id, job_id)
    return [Out(t.syncing())] if fresh else []


async def notify(ctx: BotContext, job_id: uuid.UUID) -> None:
    """worker-bot's `notify_sync_done`: tell the watching chat how the sync went."""
    w = await sync_notify.take(ctx.redis, job_id)
    if w is None:
        return
    if await telegram_link.user_for_chat(ctx.db, w.chat_id) != w.user_id:
        log.info("sync_notify_chat_gone")
        return
    job = await ctx.db.get(SyncJob, job_id)
    if job is None or job.user_id != w.user_id or job.status not in sync_jobs.FINISHED:
        log.info("sync_notify_job_not_finished")
        return
    if job.status == "failed":
        keyboard = (
            t.refresh_on_web(ctx.web_url) if job.error_code == "ERP_SESSION_EXPIRED" else None
        )
        text = t.sync_failed(job.error_code, ctx.web_url)
        await ctx.telegram.send_message(w.chat_id, text, keyboard or t.menu())
        return
    cur = await attendance.current(ctx.db, w.user_id)
    names = t.short_names((s.course_code, s.name) for s in cur.subjects)
    changes = [
        f"{t.esc(names[s.course_code])} "
        f"{t.pct(w.before[s.course_code])} → {t.pct(s.percent_tenths)}"
        for s in cur.subjects
        if s.course_code in w.before and w.before[s.course_code] != s.percent_tenths
    ]
    now = clock.now_ist()
    time = (
        updated_at(cur.synced_at, now)
        if cur.synced_at is not None
        else t.time_ist(now.hour, now.minute)
    )
    await ctx.telegram.send_message(w.chat_id, t.sync_done(time, changes), t.status_button())


# --- /settings (BOT-19) ------------------------------------------------------------------------


async def _flags(ctx: BotContext, user_id: uuid.UUID) -> tuple[bool, bool] | None:
    row = (
        await ctx.db.execute(
            select(TelegramLink.alerts_on, TelegramLink.briefing_on).where(
                TelegramLink.user_id == user_id
            )
        )
    ).first()
    return None if row is None else (row[0], row[1])


async def settings_command(ctx: BotContext, user_id: uuid.UUID) -> list[Out]:
    flags = await _flags(ctx, user_id)
    if flags is None:
        return [Out(t.unlinked(ctx.web_url))]
    return [Out(t.settings_text(*flags), t.settings_keyboard(*flags))]


async def settings_callback(
    ctx: BotContext, user_id: uuid.UUID, chat_id: int, message_id: int, action: str
) -> None:
    """The /settings buttons; each edits the settings message in place (UI-UX §6.2)."""
    flags = await _flags(ctx, user_id)
    if flags is None:
        return
    alerts_on, briefing_on = flags
    if action == "disc":
        await ctx.telegram.edit_message_text(
            chat_id, message_id, t.disconnect_confirm(), t.disconnect_keyboard()
        )
        return
    if action == "disc:yes":
        await telegram_link.unlink(ctx.db, user_id, None)
        await ctx.telegram.edit_message_text(chat_id, message_id, t.disconnected())
        return
    if action == "alerts":
        alerts_on = not alerts_on
        await account.update_settings(ctx.db, user_id, alerts_on=alerts_on)
    elif action == "brief":
        briefing_on = not briefing_on
        await account.update_settings(ctx.db, user_id, briefing_on=briefing_on)
    elif action != "disc:no":
        return
    await ctx.telegram.edit_message_text(
        chat_id,
        message_id,
        t.settings_text(alerts_on, briefing_on),
        t.settings_keyboard(alerts_on, briefing_on),
    )
