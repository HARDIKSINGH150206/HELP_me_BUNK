"""`make admin ACCOUNT=<username>`: let an account open /admin (AUTHZ-03; A-73).

    python -m scripts.make_admin <username>            # grant
    python -m scripts.make_admin <username> --revoke   # take it away

Needs only DATABASE_URL. Run it where the api runs (`make admin` uses the api
container). The change applies on the account's next request.
"""

import argparse
import asyncio
import sys

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import DatabaseSettings
from app.services.users import set_admin


async def run(database_url: str, username: str, admin: bool) -> bool:
    engine = create_async_engine(database_url)
    try:
        async with AsyncSession(engine) as db:
            return await set_admin(db, username, admin)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Grant or revoke admin access.")
    parser.add_argument("username")
    parser.add_argument("--revoke", action="store_true", help="remove admin access")
    args = parser.parse_args(argv)
    found = asyncio.run(run(DatabaseSettings().DATABASE_URL, args.username, not args.revoke))
    if not found:
        print(f"No account called {args.username!r}.", file=sys.stderr)
        return 1
    print(f"{args.username} {'is no longer' if args.revoke else 'is now'} an admin.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
