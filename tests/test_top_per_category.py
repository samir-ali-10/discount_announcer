from discount_announcer.config import Settings
from discount_announcer.job import DEFAULT_TOP_PER_CATEGORY, select_category_winners
from discount_announcer.models import ProductDeal, SourceSite


def _deal(product_id: str, title: str) -> ProductDeal:
    return ProductDeal(
        product_id=product_id,
        title=title,
        image_url="https://example.com/a.jpg",
        product_url="https://www.amazon.eg/dp/X",
        current_price=100,
        original_price=200,
        source=SourceSite.AMAZON_EG,
    )


def test_default_top_per_category_is_six(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-1001")
    monkeypatch.delenv("TOP_PER_CATEGORY", raising=False)
    settings = Settings()
    assert settings.top_per_category == DEFAULT_TOP_PER_CATEGORY == 6


def test_top_per_category_is_clamped(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-1001")
    monkeypatch.setenv("TOP_PER_CATEGORY", "99")
    assert Settings().top_per_category == 12
    monkeypatch.setenv("TOP_PER_CATEGORY", "0")
    assert Settings().top_per_category == 1


def test_select_returns_at_most_six_per_category():
    deals = [_deal(f"m{i}", f"Samsung Galaxy A{i} smartphone") for i in range(10)]
    winners = select_category_winners(deals, top_n=6)
    assert len(winners["Mobiles"]) == 6
