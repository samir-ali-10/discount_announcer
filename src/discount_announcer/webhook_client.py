from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urljoin

import httpx

logger = logging.getLogger(__name__)

# Telegram secret_token: 1-256 chars of A-Z a-z 0-9 _ -
_TELEGRAM_SECRET_RE = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


def _base_url(webhook_url: str) -> str:
    """Normalize worker root from the Telegram webhook path."""
    url = webhook_url.strip().rstrip("/")
    if url.endswith("/telegram"):
        url = url[: -len("/telegram")]
    return url.rstrip("/") + "/"


def register_products_remote(
    client: httpx.Client,
    *,
    webhook_url: str,
    sync_secret: str,
    products: list[dict[str, Any]],
) -> bool:
    """Push product refs so the Cloudflare Worker can answer thumbs instantly."""
    if not webhook_url or not sync_secret or not products:
        return False
    endpoint = urljoin(_base_url(webhook_url), "register")
    try:
        response = client.post(
            endpoint,
            headers={
                "Authorization": f"Bearer {sync_secret}",
                "Content-Type": "application/json",
            },
            json={"products": products},
            timeout=30.0,
        )
        response.raise_for_status()
        logger.info("Synced %s products to instant-rating webhook", len(products))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Webhook product sync failed: %s", exc)
        return False


def export_ratings_remote(
    client: httpx.Client,
    *,
    webhook_url: str,
    sync_secret: str,
) -> dict[str, Any] | None:
    """Pull ratings captured by the webhook Worker into local ratings.json."""
    if not webhook_url or not sync_secret:
        return None
    endpoint = urljoin(_base_url(webhook_url), "export")
    try:
        response = client.get(
            endpoint,
            headers={"Authorization": f"Bearer {sync_secret}"},
            timeout=30.0,
        )
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, dict) else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("Webhook ratings export failed: %s", exc)
        return None


def set_telegram_webhook(
    client: httpx.Client,
    *,
    bot_token: str,
    webhook_url: str,
    secret_token: str,
) -> dict[str, Any]:
    """Point Telegram at the Worker so thumbs get answered immediately."""
    secret_token = secret_token.strip()
    if not _TELEGRAM_SECRET_RE.fullmatch(secret_token):
        raise ValueError(
            "TELEGRAM_WEBHOOK_SECRET must be 1-256 chars using only "
            "A-Z, a-z, 0-9, _ or - (Telegram rejects symbols like @)."
        )

    telegram_endpoint = webhook_url.strip()
    if not telegram_endpoint.endswith("/telegram"):
        telegram_endpoint = telegram_endpoint.rstrip("/") + "/telegram"
    response = client.post(
        f"https://api.telegram.org/bot{bot_token}/setWebhook",
        json={
            "url": telegram_endpoint,
            "secret_token": secret_token,
            "allowed_updates": ["callback_query"],
            "drop_pending_updates": False,
        },
        timeout=30.0,
    )
    try:
        body = response.json()
    except Exception:  # noqa: BLE001
        body = {"ok": False, "description": response.text}
    if response.is_error or not body.get("ok"):
        raise RuntimeError(
            f"setWebhook failed ({response.status_code}): "
            f"{body.get('description') or body}"
        )
    return body
