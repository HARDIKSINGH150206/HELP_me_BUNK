"""What a bot handler needs for one update (ARCHITECTURE §8.3)."""

from dataclasses import dataclass

from arq.connections import ArqRedis
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.client import TelegramClient
from app.core.config import CredentialMode


@dataclass(frozen=True)
class BotContext:
    db: AsyncSession
    redis: Redis
    telegram: TelegramClient
    web_url: str
    tz: str
    # The arq pool, for /sync and the bot_open auto-sync; None turns both off (tests).
    queue: ArqRedis | None = None
    mode: CredentialMode = "token_only"
