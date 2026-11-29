from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
POSTED_IDS_PATH = DATA_DIR / "posted_ids.json"
RATINGS_PATH = DATA_DIR / "ratings.json"
TELEGRAM_OFFSET_PATH = DATA_DIR / "telegram_offset.json"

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
        self.ratings_path = Path(os.getenv("RATINGS_PATH", str(RATINGS_PATH)))
        self.telegram_offset_path = Path(
            os.getenv("TELEGRAM_OFFSET_PATH", str(TELEGRAM_OFFSET_PATH))
        )
        self.http_timeout = float(os.getenv("HTTP_TIMEOUT", "45"))
        self.max_candidates_per_site = int(os.getenv("MAX_CANDIDATES_PER_SITE", "120"))
        self.dedupe_history_size = int(os.getenv("DEDUPE_HISTORY_SIZE", "120"))


def get_settings() -> Settings:
    return Settings()
