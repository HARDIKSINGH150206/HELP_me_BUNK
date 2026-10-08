"""ERP credential modes and the token cache on a real Redis (SRS ERP-07, ERP-08, ERP-11, SYNC-11).

The ERP is an in-process fake over httpx.MockTransport that issues and checks
tokens. Nothing here calls a real ERP (CLAUDE.md hard rule 2).
"""

import json
import uuid
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
from redis.asyncio import Redis

from app.core.config import CredentialMode, get_worker_erp_settings
from app.core.logging import configure_logging
from app.core.sealing import seal
from app.erp.client import ErpClient, make_http_client, user_agent
from app.erp.credentials import (
    CredentialProvider,
    ErpAccount,
    StoredCredentials,
    TokenCache,
    TokenOnlyCredentials,
    make_credential_provider,
)
from app.erp.errors import ErpAuthInvalid, ErpSessionExpired, ErpTokenRejected
from app.erp.models import StudentDetails
from scripts.keys import generate_key_pair
from tests.conftest import TEST_SEAL_PUBLIC_KEY

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[4] / "tools" / "mock-erp" / "fixtures" / "normal"
USERNAME = "USERSENTINEL7781"
PASSWORD = "pw-sentinel-5512"  # fake
AUID = "AUIDSENTINEL4821"
ERP_USER_ID = 101
TTL_S = 3300


@dataclass
class FakeErp:
    """Issues `tok-sentinel-N` on login and accepts only live tokens on data calls."""

    login_status: int = 200
    reject_data: bool = False  # every data call gets a 401
    logins: int = 0
    data_calls: int = 0
    live: set[str] = field(default_factory=set)

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/authenticate":
            self.logins += 1
            body = json.loads(request.content)
            if self.login_status != 200 or body != {"username": USERNAME, "password": PASSWORD}:
                return httpx.Response(401, content=b"{}")
            token = f"tok-sentinel-{self.logins}"
            self.live.add(token)
            data = {"token": token, "userId": ERP_USER_ID}
            return httpx.Response(200, json={"data": data, "status": 200, "success": True})
        self.data_calls += 1
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        if self.reject_data or token not in self.live:
            return httpx.Response(401, content=b"{}")
        return httpx.Response(200, content=(FIXTURES / "student-details.json").read_bytes())

    def expire_tokens(self) -> None:
        self.live.clear()


@pytest.fixture
def erp() -> FakeErp:
    return FakeErp()


@pytest.fixture
def client(erp: FakeErp) -> ErpClient:
    http = make_http_client(user_agent("https://app.example"), httpx.MockTransport(erp.handler))
    return ErpClient(http, "http://erp-auth.test", "http://erp-api.test")


def provider(
    mode: CredentialMode, redis: Redis, client: ErpClient, monkeypatch: pytest.MonkeyPatch
) -> CredentialProvider:
    monkeypatch.setenv("ERP_CREDENTIAL_MODE", mode)
    get_worker_erp_settings.cache_clear()
    return make_credential_provider(get_worker_erp_settings(), redis, client)


def account(user_id: uuid.UUID, ciphertext: bytes | None) -> ErpAccount:
    return ErpAccount(user_id=user_id, erp_username=USERNAME, secret_ciphertext=ciphertext)


def fetch(client: ErpClient) -> Callable[[str], Awaitable[StudentDetails]]:
    async def call(token: str) -> StudentDetails:
        return await client.get_student_details(token, AUID)

    return call


@pytest.mark.parametrize(
    ("mode", "cls"), [("token_only", TokenOnlyCredentials), ("stored", StoredCredentials)]
)
async def test_factory_follows_the_setting(
    mode: CredentialMode,
    cls: type[CredentialProvider],
    redis: Redis,
    client: ErpClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # D-01
    assert type(provider(mode, redis, client, monkeypatch)) is cls


@pytest.mark.parametrize("mode", ["token_only", "stored"])
async def test_link_caches_token_for_ttl_and_reuses_it(
    mode: CredentialMode,
    redis: Redis,
    client: ErpClient,
    erp: FakeErp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # SYNC-11, ERP-02
    creds = provider(mode, redis, client, monkeypatch)
    user_id = uuid.uuid4()
    result = await creds.link(user_id, USERNAME, seal(TEST_SEAL_PUBLIC_KEY, PASSWORD))
    assert result.login.user_id == ERP_USER_ID

    key = TokenCache.key(user_id)
    assert 0 < await redis.ttl(key) <= TTL_S
    assert json.loads(await redis.get(key)) == {"token": "tok-sentinel-1", "erp_user_id": 101}

    for _ in range(3):
        await creds.call(account(user_id, result.ciphertext_to_store), fetch(client))
    assert (erp.logins, erp.data_calls) == (1, 3)


async def test_token_only_link_keeps_no_ciphertext(
    redis: Redis, client: ErpClient, monkeypatch: pytest.MonkeyPatch
) -> None:  # ERP-07
    creds = provider("token_only", redis, client, monkeypatch)
    result = await creds.link(uuid.uuid4(), USERNAME, seal(TEST_SEAL_PUBLIC_KEY, PASSWORD))
    assert result.ciphertext_to_store is None


async def test_stored_link_keeps_the_ciphertext(
    redis: Redis, client: ErpClient, monkeypatch: pytest.MonkeyPatch
) -> None:  # ERP-07
    creds = provider("stored", redis, client, monkeypatch)
    ciphertext = seal(TEST_SEAL_PUBLIC_KEY, PASSWORD)
    result = await creds.link(uuid.uuid4(), USERNAME, ciphertext)
    assert result.ciphertext_to_store == ciphertext


@pytest.mark.parametrize("mode", ["token_only", "stored"])
async def test_link_with_wrong_password_caches_nothing(
    mode: CredentialMode, redis: Redis, client: ErpClient, monkeypatch: pytest.MonkeyPatch
) -> None:  # ERP-04
    creds = provider(mode, redis, client, monkeypatch)
    user_id = uuid.uuid4()
    with pytest.raises(ErpAuthInvalid):
        await creds.link(user_id, USERNAME, seal(TEST_SEAL_PUBLIC_KEY, "wrong-sentinel"))
    assert not await TokenCache(redis, TTL_S).exists(user_id)


async def test_token_only_without_cached_token_is_session_expired(
    redis: Redis, client: ErpClient, erp: FakeErp, monkeypatch: pytest.MonkeyPatch
) -> None:  # ERP-08
    creds = provider("token_only", redis, client, monkeypatch)
    with pytest.raises(ErpSessionExpired) as info:
        await creds.call(account(uuid.uuid4(), None), fetch(client))
    assert info.value.code == "ERP_SESSION_EXPIRED"
    assert (erp.logins, erp.data_calls) == (0, 0)


async def test_token_only_data_401_drops_token_and_expires_session(
    redis: Redis, client: ErpClient, erp: FakeErp, monkeypatch: pytest.MonkeyPatch
) -> None:  # ERP-11, ERP-08
    creds = provider("token_only", redis, client, monkeypatch)
    user_id = uuid.uuid4()
    await creds.link(user_id, USERNAME, seal(TEST_SEAL_PUBLIC_KEY, PASSWORD))
    erp.expire_tokens()

    with pytest.raises(ErpSessionExpired) as info:
        await creds.call(account(user_id, None), fetch(client))
    assert info.value.code == "ERP_SESSION_EXPIRED"
    assert info.value.__context__ is None
    assert (erp.logins, erp.data_calls) == (1, 1)  # no re-login, no retry
    assert not await TokenCache(redis, TTL_S).exists(user_id)


async def test_stored_cache_miss_logs_in_with_stored_secret(
    redis: Redis, client: ErpClient, erp: FakeErp, monkeypatch: pytest.MonkeyPatch
) -> None:  # ERP-07, SYNC-11
    creds = provider("stored", redis, client, monkeypatch)
    user_id = uuid.uuid4()
    details = await creds.call(
        account(user_id, seal(TEST_SEAL_PUBLIC_KEY, PASSWORD)), fetch(client)
    )
    assert details.current_sem > 0
    assert (erp.logins, erp.data_calls) == (1, 1)
    assert await TokenCache(redis, TTL_S).exists(user_id)


async def test_stored_data_401_relogs_in_once_then_succeeds(
    redis: Redis, client: ErpClient, erp: FakeErp, monkeypatch: pytest.MonkeyPatch
) -> None:  # ERP-11
    creds = provider("stored", redis, client, monkeypatch)
    user_id = uuid.uuid4()
    ciphertext = seal(TEST_SEAL_PUBLIC_KEY, PASSWORD)
    await creds.link(user_id, USERNAME, ciphertext)
    erp.expire_tokens()

    await creds.call(account(user_id, ciphertext), fetch(client))
    assert (erp.logins, erp.data_calls) == (2, 2)
    cached = await TokenCache(redis, TTL_S).get(user_id)
    assert cached is not None and cached.token == "tok-sentinel-2"


async def test_stored_relogin_401_is_auth_invalid(
    redis: Redis, client: ErpClient, erp: FakeErp, monkeypatch: pytest.MonkeyPatch
) -> None:  # ERP-11, ERP-10
    creds = provider("stored", redis, client, monkeypatch)
    user_id = uuid.uuid4()
    ciphertext = seal(TEST_SEAL_PUBLIC_KEY, PASSWORD)
    await creds.link(user_id, USERNAME, ciphertext)
    erp.expire_tokens()
    erp.login_status = 401  # password changed on the ERP

    with pytest.raises(ErpAuthInvalid):
        await creds.call(account(user_id, ciphertext), fetch(client))
    assert (erp.logins, erp.data_calls) == (2, 1)
    assert not await TokenCache(redis, TTL_S).exists(user_id)


async def test_stored_second_401_propagates_after_one_retry(
    redis: Redis, client: ErpClient, erp: FakeErp, monkeypatch: pytest.MonkeyPatch
) -> None:  # ERP-11
    creds = provider("stored", redis, client, monkeypatch)
    user_id = uuid.uuid4()
    ciphertext = seal(TEST_SEAL_PUBLIC_KEY, PASSWORD)
    await creds.link(user_id, USERNAME, ciphertext)
    erp.reject_data = True

    with pytest.raises(ErpTokenRejected) as info:
        await creds.call(account(user_id, ciphertext), fetch(client))
    assert info.value.code == "ERP_SESSION_EXPIRED"
    assert (erp.logins, erp.data_calls) == (2, 2)
    assert not await TokenCache(redis, TTL_S).exists(user_id)


@pytest.mark.parametrize(
    "ciphertext",
    [None, b"garbage", seal(generate_key_pair()[0], PASSWORD)],
    ids=["linked-in-token-only", "corrupt", "rotated-key"],
)
async def test_stored_without_readable_secret_is_session_expired(
    ciphertext: bytes | None,
    redis: Redis,
    client: ErpClient,
    erp: FakeErp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # A-46
    creds = provider("stored", redis, client, monkeypatch)
    with pytest.raises(ErpSessionExpired) as info:
        await creds.call(account(uuid.uuid4(), ciphertext), fetch(client))
    assert info.value.__context__ is None
    assert (erp.logins, erp.data_calls) == (0, 0)


@pytest.mark.parametrize("mode", ["token_only", "stored"])
async def test_logs_carry_no_credentials_or_ids(
    mode: CredentialMode,
    redis: Redis,
    client: ErpClient,
    erp: FakeErp,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # rule 6
    configure_logging()
    creds = provider(mode, redis, client, monkeypatch)
    user_id = uuid.uuid4()
    ciphertext = seal(TEST_SEAL_PUBLIC_KEY, PASSWORD)
    result = await creds.link(user_id, USERNAME, ciphertext)
    erp.expire_tokens()
    expect = pytest.raises(ErpSessionExpired) if mode == "token_only" else nullcontext()
    with expect:
        await creds.call(account(user_id, result.ciphertext_to_store), fetch(client))

    out = capsys.readouterr().out
    assert "erp_token_rejected" in out
    for secret in (USERNAME, PASSWORD, AUID, "tok-sentinel", str(user_id)):
        assert secret not in out
    assert USERNAME not in repr(account(user_id, ciphertext))
