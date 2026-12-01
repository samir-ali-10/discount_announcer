from __future__ import annotations

import json
import logging
from pathlib import Path

from discount_announcer.ai_client import AiCall
from discount_announcer.categories import CATEGORY_ORDER, DROP
from discount_announcer.models import RankedDeal
from discount_announcer.ranker import pick_top_n

logger = logging.getLogger(__name__)

# Default shortlist when callers do not pass top_n+2 (job passes max(top_n+2, 8)).
SHORTLIST_PER_CATEGORY = 8
TITLE_CHARS = 70
MAX_OUTPUT_TOKENS = 300
MAX_CACHE_ENTRIES = 3000

SYSTEM_PROMPT = (
    "You fix category labels for an Egypt deals bot. Categories: "
    + ", ".join(CATEGORY_ORDER)
    + '. Each line is "id|label|title". Reply ONLY a JSON object for WRONG lines: '
    '{"id":"Correct Category"} or {"id":"drop"} for women\'s products. '
    "Reply {} if all are right."
)


def load_cache(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_cache(path: Path, cache: dict[str, str]) -> None:
    # Insertion order = age; keep only the newest verdicts.
    trimmed = dict(list(cache.items())[-MAX_CACHE_ENTRIES:])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(trimmed, indent=1, ensure_ascii=False), encoding="utf-8")


def guard_categories(
    buckets: dict[str, list[RankedDeal]],
    *,
    ai_call: AiCall | None,
    cache_path: Path,
    exclude_ids: set[str] | None = None,
    shortlist_size: int = SHORTLIST_PER_CATEGORY,
) -> dict[str, str]:
    """
    Check only the likely-to-be-posted products and return overrides.

    Returns product_id -> correct category or "drop". Cached verdicts are reused
    so each product is asked about at most once; AI failures change nothing.
    """
    cache = load_cache(cache_path)
    overrides: dict[str, str] = {}
    pending: list[tuple[str, str, str]] = []  # (product_id, label, title)

    for category in CATEGORY_ORDER:
        shortlist = pick_top_n(
            buckets.get(category) or [],
            n=shortlist_size,
            exclude_ids=exclude_ids,
        )
        for item in shortlist:
            product_id = item.deal.product_id
            verdict = cache.get(product_id)
            if verdict is not None:
                if verdict != category:
                    overrides[product_id] = verdict
                continue
            pending.append((product_id, category, item.deal.title[:TITLE_CHARS]))

    if not pending or ai_call is None:
        if pending:
            logger.info("Category guard: %s unchecked items (AI disabled)", len(pending))
        return overrides

    lines = "\n".join(
        f"{i}|{label}|{title.replace('|', '/')}" for i, (_, label, title) in enumerate(pending)
    )
    result = ai_call(SYSTEM_PROMPT, lines, MAX_OUTPUT_TOKENS)
    if result is None:
        logger.info("Category guard: AI unavailable, keeping rule-based categories")
        return overrides

    valid = set(CATEGORY_ORDER) | {DROP}
    fixes = 0
    for index, (product_id, label, _) in enumerate(pending):
        verdict = result.get(str(index))
        if isinstance(verdict, str):
            verdict = verdict.strip()
            if verdict.lower() == DROP:
                verdict = DROP
        if not isinstance(verdict, str) or verdict not in valid:
            verdict = label
        cache[product_id] = verdict
        if verdict != label:
            overrides[product_id] = verdict
            fixes += 1

    save_cache(cache_path, cache)
    logger.info("Category guard checked %s items, fixed %s", len(pending), fixes)
    return overrides
