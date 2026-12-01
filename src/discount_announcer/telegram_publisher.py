from __future__ import annotations

import logging
import time
from html import escape
from typing import Any

import httpx

from discount_announcer.models import RankedDeal

logger = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org"


def _api_url(bot_token: str, method: str) -> str:
    return f"{TELEGRAM_API}/bot{bot_token}/{method}"


def _post_telegram(
    client: httpx.Client,
    *,
    bot_token: str,
    method: str,
    payload: dict,
    max_retries: int = 5,
) -> dict:
    # Avoid logging the bot token: httpx logs request URLs at INFO.
    previous_level = logging.getLogger("httpx").level
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        last_error: Exception | None = None
        for attempt in range(max_retries):
            response = client.post(
                _api_url(bot_token, method), data=payload, timeout=60.0
            )
            if response.status_code == 429:
                retry_after = 3
                try:
                    retry_after = int(
                        (response.json().get("parameters") or {}).get("retry_after") or 3
                    )
                except Exception:  # noqa: BLE001
                    pass
                logger.warning(
                    "Telegram rate-limited on %s; sleeping %ss (attempt %s/%s)",
                    method,
                    retry_after,
                    attempt + 1,
                    max_retries,
                )
                time.sleep(max(1, retry_after) + 1)
                continue
            try:
                response.raise_for_status()
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                time.sleep(1.5 * (attempt + 1))
                continue
            body = response.json()
            if not body.get("ok"):
                params = body.get("parameters") or {}
                if "retry_after" in params and attempt < max_retries - 1:
                    retry_after = int(params.get("retry_after") or 3)
                    logger.warning(
                        "Telegram flood control on %s; sleeping %ss",
                        method,
                        retry_after,
                    )
                    time.sleep(max(1, retry_after) + 1)
                    continue
                raise RuntimeError(f"Telegram API error: {body}")
            return body
        if last_error:
            raise last_error
        raise RuntimeError(f"Telegram API failed after retries for {method}")
    finally:
        logging.getLogger("httpx").setLevel(previous_level)


def format_caption(ranked: RankedDeal, *, category: str | None = None) -> str:
    deal = ranked.deal
    pct = int(round(ranked.discount_pct * 100))
    savings = int(round(ranked.savings_egp))
    title = escape(deal.title[:120])
    source = escape(deal.source.value)
    url = deal.product_url
    category_line = f"Category: <b>{escape(category)}</b>\n" if category else ""

    return (
        f"{category_line}"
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
    category: str | None = None,
    disable_notification: bool = False,
) -> dict:
    caption = format_caption(ranked, category=category)
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "photo": ranked.deal.image_url,
        "caption": caption,
        "parse_mode": "HTML",
        "disable_notification": disable_notification,
    }

    logger.info(
        "Posting %s (%s) from %s",
        ranked.deal.product_id,
        category or "n/a",
        ranked.deal.source.value,
    )
    return _post_telegram(
        client,
        bot_token=bot_token,
        method="sendPhoto",
        payload=payload,
    )


def send_text_message(
    client: httpx.Client,
    *,
    bot_token: str,
    chat_id: str,
    text: str,
    disable_notification: bool = False,
) -> dict:
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
        "disable_notification": disable_notification,
    }
    return _post_telegram(
        client,
        bot_token=bot_token,
        method="sendMessage",
        payload=payload,
    )


def publish_category_picks(
    client: httpx.Client,
    *,
    bot_token: str,
    chat_id: str,
    category: str,
    picks: list[RankedDeal],
) -> list[str]:
    """Post a category header + up to 4 deal photos. Returns posted product IDs."""
    if not picks:
        return []

    send_text_message(
        client,
        bot_token=bot_token,
        chat_id=chat_id,
        text=f"Top {len(picks)} deals — {category}",
        disable_notification=False,
    )
    posted: list[str] = []
    for index, ranked in enumerate(picks):
        try:
            send_deal_photo(
                client,
                bot_token=bot_token,
                chat_id=chat_id,
                ranked=ranked,
                category=category,
                disable_notification=True,
            )
            posted.append(ranked.deal.product_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "Failed to post %s in %s: %s",
                ranked.deal.product_id,
                category,
                exc,
            )
        if index < len(picks) - 1:
            time.sleep(1.4)
    return posted
