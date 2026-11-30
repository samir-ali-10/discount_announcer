from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any

from discount_announcer.ai_client import AiCall
from discount_announcer.categories import CATEGORY_ORDER
from discount_announcer.models import RankedDeal

logger = logging.getLogger(__name__)

WISH_BOOST = 1.25
MAX_NEW_WISHES_PER_RUN = 10
MAX_OUTPUT_TOKENS = 80

SYSTEM_PROMPT = (
    "Convert a shopping wish into JSON only: "
    '{"category":one of ['
    + ", ".join(f'"{c}"' for c in CATEGORY_ORDER)
    + '] or null,"min_price":number or null,"max_price":number or null,'
    '"keywords":[up to 3 lowercase brand/product words]}. Prices are EGP; "15k" means 15000.'
)


@dataclass
class Wish:
    category: str | None = None
    min_price: float | None = None
    max_price: float | None = None
    keywords: list[str] = field(default_factory=list)

    def matches(self, item: RankedDeal, category: str) -> bool:
        if self.category and self.category != category:
            return False
        price = item.deal.current_price
        if self.min_price is not None and price < self.min_price:
            return False
        if self.max_price is not None and price > self.max_price:
            return False
        if self.keywords:
            title = item.deal.title.lower()
            if not any(k in title for k in self.keywords):
                return False
        return bool(self.category or self.min_price or self.max_price or self.keywords)


def _text_key(text: str) -> str:
    return hashlib.sha1(text.strip().lower().encode("utf-8")).hexdigest()[:16]


def _num(value: Any) -> float | None:
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    return None


def _parse_wish(data: dict[str, Any]) -> dict[str, Any]:
    category = data.get("category")
    keywords = [
        str(k).strip().lower()
        for k in (data.get("keywords") or [])
        if isinstance(k, str) and k.strip()
    ][:3]
    return {
        "category": category if category in CATEGORY_ORDER else None,
        "min_price": _num(data.get("min_price")),
        "max_price": _num(data.get("max_price")),
        "keywords": keywords,
    }


def resolve_wishes(
    state: dict[str, Any],
    *,
    ai_call: AiCall | None,
    enabled: bool,
) -> list[Wish]:
    """
    Turn friends' /pref texts into structured wishes.

    Off by default. One small AI call per new/changed text; results are cached in
    state["wish_cache"] so repeated runs cost nothing.
    """
    if not enabled:
        return []
    cache: dict[str, Any] = state.setdefault("wish_cache", {})
    texts = [str(w.get("text") or "") for w in (state.get("wishes") or {}).values()]
    wishes: list[Wish] = []
    new_calls = 0
    for text in texts:
        if not text:
            continue
        key = _text_key(text)
        parsed = cache.get(key)
        if parsed is None:
            if ai_call is None or new_calls >= MAX_NEW_WISHES_PER_RUN:
                continue
            new_calls += 1
            result = ai_call(SYSTEM_PROMPT, text, MAX_OUTPUT_TOKENS)
            if result is None:
                continue
            parsed = _parse_wish(result)
            cache[key] = parsed
        wishes.append(Wish(**parsed))

    active_keys = {_text_key(t) for t in texts if t}
    for key in list(cache):
        if key not in active_keys:
            cache.pop(key)
    logger.info("Active friend wishes: %s (new AI calls: %s)", len(wishes), new_calls)
    return wishes


def apply_wishes(
    buckets: dict[str, list[RankedDeal]],
    wishes: list[Wish],
) -> dict[str, list[RankedDeal]]:
    """Mildly boost deals matching any friend wish, keeping each category's own pool."""
    if not wishes:
        return buckets
    boosted: dict[str, list[RankedDeal]] = {}
    for category, items in buckets.items():
        rescored = [
            item.model_copy(update={"score": item.score * WISH_BOOST})
            if any(w.matches(item, category) for w in wishes)
            else item
            for item in items
        ]
        rescored.sort(key=lambda item: item.score, reverse=True)
        boosted[category] = rescored
    return boosted
