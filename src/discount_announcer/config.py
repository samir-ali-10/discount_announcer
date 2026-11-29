from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
POSTED_IDS_PATH = DATA_DIR / "posted_ids.json"

load_dotenv(ROOT_DIR / ".env")


def require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"Missing required environment variable {name}. "
            f"Copy .env.example to .env and fill in your values."
        )
    return value


class Settings:
    def __init__(self) -> None:
        self.telegram_bot_token = require_env("TELEGRAM_BOT_TOKEN")
        self.telegram_chat_id = require_env("TELEGRAM_CHAT_ID")
        self.posted_ids_path = Path(
            os.getenv("POSTED_IDS_PATH", str(POSTED_IDS_PATH))
        )
        self.http_timeout = float(os.getenv("HTTP_TIMEOUT", "45"))
        self.max_candidates_per_site = int(os.getenv("MAX_CANDIDATES_PER_SITE", "120"))
        self.dedupe_history_size = int(os.getenv("DEDUPE_HISTORY_SIZE", "120"))

        # Free OpenRouter curator (optional). If missing, rule-based ranking is used.
        self.openrouter_api_key = os.getenv("OPENROUTER_API_KEY", "").strip() or None
        self.openrouter_model = (
            os.getenv("OPENROUTER_MODEL", "google/gemma-4-31b-it:free").strip()
            or "google/gemma-4-31b-it:free"
        )
        ai_flag = os.getenv("AI_CURATOR_ENABLED", "1").strip().lower()
        self.ai_curator_enabled = ai_flag not in {"0", "false", "no", "off"}
        self.ai_shortlist_size = int(os.getenv("AI_SHORTLIST_SIZE", "8"))


def get_settings() -> Settings:
    return Settings()
