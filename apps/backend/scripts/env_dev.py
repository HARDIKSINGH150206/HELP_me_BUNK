"""`make env-dev`: create or complete `.env` for the local docker compose stack.

Copies `.env.example` to `.env` if `.env` is missing, then fills only values
that are empty or a placeholder with working local ones. A value you have
already set is never changed. Prints variable names only, never values
(CLAUDE.md hard rule 6). Dev only: it refuses a `.env` whose APP_ENV is
staging or production.
"""

import argparse
import os
import re
import secrets
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from app.core.config import PLACEHOLDERS
from scripts.keys import generate_key_pair

# Obviously fake; the bot cannot connect with it. Real tokens look like 123456789:AA…
FAKE_TELEGRAM_BOT_TOKEN = "0:dev-fake-telegram-bot-token"  # noqa: S105 (deliberately fake)

FILLERS: dict[str, Callable[[], str]] = {
    "APP_ENV": lambda: "dev",
    "APP_ORIGIN": lambda: "http://localhost:5173",
    "ERP_CREDENTIAL_MODE": lambda: "token_only",
    # The mock ERP's default token lifetime (3600 s) minus 5 minutes. Provisional
    # until P1-06 measures the real ERP's.
    "ERP_TOKEN_TTL_SECONDS": lambda: "3300",
    "SESSION_SECRET": lambda: secrets.token_urlsafe(48),
    "AUDIT_IP_SALT": lambda: secrets.token_urlsafe(32),
    "TELEGRAM_WEBHOOK_SECRET": lambda: secrets.token_urlsafe(32),
    "TELEGRAM_BOT_TOKEN": lambda: FAKE_TELEGRAM_BOT_TOKEN,
    "TELEGRAM_BOT_USERNAME": lambda: "helpmebunk_dev_bot",
    # The Mailpit container in infra/docker-compose.yml (A-40).
    "SMTP_URL": lambda: "smtp://mailpit:1025",
    "MAIL_FROM": lambda: "noreply@helpmebunk.test",
    "POSTGRES_USER": lambda: "helpmebunk",
    "POSTGRES_DB": lambda: "helpmebunk",
    "POSTGRES_PASSWORD": lambda: secrets.token_hex(24),
    # Empty turns Sentry off in dev (app/core/config.py).
    "SENTRY_DSN_API": lambda: "",
    "SENTRY_DSN_WEB": lambda: "",
    # Empty turns admin alerts off in dev (A-79).
    "ADMIN_TELEGRAM_CHAT_ID": lambda: "",
}
KEY_PAIR = ("ERP_SEAL_PUBLIC_KEY", "ERP_SEAL_PRIVATE_KEY")
# infra/docker-compose.yml puts these into DATABASE_URL unencoded.
URL_PARTS = ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")
_URL_SAFE = re.compile(r"[A-Za-z0-9._~-]*")

_ASSIGNMENT = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")


class EnvDevError(Exception):
    pass


def is_unset(value: str) -> bool:
    bare = value.strip().strip("'\"").strip()
    return bare == "" or bare.lower() in PLACEHOLDERS


def complete_env(lines: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Fill empty or placeholder values. Returns (new lines, names filled, warnings)."""
    values: dict[str, str] = {}
    for line in lines:
        if match := _ASSIGNMENT.match(line):
            values[match[1]] = match[2]

    app_env = values.get("APP_ENV", "")
    if not is_unset(app_env) and app_env.strip() != "dev":
        raise EnvDevError("APP_ENV in .env is not dev; make env-dev only prepares a dev .env")

    wanted: dict[str, str] = {}
    for name, make in FILLERS.items():
        current = values.get(name, "")
        if is_unset(current) and (new := make()) != current:
            wanted[name] = new

    warnings: list[str] = []
    unset_keys = [name for name in KEY_PAIR if is_unset(values.get(name, ""))]
    if len(unset_keys) == len(KEY_PAIR):
        wanted[KEY_PAIR[0]], wanted[KEY_PAIR[1]] = generate_key_pair()
    elif unset_keys:
        # A new pair would not match the half already set.
        warnings.append(
            f"only one of {' / '.join(KEY_PAIR)} is set; left both alone. "
            "Run `make keys` and set both."
        )

    for name in URL_PARTS:
        if name not in wanted and not _URL_SAFE.fullmatch(values.get(name, "").strip()):
            warnings.append(
                f"{name} has characters that break the database URL compose builds "
                "(use only letters, digits, . _ ~ -). Change it, then recreate the "
                "Postgres volume: docker compose -f infra/docker-compose.yml down -v"
            )

    filled: list[str] = []
    out: list[str] = []
    for line in lines:
        match = _ASSIGNMENT.match(line)
        if match and match[1] in wanted and match[1] not in filled:
            out.append(f"{match[1]}={wanted[match[1]]}")
            filled.append(match[1])
        else:
            out.append(line)

    missing = [name for name in wanted if name not in filled]
    if missing:
        out += ["", "# Added by make env-dev"]
        for name in missing:
            out.append(f"{name}={wanted[name]}")
            filled.append(name)
    return out, filled, warnings


def write_private(path: Path, text: str) -> None:
    """Write atomically, readable by the owner only."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".env.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def run(example: Path, env: Path) -> int:
    created = not env.exists()
    source = example if created else env
    lines = source.read_text().splitlines()
    try:
        new_lines, filled, warnings = complete_env(lines)
    except EnvDevError as exc:
        print(f"make env-dev: {exc}", file=sys.stderr)
        return 1

    if created or filled:
        write_private(env, "\n".join(new_lines) + "\n")

    if created:
        print(f"make env-dev: created {env.name} from {example.name}")
    if filled:
        print(f"make env-dev: filled {', '.join(filled)}")
    else:
        print("make env-dev: nothing to fill")
    print("make env-dev: every value you had already set was kept")
    for warning in warnings:
        print(f"make env-dev: warning: {warning}", file=sys.stderr)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--example", type=Path, required=True)
    parser.add_argument("--env", type=Path, required=True)
    args = parser.parse_args()
    sys.exit(run(args.example, args.env))


if __name__ == "__main__":
    main()
