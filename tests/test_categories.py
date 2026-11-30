from discount_announcer.categories import CATEGORY_ORDER, classify_deal, group_by_category
from discount_announcer.job import select_category_winners
from discount_announcer.models import ProductDeal, SourceSite


def _deal(
    product_id: str,
    title: str,
    current: float,
    original: float,
    *,
    source: SourceSite = SourceSite.AMAZON_EG,
) -> ProductDeal:
    return ProductDeal(
        product_id=product_id,
        title=title,
        image_url="https://example.com/img.jpg",
        product_url="https://www.amazon.eg/dp/TEST",
        current_price=current,
        original_price=original,
        source=source,
        category_signals=[],
    )


def test_classify_common_categories():
    assert classify_deal(_deal("1", "Samsung Galaxy A37 5G", 100, 200)) == "Mobiles"
    assert classify_deal(_deal("2", "Samsung 55 Inch QLED TV", 100, 200)) == "Electronics"
    assert (
        classify_deal(_deal("3", "Haier Air Conditioner 1.5 HP", 100, 200))
        == "Home Appliances"
    )


def test_categories_never_receive_other_categories_products():
    deals = [
        _deal("m1", "iPhone 17 Pro", 900, 1000),
        _deal("m2", "Samsung Galaxy phone", 700, 1000),
        _deal("m3", "Xiaomi Redmi smartphone", 500, 900),
        _deal("m4", "Honor mobile 5G", 400, 800),
        _deal("m5", "Nokia smartphone", 300, 600),
        _deal("t1", "LG OLED TV 55", 10000, 20000),
        _deal("t2", "Sony soundbar speaker", 2000, 4000),
        *[
            _deal(
                f"extra{i}",
                f"Generic discounted item {i}",
                100 + i,
                300 + i,
                source=SourceSite.NOON_EG if i % 2 else SourceSite.AMAZON_EG,
            )
            for i in range(10)
        ],
    ]
    winners = select_category_winners(deals, top_n=4)
    assert len(winners["Mobiles"]) == 4
    assert all(p.deal.product_id.startswith("m") for p in winners["Mobiles"])
    assert {p.deal.product_id for p in winners["Electronics"]} == {"t1", "t2"}
    assert all(p.deal.product_id.startswith("extra") for p in winners["Other"])
    assert "Home & Kitchen" not in winners
    for category, picks in winners.items():
        for item in picks:
            assert classify_deal(item.deal) == category
    ids = [item.deal.product_id for picks in winners.values() for item in picks]
    assert len(ids) == len(set(ids))


def test_phone_accessories_are_not_mobiles():
    assert classify_deal(_deal("c1", "iPhone 15 case clear", 100, 200)) == "Electronics"
    assert classify_deal(_deal("c2", "Anker power bank 20000mAh", 100, 200)) == "Electronics"
    assert classify_deal(_deal("c3", "Samsung Galaxy Tab tablet", 100, 200)) == "Electronics"


def test_overrides_move_or_drop_products():
    deals = [
        _deal("x1", "Nespresso coffee machine phone app", 100, 200),
        _deal("x2", "Samsung Galaxy A15", 100, 200),
    ]
    grouped = group_by_category(deals, overrides={"x1": "Home & Kitchen", "x2": "drop"})
    assert [d.product_id for d in grouped["Home & Kitchen"]] == ["x1"]
    assert "Mobiles" not in grouped


def test_group_by_category_keys():
    deals = [
        _deal("a", "Men's running shoes sneakers", 100, 200),
        _deal("b", "Pampers diapers size 5", 100, 200),
    ]
    grouped = group_by_category(deals)
    assert "Fashion" in grouped or "Sports" in grouped
    assert "Grocery & Baby" in grouped
