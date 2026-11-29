from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from discount_announcer.models import RankedDeal

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

# Free OpenRouter chat model: strong instruction following for curation + blurbs.
# Override with OPENROUTER_MODEL if needed. Fallback chain keeps the job free.
DEFAULT_FREE_MODELS = [
    "google/gemma-4-31b-it:free",
    "nvidia/nemotron-3.5-lightning:free",
    "openrouter/free",
]

SYSTEM_PROMPT = """You are a deal curator for an Egypt shopping Telegram group.
You receive candidate discounts already scored by percentage-off and EGP savings.
Pick the best deals for real shoppers.

Rules:
- Prefer genuine value: strong discount + useful product.
- Downrank accessories, consumables filler, near-duplicates, and suspicious fake "was" prices.
- Prefer well-known useful items in the given category.
- Keep near-duplicate models out of the final list (same product family/size).
- Return ONLY valid JSON with this shape:
{"picks":[{"product_id":"...","blurb":"one short sentence why this deal is good"}]}
- Return at most the requested number of picks, in best-first order.
- Blurbs must be English, max 18 words, no hashtags, no emojis.
- Only use product_id values from the provided candidates.
"""


def _candidate_payload(ranked: RankedDeal) -> dict[str, Any]:
    deal = ranked.deal
    return {
        "product_id": deal.product_id,
        "title": deal.title[:140],
        "source": deal.source.value,
        "current_price_egp": round(deal.current_price, 2),
        "original_price_egp": round(deal.original_price, 2),
        "discount_pct": round(ranked.discount_pct * 100, 1),
        "savings_egp": round(ranked.savings_egp, 1),
        "rule_score": round(ranked.score, 3),
    }


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("No JSON object found in model response")
    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("Model JSON was not an object")
    return data


def _apply_curation(
    shortlist: list[RankedDeal],
    picks_raw: list[dict[str, Any]],
    *,
    top_n: int,
) -> list[RankedDeal]:
    by_id = {item.deal.product_id: item for item in shortlist}
    curated: list[RankedDeal] = []
    seen: set[str] = set()

    for row in picks_raw:
        if not isinstance(row, dict):
            continue
        product_id = str(row.get("product_id") or "").strip()
        if not product_id or product_id in seen or product_id not in by_id:
            continue
        blurb = str(row.get("blurb") or "").strip() or None
        if blurb and len(blurb) > 160:
            blurb = blurb[:157].rstrip() + "..."
        base = by_id[product_id]
        curated.append(base.model_copy(update={"blurb": blurb}))
        seen.add(product_id)
        if len(curated) >= top_n:
            break

    if len(curated) >= top_n:
        return curated[:top_n]

    # Fill remaining slots from rule-based shortlist if model under-selected.
    for item in shortlist:
        if item.deal.product_id in seen:
            continue
        curated.append(item)
        seen.add(item.deal.product_id)
        if len(curated) >= top_n:
            break
    return curated[:top_n]


def _chat_curate(
    client: httpx.Client,
    *,
    api_key: str,
    model: str,
    category: str,
    shortlist: list[RankedDeal],
    top_n: int,
) -> list[RankedDeal]:
    user_payload = {
        "category": category,
        "select_count": top_n,
        "candidates": [_candidate_payload(item) for item in shortlist],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/samir-ali-10/discount_announcer",
        "X-Title": "Discount Announcer Curator",
    }
    body = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "Curate these Egypt marketplace deals.\n"
                    + json.dumps(user_payload, ensure_ascii=False)
                ),
            },
        ],
    }
    logger.info(
        "AI curator request category=%s model=%s candidates=%s",
        category,
        model,
        len(shortlist),
    )
    response = client.post(OPENROUTER_URL, headers=headers, json=body, timeout=60.0)
    response.raise_for_status()
    payload = response.json()
    content = (
        (((payload.get("choices") or [{}])[0].get("message") or {}).get("content"))
        or ""
    )
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part)
            for part in content
        )
    data = _extract_json(str(content))
    picks_raw = data.get("picks")
    if not isinstance(picks_raw, list):
        raise ValueError("Model JSON missing picks list")
    return _apply_curation(shortlist, picks_raw, top_n=top_n)


def curate_category_deals(
    client: httpx.Client,
    *,
    category: str,
    shortlist: list[RankedDeal],
    top_n: int = 4,
    api_key: str | None = None,
    model: str | None = None,
    enabled: bool = True,
) -> list[RankedDeal]:
    """
    AI re-rank + blurb generation for one category.

    Falls back to the rule-based shortlist (trimmed to top_n) if AI is disabled
    or unavailable, so posting never depends on the model being up.
    """
    if not shortlist:
        return []
    fallback = shortlist[:top_n]
    if not enabled or not api_key:
        return fallback

    models = [model] if model else list(DEFAULT_FREE_MODELS)
    # Keep only free OpenRouter IDs as a safety rail for this project.
    models = [m for m in models if m.endswith(":free") or m == "openrouter/free"]
    if not models:
        models = list(DEFAULT_FREE_MODELS)

    last_error: Exception | None = None
    for candidate_model in models:
        try:
            curated = _chat_curate(
                client,
                api_key=api_key,
                model=candidate_model,
                category=category,
                shortlist=shortlist,
                top_n=top_n,
            )
            if curated:
                logger.info(
                    "AI curator selected %s/%s for %s via %s",
                    len(curated),
                    top_n,
                    category,
                    candidate_model,
                )
                return curated
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            logger.warning(
                "AI curator failed for %s with %s: %s",
                category,
                candidate_model,
                exc,
            )

    if last_error:
        logger.warning(
            "AI curator falling back to rule ranking for %s (%s)",
            category,
            last_error,
        )
    return fallback


def curate_all_categories(
    client: httpx.Client,
    winners: dict[str, list[RankedDeal]],
    *,
    top_n: int = 4,
    api_key: str | None = None,
    model: str | None = None,
    enabled: bool = True,
) -> dict[str, list[RankedDeal]]:
    curated: dict[str, list[RankedDeal]] = {}
    for category, shortlist in winners.items():
        curated[category] = curate_category_deals(
            client,
            category=category,
            shortlist=shortlist,
            top_n=top_n,
            api_key=api_key,
            model=model,
            enabled=enabled,
        )
    return curated
