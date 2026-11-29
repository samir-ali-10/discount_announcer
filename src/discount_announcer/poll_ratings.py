from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

import httpx

from discount_announcer.config import Settings, get_settings
from discount_announcer.http_client import build_client
from discount_announcer.rating_store import RatingStore
from discount_announcer.telegram_publisher import (
    _post_telegram,
    answer_callback_query,
)
from discount_announcer.webhook_client import export_ratings_remote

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


def _safe_answer(
    client: httpx.Client,
    *,
    bot_token: str,
    callback_query_id: str,
    text: str,
) -> bool:
    """Return True if Telegram accepted the answer (needed for instant UI feedback)."""
    try:
        answer_callback_query(
            client,
            bot_token=bot_token,
            callback_query_id=callback_query_id,
            text=text,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not answer callback %s: %s", callback_query_id, exc)
        return False


def _ensure_polling_mode(client: httpx.Client, *, bot_token: str) -> None:
    """Make sure no webhook is set, otherwise getUpdates receives nothing."""
    try:
        _post_telegram(
            client,
            bot_token=bot_token,
            method="deleteWebhook",
            payload={"drop_pending_updates": False},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("deleteWebhook failed: %s", exc)


def _update_vote_buttons(
    client: httpx.Client,
    *,
    bot_token: str,
    chat_id: str,
    message_id: int,
    product_ref: str,
    up: int,
    down: int,
) -> None:
    """Show live counts on the buttons after a vote."""
    markup = {
        "inline_keyboard": [
            [
                {"text": f"👍 {up}", "callback_data": f"r:1:{product_ref}"},
                {"text": f"👎 {down}", "callback_data": f"r:0:{product_ref}"},
            ]
        ]
    }
    try:
        _post_telegram(
            client,
            bot_token=bot_token,
            method="editMessageReplyMarkup",
            payload={
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_markup": json.dumps(markup),
            },
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not update vote buttons: %s", exc)


def sync_from_webhook(
    client: httpx.Client,
    *,
    settings: Settings,
    store: RatingStore,
) -> int:
    """Merge instant webhook votes into the local ratings file."""
    if not settings.webhook_enabled:
        return 0
    payload = export_ratings_remote(
        client,
        webhook_url=settings.telegram_webhook_url or "",
        sync_secret=settings.webhook_sync_secret or "",
    )
    if not payload:
        return 0
    before = store.summary()["total_ratings"]
    store.merge_from_dict(payload)
    after = store.summary()["total_ratings"]
    gained = max(0, after - before)
    logger.info(
        "Synced webhook ratings (local total %s → %s, +%s)",
        before,
        after,
        gained,
    )
    return gained


def process_updates(
    client: httpx.Client,
    *,
    settings: Settings,
    store: RatingStore,
    long_poll_timeout: int = 0,
) -> int:
    offset = _load_offset(settings.telegram_offset_path)
    body = _post_telegram(
        client,
        bot_token=settings.telegram_bot_token,
        method="getUpdates",
        payload={
            "offset": offset,
            "timeout": max(0, int(long_poll_timeout)),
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
                _safe_answer(
                    client,
                    bot_token=settings.telegram_bot_token,
                    callback_query_id=callback_id,
                    text="Could not read that rating.",
                )
            continue

        rating, ref = parsed
        product_id = store.resolve_ref(ref)
        if not product_id:
            _safe_answer(
                client,
                bot_token=settings.telegram_bot_token,
                callback_query_id=callback_id,
                text="Thanks — rating noted.",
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
        label = "Thanks for the 👍!" if rating == "up" else "Thanks for the 👎!"
        detail = f"{label} ({result['up']} up / {result['down']} down)"
        answered = _safe_answer(
            client,
            bot_token=settings.telegram_bot_token,
            callback_query_id=callback_id,
            text=detail[:200],
        )
        if answered and message_id is not None:
            _update_vote_buttons(
                client,
                bot_token=settings.telegram_bot_token,
                chat_id=chat_id,
                message_id=int(message_id),
                product_ref=ref,
                up=int(result["up"]),
                down=int(result["down"]),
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


def listen_for_ratings(
    *,
    settings: Settings | None = None,
    listen_seconds: int = 300,
) -> int:
    """
    Fallback long-poll when the Cloudflare webhook is not configured.

    With webhook mode enabled this just syncs remote votes and returns.
    """
    settings = settings or get_settings()
    store = RatingStore(settings.ratings_path)

    with build_client(timeout=max(settings.http_timeout, 40)) as client:
        if settings.webhook_enabled:
            total = sync_from_webhook(client, settings=settings, store=store)
            summary = store.summary()
            logger.info(
                "Webhook sync finished: gained=%s total_ratings=%s products_rated=%s",
                total,
                summary["total_ratings"],
                summary["products_rated"],
            )
            return total

        deadline = time.time() + max(0, listen_seconds)
        total = 0
        _ensure_polling_mode(client, bot_token=settings.telegram_bot_token)
        while time.time() < deadline:
            remaining = int(deadline - time.time())
            if remaining <= 0:
                break
            long_poll = min(25, remaining)
            try:
                total += process_updates(
                    client,
                    settings=settings,
                    store=store,
                    long_poll_timeout=long_poll,
                )
            except Exception:  # noqa: BLE001
                logger.exception("Error while listening for ratings")
                time.sleep(2)

    summary = store.summary()
    logger.info(
        "Listen finished: processed=%s total_ratings=%s products_rated=%s",
        total,
        summary["total_ratings"],
        summary["products_rated"],
    )
    return total


def run_once(settings: Settings | None = None, *, listen_seconds: int = 0) -> int:
    settings = settings or get_settings()
    store = RatingStore(settings.ratings_path)

    with build_client(timeout=max(settings.http_timeout, 40)) as client:
        if settings.webhook_enabled:
            sync_from_webhook(client, settings=settings, store=store)
            summary = store.summary()
            logger.info(
                "Webhook mode: synced ratings (total_ratings=%s, products_rated=%s)",
                summary["total_ratings"],
                summary["products_rated"],
            )
            return 0

        if listen_seconds > 0:
            listen_for_ratings(settings=settings, listen_seconds=listen_seconds)
            return 0

        _ensure_polling_mode(client, bot_token=settings.telegram_bot_token)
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
    argv = list(sys.argv[1:] if argv is None else argv)
    listen_seconds = 0
    if "--listen-seconds" in argv:
        idx = argv.index("--listen-seconds")
        try:
            listen_seconds = int(argv[idx + 1])
        except (IndexError, ValueError):
            listen_seconds = 300
    return run_once(listen_seconds=listen_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
