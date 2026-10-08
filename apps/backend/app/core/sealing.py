"""Sealed boxes for ERP passwords (SRS ERP-02, SEC-05; ARCHITECTURE §10).

The api seals the password with `ERP_SEAL_PUBLIC_KEY`; only worker-erp holds
`ERP_SEAL_PRIVATE_KEY` and can unseal it (CLAUDE.md hard rule 4). Keys are
base64 of the raw 32-byte Curve25519 keys (`make keys`).

This lives in `core/`, not `erp/`, so the api can seal without importing the
ERP package. Errors never carry a key, a ciphertext or a plaintext, and are
raised outside the `except` block, so they have no `__context__`.
"""

import base64
import binascii

from nacl.exceptions import CryptoError
from nacl.public import PrivateKey, PublicKey, SealedBox

KEY_BYTES = 32


class SealedSecretUnreadable(Exception):
    """A ciphertext the private key can't open: corrupt, or sealed with another key."""


def decode_key(value: str) -> bytes:
    """The raw key from its base64 form. The message never repeats the value."""
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raw = b""
    if len(raw) != KEY_BYTES:
        raise ValueError(f"must be base64 of a {KEY_BYTES}-byte key (make keys)")
    return raw


def seal(public_key: str, plaintext: str) -> bytes:
    return SealedBox(PublicKey(decode_key(public_key))).encrypt(plaintext.encode())


def unseal(private_key: str, ciphertext: bytes) -> str:
    box = SealedBox(PrivateKey(decode_key(private_key)))
    plaintext: str | None = None
    try:
        plaintext = box.decrypt(ciphertext).decode()
    except (CryptoError, UnicodeDecodeError):
        pass
    if plaintext is None:
        raise SealedSecretUnreadable("sealed secret could not be opened")
    return plaintext
