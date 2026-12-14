"""Seed students for the k6 load tests (P8-05; tools/load/README.md). Dev only.

    python -m scripts.load_seed --users 1000 > tools/load/sessions.json

Creates `load_0001`…: an app account, a [stored] ERP link to the mock ERP
(username = the account's mock ERP username, the mock's fixed fake password,
sealed with ERP_SEAL_PUBLIC_KEY) and a signed-in session. Prints the session
cookies as JSON on stdout for k6. Removes earlier `load_` accounts first. Refuses
to run unless APP_ENV is dev, so it can never touch staging or production data
(hard rule 1: the mock ERP's invented credentials only).
"""

import argparse
import asyncio
import json
import sys
import uuid

from redis.asyncio import Redis
from sqlalchemy import delete, insert
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import get_settings
from app.core.sealing import seal
from app.core.security import hash_password
from app.core.sessions import COOKIE_NAME, cookie_value, create_session
from app.db.models import ErpLink, User

PREFIX = "load_"
MOCK_ERP_PASSWORD = "mock-password"  # noqa: S105 (the mock ERP's fixed fake password, A-44)
ERP_STUDENT_ID = "2001"  # the mock's student id
SEMESTER = 5


async def seed(users: int) -> list[dict[str, str]]:
    settings = get_settings()
    if settings.APP_ENV != "dev":
        raise SystemExit("load_seed runs only with APP_ENV=dev")
    engine = create_async_engine(settings.DATABASE_URL)
    redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    password_hash = await hash_password("load-test-password-not-real")
    ciphertext = seal(settings.ERP_SEAL_PUBLIC_KEY, MOCK_ERP_PASSWORD)
    ids = [uuid.uuid4() for _ in range(users)]
    names = [f"{PREFIX}{i:04d}" for i in range(1, users + 1)]
    try:
        async with AsyncSession(engine) as db:
            await db.execute(delete(User).where(User.username.like(f"{PREFIX}%")))
            await db.execute(
                insert(User),
                [
                    {
                        "id": uid,
                        "username": name,
                        "email": f"{name}@load.test",
                        "password_hash": password_hash,
                    }
                    for uid, name in zip(ids, names, strict=True)
                ],
            )
            await db.execute(
                insert(ErpLink),
                [
                    {
                        "user_id": uid,
                        "erp_username": name,
                        "erp_user_id": f"load-{name}",
                        "erp_student_id": ERP_STUDENT_ID,
                        "secret_ciphertext": ciphertext,
                        "status": "active",
                        "semester_no": SEMESTER,
                    }
                    for uid, name in zip(ids, names, strict=True)
                ],
            )
            await db.commit()
        out = []
        for uid in ids:
            sid = await create_session(redis, uid)
            out.append({"cookie": f"{COOKIE_NAME}={cookie_value(sid, settings.SESSION_SECRET)}"})
        return out
    finally:
        await redis.aclose()
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed load-test students (dev only).")
    parser.add_argument("--users", type=int, default=1000)
    args = parser.parse_args()
    sessions = asyncio.run(seed(args.users))
    json.dump(sessions, sys.stdout)
    print(f"seeded {len(sessions)} students", file=sys.stderr)


if __name__ == "__main__":
    main()
