from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

import httpx

from discount_announcer.config import Settings, get_settings
from discount_announcer.http_client import build_client
from discount_announcer.rating_store import RatingStore
from discount_announcer.telegram_publisher import answer_callback_query, _post_telegram

logger = logging.getLogger(__name__)


def _load_offset(path: Path) -> int:
    if not path.exists():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return int(data.get("offset") or 0)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return 0


def _save_offset(path: Path, offset: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"offset": offset}, indent=2), encoding="utf-8")


def _parse_callback_data(data: str) -> tuple[str, str] | None:
    # Expected: r:1:<ref> or r:0:<ref>
    parts = (data or "").split(":", 2)
    if len(parts) != 3 or parts[0] != "r" or parts[1] not in {"0", "1"}:
        return None
    rating = "up" if parts[1] == "1" else "down"
    ref = parts[2].strip()
    if not ref:
        return None
    return rating, ref


def process_updates(
    client: httpx.Client,
    *,
    settings: Settings,
    store: RatingStore,
) -> int:
    offset = _load_offset(settings.telegram_offset_path)
    body = _post_telegram(
        client,
        bot_token=settings.telegram_bot_token,
        method="getUpdates",
        payload={
            "offset": offset,
            "timeout": 0,
            "allowed_updates": json.dumps(["callback_query"]),
        },
    )
    updates = body.get("result") or []
    processed = 0
    next_offset = offset

    for update in updates:
        update_id = int(update.get("update_id") or 0)
        next_offset = max(next_offset, update_id + 1)
        callback = update.get("callback_query") or {}
        if not callback:
            continue

        callback_id = str(callback.get("id") or "")
        data = str(callback.get("data") or "")
        parsed = _parse_callback_data(data)
        from_user = callback.get("from") or {}
        message = callback.get("message") or {}
        chat = message.get("chat") or {}

        if not parsed or not callback_id:
            if callback_id:
                answer_callback_query(
                    client,
                    bot_token=settings.telegram_bot_token,
                    callback_query_id=callback_id,
                    text="Could not read that rating.",
                )
            continue

        rating, ref = parsed
        product_id = store.resolve_ref(ref)
        if not product_id:
            answer_callback_query(
                client,
                bot_token=settings.telegram_bot_token,
                callback_query_id=callback_id,
                text="This deal rating expired.",
            )
            continue

        user_id = int(from_user.get("id") or 0)
        username = from_user.get("username")
        chat_id = str(chat.get("id") or settings.telegram_chat_id)
        message_id = message.get("message_id")

        result = store.add_rating(
            product_id=product_id,
            rating=rating,  # type: ignore[arg-type]
            user_id=user_id,
            username=username,
            chat_id=chat_id,
            message_id=int(message_id) if message_id is not None else None,
        )
        label = "Thanks! 👍" if rating == "up" else "Noted 👎"
        detail = f"{label} ({result['up']}👍 / {result['down']}👎)"
        answer_callback_query(
            client,
            bot_token=settings.telegram_bot_token,
            callback_query_id=callback_id,
            text=detail[:200],
        )
        processed += 1
        logger.info(
            "Saved rating %s for %s by user %s",
            rating,
            product_id,
            user_id,
        )

    _save_offset(settings.telegram_offset_path, next_offset)
    return processed


def run_once(settings: Settings | None = None) -> int:
    settings = settings or get_settings()
    store = RatingStore(settings.ratings_path)
    with build_client(timeout=settings.http_timeout) as client:
        processed = process_updates(client, settings=settings, store=store)
    summary = store.summary()
    logger.info(
        "Processed %s rating updates (total_ratings=%s, products_rated=%s)",
        processed,
        summary["total_ratings"],
        summary["products_rated"],
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    return run_once()


if __name__ == "__main__":
    raise SystemExit(main())
