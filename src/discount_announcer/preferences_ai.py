from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from discount_announcer.preferences import GroupPreferences

logger = logging.getLogger(__name__)

# Tiny free-model call. Off by default. Uses ~small prompt, asks for compact JSON only.
DEFAULT_FREE_MODEL = "google/gemma-4-31b-it:free"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


def maybe_refine_preferences_with_ai(
    prefs: GroupPreferences,
    *,
    api_key: str | None,
    enabled: bool,
    model: str = DEFAULT_FREE_MODEL,
    client: httpx.Client | None = None,
) -> GroupPreferences:
    """
    Optional low-token AI refinement.

    Only runs when:
    - explicitly enabled
    - API key present
    - preferences already active (enough votes)

    If anything fails, returns the original rule-based preferences unchanged.
    """
    if not enabled or not api_key or not prefs.enabled:
        return prefs
    if not model.endswith(":free") and model != "openrouter/free":
        logger.warning("Refusing non-free preference model: %s", model)
        return prefs

    owns_client = client is None
    client = client or httpx.Client(timeout=40.0)
    try:
        payload = {
            "votes": prefs.total_votes,
            "category_scores": prefs.category_scores,
            "liked_tokens": [t for t, _ in prefs.liked_tokens.most_common(12)],
            "disliked_tokens": [t for t, _ in prefs.disliked_tokens.most_common(12)],
        }
        body = {
            "model": model,
            "temperature": 0,
            "max_tokens": 180,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Return ONLY JSON like "
                        '{"boost":["Mobiles"],"mute":["Grocery & Baby"],'
                        '"note":"short"}. '
                        "Use only provided categories. Be conservative."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(payload, ensure_ascii=False),
                },
            ],
        }
        response = client.post(
            OPENROUTER_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://github.com/samir-ali-10/discount_announcer",
                "X-Title": "Discount Announcer Preferences",
            },
            json=body,
        )
        response.raise_for_status()
        content = (
            (((response.json().get("choices") or [{}])[0].get("message") or {}).get("content"))
            or ""
        )
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        data = _extract_json(str(content))
        boost = {str(x) for x in (data.get("boost") or []) if isinstance(x, str)}
        mute = {str(x) for x in (data.get("mute") or []) if isinstance(x, str)}
        known = set(prefs.category_scores) | prefs.boosted_categories | prefs.muted_categories
        prefs.boosted_categories |= {c for c in boost if c in known}
        prefs.muted_categories |= {c for c in mute if c in known}
        # Avoid contradictions.
        prefs.boosted_categories -= prefs.muted_categories
        logger.info(
            "AI preference refine note=%s boost=%s mute=%s",
            data.get("note"),
            sorted(prefs.boosted_categories),
            sorted(prefs.muted_categories),
        )
        return prefs
    except Exception as exc:  # noqa: BLE001
        logger.warning("AI preference refine skipped: %s", exc)
        return prefs
    finally:
        if owns_client:
            client.close()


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
        return {}
    try:
        data = json.loads(match.group(0))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}
