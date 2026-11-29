from discount_announcer.filters import exclude_womens_categories, is_womens_product
from discount_announcer.models import ProductDeal, SourceSite
from discount_announcer.ranker import pick_top_n, pick_winner, rank_deals


def _deal(**kwargs) -> ProductDeal:
    base = dict(
        product_id="amazon:TEST",
        title="Generic gadget",
        image_url="https://example.com/img.jpg",
        product_url="https://www.amazon.eg/dp/TEST",
        current_price=100,
        original_price=200,
        source=SourceSite.AMAZON_EG,
        category_signals=[],
    )
    base.update(kwargs)
    return ProductDeal(**base)


def test_excludes_womens_products():
    women = _deal(title="Women's summer dress", product_id="a1")
    men = _deal(title="Men's running shoes", product_id="a2")
    arabic = _deal(title="حذاء نسائي أنيق", product_id="a3")
    assert is_womens_product(women) is True
    assert is_womens_product(arabic) is True
    assert is_womens_product(men) is False
    kept = exclude_womens_categories([women, men, arabic])
    assert [d.product_id for d in kept] == ["a2"]


def test_mixed_ranking_orders_by_score():
    high_pct_low_save = _deal(
        product_id="pct",
        current_price=50,
        original_price=100,  # 50% / 50 EGP
    )
    low_pct_high_save = _deal(
        product_id="save",
        current_price=8000,
        original_price=10000,  # 20% / 2000 EGP
    )
    ranked = rank_deals([high_pct_low_save, low_pct_high_save])
    assert len(ranked) == 2
    assert ranked[0].score >= ranked[1].score


def test_pick_winner_skips_recent_ids():
    a = _deal(product_id="a", current_price=40, original_price=100)
    b = _deal(product_id="b", current_price=500, original_price=1000)
    ranked = rank_deals([a, b])
    top_id = ranked[0].deal.product_id
    other_id = ranked[1].deal.product_id
    winner = pick_winner(ranked, exclude_ids={top_id})
    assert winner is not None
    assert winner.deal.product_id == other_id


def test_pick_top_n_skips_recent_ids():
    deals = [
        _deal(product_id="a", current_price=40, original_price=100),
        _deal(product_id="b", current_price=50, original_price=100),
        _deal(product_id="c", current_price=60, original_price=100),
        _deal(product_id="d", current_price=70, original_price=100),
        _deal(product_id="e", current_price=80, original_price=100),
    ]
    ranked = rank_deals(deals)
    top_id = ranked[0].deal.product_id
    picks = pick_top_n(ranked, n=4, exclude_ids={top_id})
    assert len(picks) == 4
    assert all(item.deal.product_id != top_id for item in picks)


def test_pick_top_n_backfills_when_most_ids_were_posted():
    deals = [
        _deal(product_id="a", current_price=40, original_price=100),
        _deal(product_id="b", current_price=50, original_price=100),
        _deal(product_id="c", current_price=60, original_price=100),
        _deal(product_id="d", current_price=70, original_price=100),
    ]
    ranked = rank_deals(deals)
    # Pretend almost everything was already posted — still must return 4.
    exclude = {item.deal.product_id for item in ranked[:3]}
    picks = pick_top_n(ranked, n=4, exclude_ids=exclude)
    assert len(picks) == 4

