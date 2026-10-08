"""ERP credentials for both modes of `ERP_CREDENTIAL_MODE` (decision D-01; ARCHITECTURE §10).

Apart from the scheduler, this is the only code that differs by mode:

- [token_only] The sealed password is opened once to log in, then dropped
  (ERP-07). With no cached token the job ends `ERP_SESSION_EXPIRED` (ERP-08),
  and so does a 401 on a data call (ERP-11).
- [stored] The ciphertext is kept in `erp_links.secret_ciphertext`. With no
  cached token, or after a 401 on a data call, the worker opens it and logs in
  once more (ERP-11). A 401 on that login is `ERP_AUTH_INVALID` (ERP-10).

The ERP token is cached in Redis under `erp:token:{user_id}` for
`ERP_TOKEN_TTL_SECONDS` (SYNC-11; ARCHITECTURE §7). Nothing here logs a token,
password, ciphertext, username or ERP id (CLAUDE.md hard rule 6), and this module
has no database access: the job loads `ErpAccount` and stores what `link` returns.
"""

import json
import uuid
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import ClassVar

import structlog
from redis.asyncio import Redis

from app.core.config import CredentialMode, WorkerErpSettings
from app.core.redis import as_str, reply
from app.core.sealing import SealedSecretUnreadable, unseal
from app.erp.client import ErpClient
from app.erp.errors import ErpSessionExpired, ErpTokenRejected
from app.erp.models import Login

log = structlog.get_logger()


@dataclass(frozen=True)
class CachedToken:
    token: str = field(repr=False)
    erp_user_id: int = field(repr=False)


class TokenCache:
    """`erp:token:{user_id}`: the ERP bearer token and ERP user id (ARCHITECTURE §7)."""

    def __init__(self, redis: Redis, ttl_s: int) -> None:
        self._redis = redis
        self._ttl_s = ttl_s

    @staticmethod
    def key(user_id: uuid.UUID) -> str:
        return f"erp:token:{user_id}"

    async def get(self, user_id: uuid.UUID) -> CachedToken | None:
        raw = await reply(self._redis.get(self.key(user_id)))
        if raw is None:
            return None
        value = json.loads(as_str(raw))
        return CachedToken(token=value["token"], erp_user_id=value["erp_user_id"])

    async def put(self, user_id: uuid.UUID, login: Login) -> None:
        value = json.dumps({"token": login.token, "erp_user_id": login.user_id})
        await reply(self._redis.set(self.key(user_id), value, ex=self._ttl_s))

    async def drop(self, user_id: uuid.UUID) -> None:
        await reply(self._redis.delete(self.key(user_id)))

    async def exists(self, user_id: uuid.UUID) -> bool:
        """For the [token_only] 409 on `POST /sync` (ERP-08, P4-07)."""
        return bool(await reply(self._redis.exists(self.key(user_id))))


@dataclass(frozen=True)
class ErpAccount:
    """What a sync needs from `erp_links` to get a token."""

    user_id: uuid.UUID
    erp_username: str = field(repr=False)
    secret_ciphertext: bytes | None = field(repr=False)


@dataclass(frozen=True)
class LinkResult:
    login: Login = field(repr=False)
    # [stored] the ciphertext to save in `erp_links.secret_ciphertext`; [token_only] None.
    ciphertext_to_store: bytes | None = field(repr=False)


class CredentialProvider(ABC):
    mode: ClassVar[CredentialMode]

    def __init__(self, client: ErpClient, cache: TokenCache, private_key: str) -> None:
        self._client = client
        self._cache = cache
        self._private_key = private_key

    async def link(self, user_id: uuid.UUID, erp_username: str, ciphertext: bytes) -> LinkResult:
        """Open the sealed password, log in and cache the token (ERP-02, ERP-07).

        A 401 raises `ErpAuthInvalid` (ERP-04). A ciphertext the key can't open
        raises `SealedSecretUnreadable`: the api sealed it moments ago, so that is
        a bug or a key mismatch, not something the student can fix.
        """
        login = await self._client.login(erp_username, unseal(self._private_key, ciphertext))
        await self._cache.put(user_id, login)
        return LinkResult(login, ciphertext if self.mode == "stored" else None)

    async def token(self, account: ErpAccount) -> str:
        """The cached token, or a new one where the mode allows it (SYNC-11)."""
        cached = await self._cache.get(account.user_id)
        if cached is not None:
            return cached.token
        return await self._renew(account, reason="cache_miss")

    async def drop_token(self, user_id: uuid.UUID) -> None:
        """Forget the cached token, e.g. when a link fails after login (A-21)."""
        await self._cache.drop(user_id)

    async def call[T](self, account: ErpAccount, fetch: Callable[[str], Awaitable[T]]) -> T:
        """Run an ERP data call with a token, handling a 401 on it (ERP-11).

        A 401 drops the cached token. [token_only] the call then ends
        `ERP_SESSION_EXPIRED`. [stored] the worker logs in once more and retries
        once; a second 401 drops the new token and propagates.
        """
        token = await self.token(account)
        try:
            return await fetch(token)
        except ErpTokenRejected:
            pass
        await self._cache.drop(account.user_id)
        log.info("erp_token_rejected", mode=self.mode)
        token = await self._renew(account, reason="token_rejected")
        try:
            return await fetch(token)
        except ErpTokenRejected as exc:
            rejected = exc
        await self._cache.drop(account.user_id)
        log.warning("erp_token_rejected_after_relogin", mode=self.mode)
        raise rejected

    @abstractmethod
    async def _renew(self, account: ErpAccount, *, reason: str) -> str:
        """A fresh token after a cache miss or a rejected token, or `ErpSessionExpired`."""


class TokenOnlyCredentials(CredentialProvider):
    mode = "token_only"

    async def _renew(self, account: ErpAccount, *, reason: str) -> str:
        log.info("erp_session_expired", mode=self.mode, reason=reason)
        raise ErpSessionExpired("no cached ERP token")


class StoredCredentials(CredentialProvider):
    mode = "stored"

    async def _renew(self, account: ErpAccount, *, reason: str) -> str:
        password: str | None = None
        if account.secret_ciphertext is not None:
            try:
                password = unseal(self._private_key, account.secret_ciphertext)
            except SealedSecretUnreadable:
                pass
        if password is None:
            # Linked in token_only, or sealed with a rotated key (A-46).
            log.warning("erp_session_expired", mode=self.mode, reason="no_readable_secret")
            raise ErpSessionExpired("no readable stored ERP secret")
        log.info("erp_relogin", mode=self.mode, reason=reason)
        login = await self._client.login(account.erp_username, password)  # 401: ErpAuthInvalid
        await self._cache.put(account.user_id, login)
        return login.token


def make_credential_provider(
    settings: WorkerErpSettings, redis: Redis, client: ErpClient
) -> CredentialProvider:
    cache = TokenCache(redis, settings.ERP_TOKEN_TTL_SECONDS)
    provider = (
        StoredCredentials if settings.ERP_CREDENTIAL_MODE == "stored" else TokenOnlyCredentials
    )
    return provider(client, cache, settings.ERP_SEAL_PRIVATE_KEY)
