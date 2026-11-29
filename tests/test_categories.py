from discount_announcer.categories import classify_deal, group_by_category
from discount_announcer.job import select_category_winners
from discount_announcer.models import ProductDeal, SourceSite


def _deal(product_id: str, title: str, current: float, original: float) -> ProductDeal:
    return ProductDeal(
        product_id=product_id,
        title=title,
        image_url="https://example.com/img.jpg",
        product_url="https://www.amazon.eg/dp/TEST",
        current_price=current,
        original_price=original,
        source=SourceSite.AMAZON_EG,
        category_signals=[],
    )


def test_classify_common_categories():
    assert classify_deal(_deal("1", "Samsung Galaxy A37 5G", 100, 200)) == "Mobiles"
    assert classify_deal(_deal("2", "Samsung 55 Inch QLED TV", 100, 200)) == "Electronics"
    assert (
        classify_deal(_deal("3", "Haier Air Conditioner 1.5 HP", 100, 200))
        == "Home Appliances"
    )


def test_select_top_four_per_category():
    deals = [
        _deal("m1", "iPhone 17 Pro", 900, 1000),
        _deal("m2", "Samsung Galaxy phone", 700, 1000),
        _deal("m3", "Xiaomi Redmi smartphone", 500, 900),
        _deal("m4", "Honor mobile 5G", 400, 800),
        _deal("m5", "Nokia smartphone", 300, 600),
        _deal("t1", "LG OLED TV 55", 10000, 20000),
        _deal("t2", "Sony soundbar speaker", 2000, 4000),
    ]
    winners = select_category_winners(deals, top_n=4)
    assert "Mobiles" in winners
    assert len(winners["Mobiles"]) == 4
    assert "Electronics" in winners
    assert len(winners["Electronics"]) == 2
    assert all(item.deal.product_id.startswith("m") for item in winners["Mobiles"])


def test_group_by_category_keys():
    deals = [
        _deal("a", "Men's running shoes sneakers", 100, 200),
        _deal("b", "Pampers diapers size 5", 100, 200),
    ]
    grouped = group_by_category(deals)
    assert "Fashion" in grouped or "Sports" in grouped
    assert "Grocery & Baby" in grouped
