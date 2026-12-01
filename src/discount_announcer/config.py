from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from discount_announcer.ai_client import DEFAULT_FREE_MODEL

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
POSTED_IDS_PATH = DATA_DIR / "posted_ids.json"
GROUP_PREFS_PATH = DATA_DIR / "group_prefs.json"
CATEGORY_CACHE_PATH = DATA_DIR / "category_cache.json"

load_dotenv(ROOT_DIR / ".env")


def require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"Missing required environment variable {name}. "
            f"Copy .env.example to .env and fill in your values."
        )
    return value


def _env(name: str, default: str) -> str:
    return (os.getenv(name) or "").strip() or default


def _flag(name: str, default: str) -> bool:
    return _env(name, default).lower() in {"1", "true", "yes", "on"}


class Settings:
    def __init__(self) -> None:
        self.telegram_bot_token = require_env("TELEGRAM_BOT_TOKEN")
        self.telegram_chat_id = require_env("TELEGRAM_CHAT_ID")
        self.posted_ids_path = Path(_env("POSTED_IDS_PATH", str(POSTED_IDS_PATH)))
        self.group_prefs_path = Path(_env("GROUP_PREFS_PATH", str(GROUP_PREFS_PATH)))
        self.category_cache_path = Path(_env("CATEGORY_CACHE_PATH", str(CATEGORY_CACHE_PATH)))
        self.http_timeout = float(_env("HTTP_TIMEOUT", "45"))
        self.max_candidates_per_site = int(_env("MAX_CANDIDATES_PER_SITE", "120"))
        self.dedupe_history_size = int(_env("DEDUPE_HISTORY_SIZE", "120"))
        self.prefs_min_voters = int(_env("PREFS_MIN_VOTERS", "3"))
        self.pref_poll_interval_hours = float(_env("PREF_POLL_INTERVAL_HOURS", "48"))
        # Deals posted per category (thin categories may still post fewer).
        self.top_per_category = max(1, min(12, int(_env("TOP_PER_CATEGORY", "6"))))

        # Free AI only (OpenRouter ":free" models). Without a key everything stays rule-based.
        self.openrouter_api_key = (os.getenv("OPENROUTER_API_KEY") or "").strip() or None
        self.openrouter_model = _env("OPENROUTER_MODEL", DEFAULT_FREE_MODEL)
        self.ai_category_guard = _flag("AI_CATEGORY_GUARD", "1")
        self.preference_ai_enabled = _flag("PREFERENCE_AI_ENABLED", "0")


def get_settings() -> Settings:
    return Settings()
