"""Password hashing, password rules and session-cookie signing (SRS AUTH-02, AUTH-03, AUTH-04).

Argon2id with the argon2-cffi defaults. Hashing is CPU-heavy, so it runs in a
worker thread to keep the event loop free. Plain passwords are never stored or
logged (CLAUDE.md hard rule 6).

The breached-password list is SecLists `10-million-password-list-top-100000.txt`
(MIT, see `data/LICENSE-SecLists`), vendored from SecLists commit 2d5dc75, the
last one that has it under that name (A-25).
"""

import hashlib
import hmac
from functools import lru_cache
from pathlib import Path

import anyio.to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

BREACHED_LIST = Path(__file__).parent / "data" / "breached-passwords.txt"
PASSWORD_MIN = 8
PASSWORD_MAX = 128

_hasher = PasswordHasher()
# Verified against when the username is unknown, so a login takes as long
# whether or not the account exists (AUTH-05).
_DUMMY_HASH = _hasher.hash("not-a-real-password")


@lru_cache(maxsize=1)
def _breached() -> frozenset[str]:
    with BREACHED_LIST.open(encoding="utf-8") as f:
        return frozenset(line.strip().lower() for line in f if line.strip())


def is_breached(password: str) -> bool:
    """True if the password is on the bundled list (case-insensitive)."""
    return password.lower() in _breached()


async def hash_password(password: str) -> str:
    return await anyio.to_thread.run_sync(_hasher.hash, password)


def _verify(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


async def verify_password(password_hash: str | None, password: str) -> bool:
    """Check a password. With no hash (unknown user) it does the same work and returns False."""
    if password_hash is None:
        await anyio.to_thread.run_sync(_verify, _DUMMY_HASH, password)
        return False
    return await anyio.to_thread.run_sync(_verify, password_hash, password)


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def sign(value: str, secret: str) -> str:
    """`value.signature`, HMAC-SHA256 over the value."""
    mac = hmac.new(secret.encode(), value.encode(), hashlib.sha256).hexdigest()
    return f"{value}.{mac}"


def unsign(signed: str, secret: str) -> str | None:
    """The value if the signature is valid, else None."""
    value, _, mac = signed.rpartition(".")
    if not value:
        return None
    expected = hmac.new(secret.encode(), value.encode(), hashlib.sha256).hexdigest()
    return value if hmac.compare_digest(mac, expected) else None


def keyed_hash(value: str, key: str) -> str:
    """HMAC-SHA256 hex digest, so IPs and usernames never appear as Redis key names."""
    return hmac.new(key.encode(), value.encode(), hashlib.sha256).hexdigest()
