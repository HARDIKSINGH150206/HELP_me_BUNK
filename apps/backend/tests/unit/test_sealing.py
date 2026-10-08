"""Sealed boxes for ERP passwords (SRS ERP-02, SEC-05; ARCHITECTURE §10)."""

import base64

import pytest

from app.core.sealing import SealedSecretUnreadable, decode_key, seal, unseal
from scripts.keys import generate_key_pair
from tests.conftest import TEST_SEAL_PRIVATE_KEY, TEST_SEAL_PUBLIC_KEY

PASSWORD = "pw-sentinel-5512"  # fake


def test_seal_then_unseal_round_trip() -> None:  # ERP-02, SEC-05
    ciphertext = seal(TEST_SEAL_PUBLIC_KEY, PASSWORD)
    assert PASSWORD.encode() not in ciphertext
    assert unseal(TEST_SEAL_PRIVATE_KEY, ciphertext) == PASSWORD


def test_each_seal_is_different() -> None:  # SEC-05
    assert seal(TEST_SEAL_PUBLIC_KEY, PASSWORD) != seal(TEST_SEAL_PUBLIC_KEY, PASSWORD)


def test_make_keys_pair_works_together() -> None:  # SEC-05
    public, private = generate_key_pair()
    assert unseal(private, seal(public, PASSWORD)) == PASSWORD


@pytest.mark.parametrize(
    "ciphertext",
    [
        seal(generate_key_pair()[0], PASSWORD),  # sealed for another key (rotated)
        b"garbage",
        b"",
    ],
)
def test_unreadable_ciphertext(ciphertext: bytes) -> None:  # SEC-05, rule 6
    with pytest.raises(SealedSecretUnreadable) as info:
        unseal(TEST_SEAL_PRIVATE_KEY, ciphertext)
    assert info.value.__context__ is None
    assert info.value.__cause__ is None
    assert PASSWORD not in str(info.value)


@pytest.mark.parametrize(
    "value",
    [
        "not base64!",
        base64.b64encode(b"x" * 31).decode(),
        base64.b64encode(b"x" * 33).decode(),
    ],
)
def test_decode_key_rejects_bad_keys(value: str) -> None:  # SEC-01
    with pytest.raises(ValueError) as info:
        decode_key(value)
    assert value not in str(info.value)
