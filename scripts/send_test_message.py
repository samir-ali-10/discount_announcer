"""Send a sample deal photo with rating buttons."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from discount_announcer.config import get_settings
from discount_announcer.http_client import build_client
from discount_announcer.models import ProductDeal, RankedDeal, SourceSite
from discount_announcer.rating_store import RatingStore
from discount_announcer.telegram_publisher import publish_category_picks, send_text_message


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    sample = RankedDeal(
        deal=ProductDeal(
            product_id="test:sample",
            title="Sample Discount Announcer Product",
            image_url="https://m.media-amazon.com/images/I/81ZyktLDlLL._AC_UL320_.jpg",
            product_url="https://www.amazon.eg/",
            current_price=1000,
            original_price=2000,
            source=SourceSite.AMAZON_EG,
            category_signals=["electronics"],
        ),
        score=1.0,
        discount_pct=0.5,
        savings_egp=1000,
    )

    store = RatingStore(settings.ratings_path)
    with build_client() as client:
        send_text_message(
            client,
            bot_token=settings.telegram_bot_token,
            chat_id=settings.telegram_chat_id,
            text="Discount Announcer connected. Sample deal with 👍 / 👎 buttons:",
        )
        publish_category_picks(
            client,
            bot_token=settings.telegram_bot_token,
            chat_id=settings.telegram_chat_id,
            category="Electronics",
            picks=[sample],
            rating_store=store,
        )
    print("Test message sent successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
