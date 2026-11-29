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
from discount_announcer.models import ProductDeal, RankedDeal, SourceSite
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


def _fill_to_exact(
    picks: list[RankedDeal],
    pool: list[RankedDeal],
    *,
    top_n: int,
    used_ids: set[str],
) -> list[RankedDeal]:
    """
    Ensure exactly top_n picks when the pool allows.

    Prefers category matches already in `picks`, then fills from the global
    Amazon/Noon pool (best remaining scores). Tries to keep both sources
    represented when leftovers exist.
    """
    # Drop anything already claimed by an earlier category.
    selected = [
        item for item in picks if item.deal.product_id not in used_ids
    ][:top_n]
    selected_ids = {item.deal.product_id for item in selected} | set(used_ids)

    leftovers = [
        item
        for item in pool
        if item.deal.product_id not in selected_ids
    ]

    def take_from(source: SourceSite | None = None) -> RankedDeal | None:
        for index, item in enumerate(leftovers):
            if source is not None and item.deal.source != source:
                continue
            leftovers.pop(index)
            return item
        return None

    while len(selected) < top_n and leftovers:
        sources_present = {item.deal.source for item in selected}
        preferred: SourceSite | None = None
        if SourceSite.AMAZON_EG not in sources_present:
            preferred = SourceSite.AMAZON_EG
        elif SourceSite.NOON_EG not in sources_present:
            preferred = SourceSite.NOON_EG

        nxt = take_from(preferred) if preferred else None
        if nxt is None:
            nxt = leftovers.pop(0)
        selected.append(nxt)
        selected_ids.add(nxt.deal.product_id)

    return selected[:top_n]


def select_category_winners(
    deals: list[ProductDeal],
    *,
    exclude_ids: set[str] | None = None,
    top_n: int = TOP_PER_CATEGORY,
) -> dict[str, list[RankedDeal]]:
    """
    Build exactly top_n deals for every category when enough candidates exist.

    Uses category matches first, then fills from the best remaining Amazon EG /
    Noon EG deals so sparse categories still get 4 posts.
    """
    exclude_ids = set(exclude_ids or set())
    if not deals:
        return {}

    grouped = group_by_category(deals)
    global_ranked = rank_deals(deals)
    winners: dict[str, list[RankedDeal]] = {}

    # Pass 1: natural category matches.
    # exclude_ids are a soft preference (avoid reposts when possible).
    # reserved only prevents the same product appearing in two categories.
    tentative: dict[str, list[RankedDeal]] = {}
    reserved: set[str] = set()
    for category in CATEGORY_ORDER:
        bucket = grouped.get(category) or []
        ranked = rank_deals(bucket) if bucket else []
        # Prefer not-recent deals, but still avoid IDs already reserved this run.
        picks = pick_top_n(
            ranked,
            n=top_n,
            exclude_ids=exclude_ids | reserved,
        )
        # If soft exclude removed too much, pick_top_n already backfills.
        # Still ensure we don't reuse IDs reserved earlier in this run.
        deduped = [p for p in picks if p.deal.product_id not in reserved]
        if len(deduped) < len(picks):
            deduped = _fill_to_exact(
                deduped,
                ranked,
                top_n=top_n,
                used_ids=reserved,
            )
        tentative[category] = deduped
        reserved.update(item.deal.product_id for item in deduped)

    # Pass 2: fill every category to exactly top_n from unused global deals.
    # Do NOT carry exclude_ids here — reposts are allowed if needed for a full slate.
    used: set[str] = set()
    for category in CATEGORY_ORDER:
        natural = tentative.get(category) or []
        filled = _fill_to_exact(
            natural,
            global_ranked,
            top_n=top_n,
            used_ids=used,
        )
        if not filled:
            logger.warning("No deals available to fill category %s", category)
            continue
        if len(filled) < top_n:
            logger.warning(
                "Category %s only reached %s/%s deals",
                category,
                len(filled),
                top_n,
            )
        winners[category] = filled
        used.update(item.deal.product_id for item in filled)
        logger.info(
            "Category %s ready with %s deals (%s natural, %s filled)",
            category,
            len(filled),
            len(natural),
            max(0, len(filled) - len(natural)),
        )

    return winners


def _enforce_exact_counts(
    curated: dict[str, list[RankedDeal]],
    shortlists: dict[str, list[RankedDeal]],
    *,
    top_n: int,
) -> dict[str, list[RankedDeal]]:
    """After AI curation, guarantee top_n items per category when possible."""
    enforced: dict[str, list[RankedDeal]] = {}
    used: set[str] = set()
    global_pool = [
        item
        for category in CATEGORY_ORDER
        for item in (shortlists.get(category) or [])
    ]
    # Prefer higher rule scores when filling after AI.
    global_pool.sort(key=lambda item: item.score, reverse=True)

    for category in CATEGORY_ORDER:
        picks = list(curated.get(category) or shortlists.get(category) or [])
        # Drop duplicates already used by earlier categories.
        unique: list[RankedDeal] = []
        for item in picks:
            if item.deal.product_id in used:
                continue
            unique.append(item)
        filled = _fill_to_exact(unique, global_pool, top_n=top_n, used_ids=used)
        if filled:
            enforced[category] = filled
            used.update(item.deal.product_id for item in filled)
    return enforced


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
        curated = curate_all_categories(
            client,
            shortlists,
            top_n=TOP_PER_CATEGORY,
            api_key=settings.openrouter_api_key,
            model=settings.openrouter_model,
            enabled=settings.ai_curator_enabled,
        )
        winners = _enforce_exact_counts(
            curated,
            shortlists,
            top_n=TOP_PER_CATEGORY,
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
            f"Discount roundup: exactly {TOP_PER_CATEGORY} deals "
            f"per category ({total_posts} products"
            + (", AI-curated)" if ai_on else ")")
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
