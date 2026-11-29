from discount_announcer.models import ProductDeal, RankedDeal, SourceSite
from discount_announcer.preferences import (
    apply_preferences,
    build_group_preferences,
    filter_categories_for_posting,
)


def _deal(product_id: str, title: str, price: float = 10000.0) -> ProductDeal:
    return ProductDeal(
        product_id=product_id,
        title=title,
        image_url="https://example.com/a.jpg",
        product_url="https://www.amazon.eg/dp/X",
        current_price=price,
        original_price=price * 1.4,
        source=SourceSite.AMAZON_EG,
        category_signals=["Mobiles"],
    )


def test_preferences_inactive_before_min_votes():
    payload = {
        "ratings": [
            {
                "product_id": "p1",
                "rating": "up",
                "user_id": 1,
                "category": "Mobiles",
                "source": "Amazon EG",
                "title": "Samsung Galaxy phone",
                "current_price": 12000,
            }
        ]
        * 10,
        "products": {},
    }
    prefs = build_group_preferences(payload, min_votes=25)
    assert prefs.enabled is False
    assert "learning" in prefs.summary_line().lower()


def test_preferences_mute_and_boost_after_threshold():
    ratings = []
    for i in range(20):
        ratings.append(
            {
                "product_id": f"m{i}",
                "rating": "up",
                "user_id": i,
                "category": "Mobiles",
                "source": "Amazon EG",
                "title": "Samsung midrange phone",
                "current_price": 14000,
            }
        )
    for i in range(10):
        ratings.append(
            {
                "product_id": f"g{i}",
                "rating": "down",
                "user_id": i,
                "category": "Grocery & Baby",
                "source": "Noon EG",
                "title": "Baby formula pack",
            }
        )
    prefs = build_group_preferences({"ratings": ratings, "products": {}}, min_votes=25)
    assert prefs.enabled is True
    assert "Mobiles" in prefs.boosted_categories
    assert "Grocery & Baby" in prefs.muted_categories
    kept = filter_categories_for_posting(
        ["Mobiles", "Grocery & Baby", "Electronics"],
        prefs,
    )
    assert "Grocery & Baby" not in kept
    assert "Mobiles" in kept


def test_apply_preferences_reorders_liked_titles():
    ratings = [
        {
            "product_id": f"m{i}",
            "rating": "up",
            "user_id": i,
            "category": "Mobiles",
            "source": "Amazon EG",
            "title": "Samsung Galaxy A54 phone",
            "current_price": 13000,
        }
        for i in range(25)
    ]
    prefs = build_group_preferences({"ratings": ratings, "products": {}}, min_votes=25)
    ranked = [
        RankedDeal(
            deal=_deal("other", "Generic tablet bundle", 9000),
            score=1.0,
            discount_pct=0.3,
            savings_egp=3000,
        ),
        RankedDeal(
            deal=_deal("phone", "Samsung Galaxy A54 phone", 13000),
            score=1.0,
            discount_pct=0.3,
            savings_egp=3000,
        ),
    ]
    rescored = apply_preferences(ranked, category="Mobiles", prefs=prefs)
    assert rescored[0].deal.product_id == "phone"
    assert rescored[0].score > rescored[1].score
