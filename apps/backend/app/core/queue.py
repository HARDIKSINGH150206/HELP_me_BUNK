"""Arq job queue for the api process (ARCHITECTURE §2: queues `erp`, `default`, `cron`).

The api only enqueues. worker-bot consumes `default` (email now, bot work from P6-01);
worker-erp consumes `erp` (P4-05). The scheduler runs only its cron jobs on `cron`,
which enqueue onto the other two (P4-08).
"""

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from app.core.config import get_settings

DEFAULT_QUEUE = "arq:default"
ERP_QUEUE = "arq:erp"
CRON_QUEUE = "arq:cron"

_pool: ArqRedis | None = None


async def get_queue() -> ArqRedis:
    global _pool
    if _pool is None:
        _pool = await create_pool(
            RedisSettings.from_dsn(get_settings().REDIS_URL), default_queue_name=DEFAULT_QUEUE
        )
    return _pool


async def close_queue() -> None:
    global _pool
    if _pool is not None:
        await _pool.aclose()
        _pool = None
