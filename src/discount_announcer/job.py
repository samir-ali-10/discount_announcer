from __future__ import annotations

import logging
import sys
import time
from dataclasses import dataclass

from discount_announcer.ai_curator import curate_all_categories
from discount_announcer.categories import CATEGORY_ORDER, group_by_category
from discount_announcer.collectors import collect_amazon_eg_deals, collect_noon_eg_deals
from discount_announcer.config import Settings, get_settings
from discount_announcer.dedupe import DedupeStore
from discount_announcer.filters import exclude_womens_categories
from discount_announcer.http_client import build_client
from discount_announcer.models import ProductDeal, RankedDeal
from discount_announcer.ranker import pick_top_n, rank_deals
from discount_announcer.telegram_publisher import publish_category_picks, send_text_message

logger = logging.getLogger(__name__)

TOP_PER_CATEGORY = 4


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


def select_category_winners(
    deals: list[ProductDeal],
    *,
    exclude_ids: set[str] | None = None,
    top_n: int = TOP_PER_CATEGORY,
) -> dict[str, list[RankedDeal]]:
    """Rank within each category and keep up to top_n deals per category."""
    exclude_ids = set(exclude_ids or set())
    grouped = group_by_category(deals)
    winners: dict[str, list[RankedDeal]] = {}

    for category in CATEGORY_ORDER:
        bucket = grouped.get(category) or []
        if not bucket:
            continue
        ranked = rank_deals(bucket)
        picks = pick_top_n(ranked, n=top_n, exclude_ids=exclude_ids)
        if not picks:
            continue
        winners[category] = picks
        # Avoid repeating the same product across categories in one run.
        exclude_ids.update(item.deal.product_id for item in picks)

    return winners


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

    # Rule-based shortlist first (wider pool for the AI curator).
    shortlists = select_category_winners(
        filtered,
        exclude_ids=store.recent_ids(),
        top_n=max(TOP_PER_CATEGORY, settings.ai_shortlist_size),
    )

    with build_client(timeout=settings.http_timeout) as client:
        winners = curate_all_categories(
            client,
            shortlists,
            top_n=TOP_PER_CATEGORY,
            api_key=settings.openrouter_api_key,
            model=settings.openrouter_model,
            enabled=settings.ai_curator_enabled,
        )
        total_posts = sum(len(items) for items in winners.values())

        if total_posts == 0:
            message = (
                "No reliable non-women's discounts found this cycle "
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

        ai_on = bool(settings.ai_curator_enabled and settings.openrouter_api_key)
        header = (
            f"Discount roundup: top {TOP_PER_CATEGORY} AI-curated deals "
            f"per category ({total_posts} products)"
            if ai_on
            else (
                f"Discount roundup: top {TOP_PER_CATEGORY} deals "
                f"per category ({total_posts} products)"
            )
        )

        try:
            send_text_message(
                client,
                bot_token=settings.telegram_bot_token,
                chat_id=settings.telegram_chat_id,
                text=header,
            )
            posted_ids: list[str] = []
            for category in CATEGORY_ORDER:
                picks = winners.get(category) or []
                if not picks:
                    continue
                ids = publish_category_picks(
                    client,
                    bot_token=settings.telegram_bot_token,
                    chat_id=settings.telegram_chat_id,
                    category=category,
                    picks=picks,
                )
                posted_ids.extend(ids)
                time.sleep(0.6)
        except Exception:
            logger.exception("Failed while posting category deals to Telegram")
            return 2

        for product_id in posted_ids:
            store.remember(product_id)

        logger.info(
            "Posted %s products across %s categories (ai_curator=%s)",
            len(posted_ids),
            len(winners),
            ai_on,
        )
        if collection.errors:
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
