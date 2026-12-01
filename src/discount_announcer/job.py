from __future__ import annotations

import logging
import sys
import time
from dataclasses import dataclass

from discount_announcer.ai_client import make_ai_call
from discount_announcer.categories import CATEGORY_ORDER, group_by_category
from discount_announcer.category_guard import guard_categories
from discount_announcer.collectors import collect_amazon_eg_deals, collect_noon_eg_deals
from discount_announcer.config import Settings, get_settings
from discount_announcer.dedupe import DedupeStore
from discount_announcer.filters import exclude_womens_categories
from discount_announcer.group_prefs import (
    collect_updates,
    compute_category_plan,
    is_poll_due,
    save_state,
    send_preference_polls,
)
from discount_announcer.http_client import build_client
from discount_announcer.models import ProductDeal, RankedDeal
from discount_announcer.ranker import pick_top_n, rank_deals
from discount_announcer.telegram_publisher import publish_category_picks, send_text_message
from discount_announcer.wishes import apply_wishes, resolve_wishes

logger = logging.getLogger(__name__)

DEFAULT_TOP_PER_CATEGORY = 6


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


def build_ranked_buckets(
    deals: list[ProductDeal],
    *,
    overrides: dict[str, str] | None = None,
) -> dict[str, list[RankedDeal]]:
    """Classify deals (rules + optional AI overrides) and rank each category on its own."""
    grouped = group_by_category(deals, overrides=overrides)
    return {category: rank_deals(bucket) for category, bucket in grouped.items() if bucket}


def select_category_winners(
    deals: list[ProductDeal],
    *,
    exclude_ids: set[str] | None = None,
    top_n: int = DEFAULT_TOP_PER_CATEGORY,
    categories: list[str] | None = None,
    buckets: dict[str, list[RankedDeal]] | None = None,
) -> dict[str, list[RankedDeal]]:
    """
    Pick up to top_n deals per category, using only that category's own products.

    Sparse categories post fewer deals and empty ones are skipped, so a phone can
    never be used to pad Home & Kitchen.
    """
    exclude_ids = set(exclude_ids or set())
    categories = categories or list(CATEGORY_ORDER)
    if buckets is None:
        if not deals:
            return {}
        buckets = build_ranked_buckets(deals)

    winners: dict[str, list[RankedDeal]] = {}
    used: set[str] = set()
    for category in categories:
        candidates = [
            item for item in buckets.get(category) or [] if item.deal.product_id not in used
        ]
        picks = pick_top_n(candidates, n=top_n, exclude_ids=exclude_ids)
        if not picks:
            logger.info("Skipping category %s: no matching deals", category)
            continue
        if len(picks) < top_n:
            logger.info("Category %s has only %s/%s matching deals", category, len(picks), top_n)
        winners[category] = picks
        used.update(item.deal.product_id for item in picks)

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

    recent_ids = store.recent_ids()
    with build_client(timeout=settings.http_timeout) as client:
        prefs_state = collect_updates(
            client,
            bot_token=settings.telegram_bot_token,
            chat_id=settings.telegram_chat_id,
            state_path=settings.group_prefs_path,
        )
        plan = compute_category_plan(prefs_state, min_voters=settings.prefs_min_voters)
        ai_call = make_ai_call(
            client,
            api_key=settings.openrouter_api_key,
            model=settings.openrouter_model,
        )

        top_n = settings.top_per_category
        shortlist_size = max(top_n + 2, 8)
        buckets = build_ranked_buckets(filtered)
        if settings.ai_category_guard:
            overrides = guard_categories(
                buckets,
                ai_call=ai_call,
                cache_path=settings.category_cache_path,
                exclude_ids=recent_ids,
                shortlist_size=shortlist_size,
            )
            if overrides:
                buckets = build_ranked_buckets(filtered, overrides=overrides)

        wishes = resolve_wishes(
            prefs_state,
            ai_call=ai_call,
            enabled=settings.preference_ai_enabled,
        )
        if settings.preference_ai_enabled:
            save_state(settings.group_prefs_path, prefs_state)
        buckets = apply_wishes(buckets, wishes)

    top_n = settings.top_per_category
    winners = select_category_winners(
        filtered,
        exclude_ids=recent_ids,
        top_n=top_n,
        categories=plan.order,
        buckets=buckets,
    )
    total_posts = sum(len(items) for items in winners.values())

    with build_client(timeout=settings.http_timeout) as client:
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

        header = (
            f"Discount roundup: up to {top_n} deals "
            f"per category ({total_posts} products)"
        )
        if plan.summary_line():
            header += f"\n{plan.summary_line()}"

        posted_ids: list[str] = []
        try:
            send_text_message(
                client,
                bot_token=settings.telegram_bot_token,
                chat_id=settings.telegram_chat_id,
                text=header,
            )
            for category in plan.order:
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
                # Stay under Telegram group flood limits (~20 msg/min).
                time.sleep(1.8)
        except Exception:
            logger.exception("Failed while posting category deals to Telegram")
            if not posted_ids:
                return 2

        if not posted_ids:
            logger.error("No deals were posted successfully")
            return 2

        for product_id in posted_ids:
            store.remember(product_id)

        logger.info(
            "Posted %s products across %s categories",
            len(posted_ids),
            len(winners),
        )
        if collection.errors:
            logger.warning("Completed with partial collector failures: %s", collection.errors)

    return 0


def send_pref_poll(
    settings: Settings | None = None,
    *,
    if_due: bool = False,
    reset_votes: bool = False,
) -> int:
    settings = settings or get_settings()
    with build_client(timeout=settings.http_timeout) as client:
        # Record pending answers first so nothing is lost before the new polls.
        state = collect_updates(
            client,
            bot_token=settings.telegram_bot_token,
            chat_id=settings.telegram_chat_id,
            state_path=settings.group_prefs_path,
        )
        if if_due and not is_poll_due(state, interval_hours=settings.pref_poll_interval_hours):
            logger.info(
                "Preference poll not due yet (every %sh)", settings.pref_poll_interval_hours
            )
            return 0
        send_preference_polls(
            client,
            bot_token=settings.telegram_bot_token,
            chat_id=settings.telegram_chat_id,
            state_path=settings.group_prefs_path,
            reset_votes=reset_votes,
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    argv = argv if argv is not None else sys.argv[1:]
    if argv and argv[0] == "send-pref-poll":
        return send_pref_poll(if_due="--if-due" in argv, reset_votes="--reset" in argv)
    notify_on_empty = "--silent-empty" not in argv
    return run_once(notify_on_empty=notify_on_empty)
