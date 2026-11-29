from __future__ import annotations

import logging
import sys
from dataclasses import dataclass

from discount_announcer.collectors import collect_amazon_eg_deals, collect_noon_eg_deals
from discount_announcer.config import Settings, get_settings
from discount_announcer.dedupe import DedupeStore
from discount_announcer.filters import exclude_womens_categories
from discount_announcer.http_client import build_client
from discount_announcer.models import ProductDeal
from discount_announcer.ranker import pick_winner, rank_deals
from discount_announcer.telegram_publisher import send_deal_photo, send_text_message

logger = logging.getLogger(__name__)


@dataclass
class CollectionResult:
    deals: list[ProductDeal]
    errors: list[str]


def _collect_all(settings: Settings) -> CollectionResult:
    deals: list[ProductDeal] = []
    errors: list[str] = []

    with build_client(timeout=settings.http_timeout) as client:
        try:
            amazon = collect_amazon_eg_deals(
                client, max_candidates=settings.max_candidates_per_site
            )
            logger.info("Amazon EG candidates: %s", len(amazon))
            deals.extend(amazon)
        except Exception as exc:  # noqa: BLE001
            message = f"Amazon EG: {exc}"
            logger.exception(message)
            errors.append(message)

        try:
            noon = collect_noon_eg_deals(
                client, max_candidates=settings.max_candidates_per_site
            )
            logger.info("Noon EG candidates: %s", len(noon))
            deals.extend(noon)
        except Exception as exc:  # noqa: BLE001
            message = f"Noon EG: {exc}"
            logger.exception(message)
            errors.append(message)

    return CollectionResult(deals=deals, errors=errors)


def run_once(settings: Settings | None = None, *, notify_on_empty: bool = True) -> int:
    """
    Run one discount announcement cycle.

    Returns process-style exit code: 0 success, 1 soft failure, 2 hard failure.
    """
    settings = settings or get_settings()
    store = DedupeStore(settings.posted_ids_path, max_size=settings.dedupe_history_size)

    collection = _collect_all(settings)
    filtered = exclude_womens_categories(collection.deals)
    logger.info(
        "Candidates after women's filter: %s (from %s)",
        len(filtered),
        len(collection.deals),
    )

    ranked = rank_deals(filtered)
    winner = pick_winner(ranked, exclude_ids=store.recent_ids())

    with build_client(timeout=settings.http_timeout) as client:
        if winner is None:
            message = (
                "No reliable non-women's discount found this cycle "
                f"(collector errors: {len(collection.errors)})."
            )
            logger.warning(message)
            if collection.errors:
                for err in collection.errors:
                    logger.warning("Collector error detail: %s", err)
            if notify_on_empty:
                try:
                    send_text_message(
                        client,
                        bot_token=settings.telegram_bot_token,
                        chat_id=settings.telegram_chat_id,
                        text=message,
                    )
                except Exception:  # noqa: BLE001
                    logger.exception("Failed to send empty-cycle notice")
            return 1 if collection.errors else 0

        try:
            send_deal_photo(
                client,
                bot_token=settings.telegram_bot_token,
                chat_id=settings.telegram_chat_id,
                ranked=winner,
            )
        except Exception:
            logger.exception("Failed to post winner to Telegram")
            return 2

        store.remember(winner.deal.product_id)
        logger.info(
            "Posted %s score=%.3f pct=%.0f%% save=%.0f",
            winner.deal.product_id,
            winner.score,
            winner.discount_pct * 100,
            winner.savings_egp,
        )

        if collection.errors:
            # Partial success: one site failed but we still posted.
            logger.warning("Completed with partial collector failures: %s", collection.errors)

    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    argv = argv if argv is not None else sys.argv[1:]
    notify_on_empty = "--silent-empty" not in argv
    return run_once(notify_on_empty=notify_on_empty)
