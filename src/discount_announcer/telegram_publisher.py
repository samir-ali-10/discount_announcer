from __future__ import annotations

import logging
from html import escape

import httpx

from discount_announcer.models import RankedDeal

logger = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org"


def _api_url(bot_token: str, method: str) -> str:
    return f"{TELEGRAM_API}/bot{bot_token}/{method}"


def format_caption(ranked: RankedDeal) -> str:
    deal = ranked.deal
    pct = int(round(ranked.discount_pct * 100))
    savings = int(round(ranked.savings_egp))
    title = escape(deal.title[:120])
    source = escape(deal.source.value)
    url = deal.product_url

    return (
        f"<b>{title}</b>\n"
        f"Source: <b>{source}</b>\n"
        f"Discount: {pct}% off · Save ~{savings} EGP\n"
        f"Now: {deal.current_price:,.0f} EGP "
        f"(was {deal.original_price:,.0f} EGP)\n"
        f'<a href="{url}">Open product</a>'
    )


def send_deal_photo(
    client: httpx.Client,
    *,
    bot_token: str,
    chat_id: str,
    ranked: RankedDeal,
) -> dict:
    caption = format_caption(ranked)
    payload = {
        "chat_id": chat_id,
        "photo": ranked.deal.image_url,
        "caption": caption,
        "parse_mode": "HTML",
        "disable_notification": False,
    }
    logger.info(
        "Posting winner %s from %s to chat %s",
        ranked.deal.product_id,
        ranked.deal.source.value,
        chat_id,
    )
    # Avoid logging the bot token: httpx logs request URLs at INFO.
    previous_level = logging.getLogger("httpx").level
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        response = client.post(_api_url(bot_token, "sendPhoto"), data=payload, timeout=60.0)
    finally:
        logging.getLogger("httpx").setLevel(previous_level)
    response.raise_for_status()
    body = response.json()
    if not body.get("ok"):
        raise RuntimeError(f"Telegram API error: {body}")
    return body


def send_text_message(
    client: httpx.Client,
    *,
    bot_token: str,
    chat_id: str,
    text: str,
) -> dict:
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    previous_level = logging.getLogger("httpx").level
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        response = client.post(_api_url(bot_token, "sendMessage"), data=payload, timeout=60.0)
    finally:
        logging.getLogger("httpx").setLevel(previous_level)
    response.raise_for_status()
    body = response.json()
    if not body.get("ok"):
        raise RuntimeError(f"Telegram API error: {body}")
    return body
