from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass, field

from discount_announcer.models import ProductDeal, RankedDeal

logger = logging.getLogger(__name__)

# Start personalizing only after enough group signal exists.
MIN_VOTES_FOR_PREFERENCES = 25

_TOKEN_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+]{2,}")
_STOP = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "this",
    "that",
    "size",
    "pack",
    "model",
    "official",
    "warranty",
    "tax",
    "paid",
    "year",
    "years",
    "dual",
    "sim",
    "inch",
    "gb",
    "ram",
    "rom",
    "only",
    "free",
    "new",
}


@dataclass
class GroupPreferences:
    enabled: bool
    total_votes: int
    min_votes: int = MIN_VOTES_FOR_PREFERENCES
    category_scores: dict[str, float] = field(default_factory=dict)
    category_votes: dict[str, int] = field(default_factory=dict)
    muted_categories: set[str] = field(default_factory=set)
    boosted_categories: set[str] = field(default_factory=set)
    liked_tokens: Counter[str] = field(default_factory=Counter)
    disliked_tokens: Counter[str] = field(default_factory=Counter)
    source_scores: dict[str, float] = field(default_factory=dict)
    preferred_price_min: float | None = None
    preferred_price_max: float | None = None

    def summary_line(self) -> str:
        if not self.enabled:
            return f"Preferences learning ({self.total_votes}/{self.min_votes} votes)"
        boosted = ", ".join(sorted(self.boosted_categories)) or "none"
        muted = ", ".join(sorted(self.muted_categories)) or "none"
        price = ""
        if self.preferred_price_min is not None and self.preferred_price_max is not None:
            price = (
                f" · ~{int(self.preferred_price_min):,}–"
                f"{int(self.preferred_price_max):,} EGP"
            )
        return (
            f"Group preferences active ({self.total_votes} votes) · "
            f"boost: {boosted} · mute: {muted}{price}"
        )


def _tokens(text: str) -> list[str]:
    words = [w.lower() for w in _TOKEN_RE.findall(text or "")]
    return [w for w in words if w not in _STOP and not w.isdigit()]


def build_group_preferences(
    ratings_payload: dict,
    *,
    min_votes: int = MIN_VOTES_FOR_PREFERENCES,
) -> GroupPreferences:
    """
    Rule-based group taste model.

    No AI / no tokens. Activates only after `min_votes` thumbs exist.
    """
    ratings = list((ratings_payload or {}).get("ratings") or [])
    total = len(ratings)
    prefs = GroupPreferences(enabled=False, total_votes=total, min_votes=min_votes)
    if total == 0:
        return prefs

    cat_up: Counter[str] = Counter()
    cat_down: Counter[str] = Counter()
    src_up: Counter[str] = Counter()
    src_down: Counter[str] = Counter()
    liked_prices: list[float] = []
    products = (ratings_payload or {}).get("products") or {}

    for row in ratings:
        rating = row.get("rating")
        category = str(row.get("category") or "Other")
        source = str(row.get("source") or "")
        title = str(row.get("title") or "")
        product_id = str(row.get("product_id") or "")
        meta = products.get(product_id) or {}
        if rating == "up":
            cat_up[category] += 1
            if source:
                src_up[source] += 1
            prefs.liked_tokens.update(_tokens(title))
            price = row.get("current_price", meta.get("current_price"))
            if isinstance(price, (int, float)) and price > 0:
                liked_prices.append(float(price))
        elif rating == "down":
            cat_down[category] += 1
            if source:
                src_down[source] += 1
            prefs.disliked_tokens.update(_tokens(title))

    categories = set(cat_up) | set(cat_down)
    for category in categories:
        up = cat_up[category]
        down = cat_down[category]
        votes = up + down
        prefs.category_votes[category] = votes
        if votes == 0:
            prefs.category_scores[category] = 0.0
        else:
            # Wilson-ish simple score in [-1, 1]
            prefs.category_scores[category] = (up - down) / votes

    sources = set(src_up) | set(src_down)
    for source in sources:
        up = src_up[source]
        down = src_down[source]
        votes = up + down
        prefs.source_scores[source] = ((up - down) / votes) if votes else 0.0

    if liked_prices:
        liked_prices.sort()
        prefs.preferred_price_min = liked_prices[0] * 0.6
        prefs.preferred_price_max = liked_prices[-1] * 1.4

    if total < min_votes:
        logger.info(
            "Preferences not active yet (%s/%s votes)",
            total,
            min_votes,
        )
        return prefs

    prefs.enabled = True
    for category, score in prefs.category_scores.items():
        votes = prefs.category_votes.get(category, 0)
        if votes >= 3 and score <= -0.35:
            prefs.muted_categories.add(category)
        if votes >= 3 and score >= 0.35:
            prefs.boosted_categories.add(category)

    logger.info(
        "Preferences active: muted=%s boosted=%s",
        sorted(prefs.muted_categories),
        sorted(prefs.boosted_categories),
    )
    return prefs


def preference_multiplier(deal: ProductDeal, category: str, prefs: GroupPreferences) -> float:
    """Return a multiplier around 1.0 based on learned group taste."""
    if not prefs.enabled:
        return 1.0

    score = 1.0
    cat_score = prefs.category_scores.get(category, 0.0)
    score += 0.35 * cat_score

    src_score = prefs.source_scores.get(deal.source.value, 0.0)
    score += 0.15 * src_score

    title_tokens = set(_tokens(deal.title))
    if title_tokens:
        like_hits = sum(prefs.liked_tokens[t] for t in title_tokens)
        dislike_hits = sum(prefs.disliked_tokens[t] for t in title_tokens)
        score += min(0.25, 0.04 * like_hits)
        score -= min(0.35, 0.05 * dislike_hits)

    if (
        prefs.preferred_price_min is not None
        and prefs.preferred_price_max is not None
        and prefs.preferred_price_min <= deal.current_price <= prefs.preferred_price_max
    ):
        score += 0.08

    return max(0.35, min(1.8, score))


def apply_preferences(
    ranked: list[RankedDeal],
    *,
    category: str,
    prefs: GroupPreferences,
) -> list[RankedDeal]:
    """Re-score/reorder a ranked list using group preferences."""
    if not prefs.enabled or not ranked:
        return ranked

    rescored: list[RankedDeal] = []
    for item in ranked:
        mult = preference_multiplier(item.deal, category, prefs)
        rescored.append(item.model_copy(update={"score": item.score * mult}))
    rescored.sort(key=lambda item: item.score, reverse=True)
    return rescored


def filter_categories_for_posting(
    category_order: list[str],
    prefs: GroupPreferences,
) -> list[str]:
    """Drop strongly disliked categories once preferences are active."""
    if not prefs.enabled:
        return list(category_order)
    kept = [c for c in category_order if c not in prefs.muted_categories]
    # Never mute everything — fall back to original order.
    return kept or list(category_order)
