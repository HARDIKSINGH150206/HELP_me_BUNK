"""Follow-up messages for syncs started from the bot (SRS BOT-10, SYNC-10; A-62).

When the bot's `/sync` or a `bot_open` auto-sync gives a job id, worker-bot
"watches" it: `tg:sync_notify:{job_id}` holds the chat, the user and each
subject's percentage before the sync (to say what changed). When worker-erp
finishes the job, success or failure, it queues `notify_sync_done` on
`default` if the key exists; worker-bot takes the key with `GETDEL`, so the
message is sent once. If the job finished before the watch was set, the bot
queues the notification itself.
"""

import json
import uuid
from dataclasses import dataclass
from typing import Final

import structlog
from arq.connections import ArqRedis
from redis.asyncio import Redis

from app.core.queue import DEFAULT_QUEUE
from app.core.redis import as_str, reply

log = structlog.get_logger()

WATCH_TTL_S: Final = 3600  # past the longest retry chain (about 22 minutes, SYNC-06)
NOTIFY_JOB: Final = "notify_sync_done"  # arq function in jobs/bot.py (worker-bot)


def watch_key(job_id: uuid.UUID) -> str:
    return f"tg:sync_notify:{job_id}"


@dataclass(frozen=True)
class Watch:
    user_id: uuid.UUID
    chat_id: int
    before: dict[str, int | None]  # course code → percent in tenths


async def watch(redis: Redis, job_id: uuid.UUID, w: Watch) -> bool:
    """Watch a job for the chat. False if it was already watched (no second message)."""
    payload = json.dumps({"user_id": str(w.user_id), "chat_id": w.chat_id, "before": w.before})
    return bool(await reply(redis.set(watch_key(job_id), payload, nx=True, ex=WATCH_TTL_S)))


async def take(redis: Redis, job_id: uuid.UUID) -> Watch | None:
    raw = await reply(redis.getdel(watch_key(job_id)))
    if raw is None:
        return None
    data = json.loads(as_str(raw))
    return Watch(uuid.UUID(data["user_id"]), int(data["chat_id"]), dict(data["before"]))


async def queue_notify(queue: ArqRedis, job_id: uuid.UUID) -> None:
    await queue.enqueue_job(
        NOTIFY_JOB, str(job_id), _job_id=f"sync-notify:{job_id}", _queue_name=DEFAULT_QUEUE
    )


async def job_finished(redis: Redis, queue: ArqRedis | None, job_id: uuid.UUID) -> None:
    """Called by worker-erp when a job ends. Never raises: the sync's outcome is
    already stored, and a lost follow-up must not fail the job."""
    try:
        if queue is None or not await reply(redis.exists(watch_key(job_id))):
            return
        await queue_notify(queue, job_id)
    except Exception as exc:
        log.warning("sync_notify_enqueue_failed", error_type=type(exc).__name__)
