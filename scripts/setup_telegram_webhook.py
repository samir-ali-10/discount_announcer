"""Point Telegram at the Cloudflare Worker for instant 👍/👎 feedback."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv

from discount_announcer.http_client import build_client
from discount_announcer.webhook_client import set_telegram_webhook

load_dotenv(ROOT / ".env")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    webhook_url = os.getenv("TELEGRAM_WEBHOOK_URL", "").strip()
    secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if not bot_token or not webhook_url or not secret:
        raise SystemExit(
            "Set TELEGRAM_BOT_TOKEN, TELEGRAM_WEBHOOK_URL, and TELEGRAM_WEBHOOK_SECRET in .env"
        )
    with build_client(timeout=30) as client:
        body = set_telegram_webhook(
            client,
            bot_token=bot_token,
            webhook_url=webhook_url,
            secret_token=secret,
        )
    logging.info("Webhook set: %s", body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
