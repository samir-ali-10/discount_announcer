from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Callable

import httpx

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_FREE_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
FALLBACK_FREE_MODELS = [
    "google/gemma-4-31b-it:free",
    "nvidia/nemotron-3.5-lightning:free",
]
RETRYABLE_STATUS = {429, 502, 503}
RETRY_WAIT_SECONDS = 8.0

# (system_prompt, user_prompt, max_tokens) -> parsed JSON object or None
AiCall = Callable[[str, str, int], "dict[str, Any] | None"]


def is_free_model(model: str) -> bool:
    return model.endswith(":free") or model == "openrouter/free"


def extract_json(text: str) -> dict[str, Any] | None:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def make_ai_call(
    client: httpx.Client,
    *,
    api_key: str | None,
    model: str = DEFAULT_FREE_MODEL,
) -> AiCall | None:
    """Build a JSON-only chat function bound to a free OpenRouter model, or None if unusable."""
    if not api_key:
        return None
    if not is_free_model(model):
        logger.warning("Refusing non-free AI model %s (zero-spend policy)", model)
        return None

    # Free models share upstream rate limits: walk a chain of strong free models,
    # then retry the primary once after a short wait.
    chain = [model] + [m for m in FALLBACK_FREE_MODELS if m != model]
    attempts = [(m, 0.0) for m in chain] + [(model, RETRY_WAIT_SECONDS)]

    def try_model(model_name: str, system: str, user: str, max_tokens: int) -> dict[str, Any] | None:
        response = client.post(
            OPENROUTER_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "X-Title": "Discount Announcer",
            },
            json={
                "model": model_name,
                "temperature": 0,
                "max_tokens": max_tokens,
                # Hidden "thinking" burns the token budget and can leave the answer empty.
                "reasoning": {"enabled": False},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout=45.0,
        )
        if response.status_code in RETRYABLE_STATUS:
            logger.info("AI %s returned %s, trying next", model_name, response.status_code)
            return None
        response.raise_for_status()
        body = response.json()
        content = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part) for part in content
            )
        usage = body.get("usage") or {}
        parsed = extract_json(str(content))
        logger.info(
            "AI %s %s (prompt_tokens=%s, completion_tokens=%s)",
            model_name,
            "ok" if parsed is not None else "returned no JSON",
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
        )
        return parsed

    def call(system: str, user: str, max_tokens: int) -> dict[str, Any] | None:
        for model_name, wait in attempts:
            if wait:
                time.sleep(wait)
            try:
                parsed = try_model(model_name, system, user, max_tokens)
            except Exception as exc:  # noqa: BLE001
                logger.warning("AI %s failed: %s", model_name, exc)
                continue
            if parsed is not None:
                return parsed
        logger.warning("AI unavailable: all free models failed")
        return None

    return call
