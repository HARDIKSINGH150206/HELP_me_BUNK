"""`make keys`: generate a sealed-box key pair (ARCHITECTURE §10).

Keys are the raw 32-byte Curve25519 keys, base64-encoded. ERP_SEAL_PUBLIC_KEY
goes to the api only; ERP_SEAL_PRIVATE_KEY goes to worker-erp only (CLAUDE.md
hard rule 4). This command prints both, so run it only where you are about to
paste them into a secret store or your own .env.
"""

import base64

from nacl.public import PrivateKey


def generate_key_pair() -> tuple[str, str]:
    """Return (public, private), each base64 of the raw 32-byte key."""
    private = PrivateKey.generate()
    return (
        base64.b64encode(bytes(private.public_key)).decode(),
        base64.b64encode(bytes(private)).decode(),
    )


def main() -> None:
    public, private = generate_key_pair()
    print(f"ERP_SEAL_PUBLIC_KEY={public}")
    print(f"ERP_SEAL_PRIVATE_KEY={private}")


if __name__ == "__main__":
    main()
