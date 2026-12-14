"""`make telegram-webhook`: point Telegram at this deployment's webhook (P6-01; ARCHITECTURE §14).

Run where the api's settings are (it reads TELEGRAM_BOT_TOKEN,
TELEGRAM_WEBHOOK_SECRET and APP_ORIGIN), once per deploy or after rotating the
secret:

    python -m scripts.telegram_webhook          # setWebhook (the default)
    python -m scripts.telegram_webhook info     # getWebhookInfo
    python -m scripts.telegram_webhook delete   # deleteWebhook

The webhook URL is `APP_ORIGIN` + `/api/v1/telegram/webhook`; Telegram accepts
only HTTPS. Nothing printed contains the token or the secret.
"""

import argparse
import asyncio

from app.bot.client import TelegramClient, make_http_client
from app.bot.models import ALLOWED_UPDATES
from app.core.config import get_settings
from app.main import API_PREFIX

WEBHOOK_PATH = f"{API_PREFIX}/telegram/webhook"


def webhook_url(app_origin: str) -> str:
    url = app_origin.rstrip("/") + WEBHOOK_PATH
    if not url.startswith("https://"):
        raise SystemExit("APP_ORIGIN must be https://: Telegram only delivers to HTTPS webhooks")
    return url


async def run(action: str, client: TelegramClient, app_origin: str, secret: str) -> str:
    if action == "set":
        url = webhook_url(app_origin)
        await client.set_webhook(url, secret, list(ALLOWED_UPDATES))
        return f"webhook set: {url}"
    if action == "delete":
        await client.delete_webhook()
        return "webhook deleted"
    info = await client.get_webhook_info()
    keys = ("url", "pending_update_count", "last_error_date", "last_error_message")
    return "\n".join(f"{k}: {info.get(k, '')}" for k in keys)


async def _main(action: str) -> None:
    settings = get_settings()
    async with make_http_client() as http:
        client = TelegramClient(http, settings.TELEGRAM_BOT_TOKEN)
        print(await run(action, client, settings.APP_ORIGIN, settings.TELEGRAM_WEBHOOK_SECRET))


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage the Telegram webhook.")
    parser.add_argument("action", nargs="?", default="set", choices=("set", "info", "delete"))
    asyncio.run(_main(parser.parse_args().action))


if __name__ == "__main__":
    main()
