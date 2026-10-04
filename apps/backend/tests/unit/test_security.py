import hashlib

from app.core.security import (
    BREACHED_LIST,
    hash_password,
    is_breached,
    keyed_hash,
    sign,
    unsign,
    verify_password,
)

# SecLists 10-million-password-list-top-100000.txt at commit 2d5dc75 (A-25).
BREACHED_LIST_SHA256 = "e30e15faecc8db2d3181c3126e3b2c0cd5c187af10a5e4e83babfa157edab188"


def test_breached_list_is_the_pinned_file() -> None:  # AUTH-03
    data = BREACHED_LIST.read_bytes()
    assert hashlib.sha256(data).hexdigest() == BREACHED_LIST_SHA256
    assert (BREACHED_LIST.parent / "LICENSE-SecLists").read_text().startswith("MIT License")


def test_breached_check_is_case_insensitive() -> None:  # AUTH-03
    assert is_breached("password1")
    assert is_breached("PassWord1")
    assert not is_breached("correct-horse-battery-staple-42")


async def test_hash_is_argon2id_and_verifies() -> None:  # AUTH-02
    hashed = await hash_password("a-long-test-passphrase")
    assert hashed.startswith("$argon2id$")
    assert "a-long-test-passphrase" not in hashed
    assert await verify_password(hashed, "a-long-test-passphrase")
    assert not await verify_password(hashed, "a-long-test-passphrasf")


async def test_verify_without_a_hash_is_false() -> None:  # AUTH-05
    assert not await verify_password(None, "anything")
    assert not await verify_password("not-a-hash", "anything")


def test_signed_value_round_trips_and_rejects_tampering() -> None:  # AUTH-04
    signed = sign("abc", "k" * 32)
    assert unsign(signed, "k" * 32) == "abc"
    assert unsign(signed, "j" * 32) is None
    assert unsign("abd" + signed[3:], "k" * 32) is None
    assert unsign("no-signature", "k" * 32) is None
    assert unsign(".", "k" * 32) is None


def test_keyed_hash_hides_the_value() -> None:  # SEC-04
    digest = keyed_hash("203.0.113.7", "salt")
    assert "203.0.113.7" not in digest
    assert digest == keyed_hash("203.0.113.7", "salt")
    assert digest != keyed_hash("203.0.113.7", "other")
