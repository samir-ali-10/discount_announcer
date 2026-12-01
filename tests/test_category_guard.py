from pathlib import Path

from discount_announcer.ai_client import extract_json, is_free_model
from discount_announcer.category_guard import guard_categories, load_cache
from discount_announcer.job import build_ranked_buckets, select_category_winners
from discount_announcer.models import ProductDeal, RankedDeal, SourceSite
from discount_announcer.wishes import Wish, apply_wishes, resolve_wishes


def _deal(product_id: str, title: str, current: float = 100, original: float = 200) -> ProductDeal:
    return ProductDeal(
        product_id=product_id,
        title=title,
        image_url="https://example.com/a.jpg",
        product_url="https://www.amazon.eg/dp/X",
        current_price=current,
        original_price=original,
        source=SourceSite.AMAZON_EG,
    )


def _deals():
    return [
        _deal("k1", "Stainless kitchen pan 28cm"),
        # Rules put this in Home & Kitchen because of "kitchen"; it is really a phone.
        _deal("k2", "Samsung Galaxy kitchen edition 5G", 9000, 12000),
        _deal("m1", "Xiaomi Redmi smartphone", 5000, 7000),
    ]


def test_extract_json_handles_fences_and_noise():
    assert extract_json('```json\n{"1": "Mobiles"}\n```') == {"1": "Mobiles"}
    assert extract_json('Sure: {"0": "drop"} ok') == {"0": "drop"}
    assert extract_json("nope") is None
    assert is_free_model("google/gemma-4-31b-it:free")
    assert not is_free_model("openai/gpt-5")


def test_guard_reassigns_and_caches(tmp_path: Path):
    deals = _deals()
    buckets = build_ranked_buckets(deals)
    calls = []

    def fake_ai(system, user, max_tokens):
        calls.append(user)
        lines = user.splitlines()
        idx = next(i for i, line in enumerate(lines) if "Galaxy" in line)
        return {str(idx): "Mobiles"}

    cache_path = tmp_path / "cache.json"
    overrides = guard_categories(buckets, ai_call=fake_ai, cache_path=cache_path)
    assert overrides == {"k2": "Mobiles"}
    assert load_cache(cache_path)["k1"] == "Home & Kitchen"

    fixed = build_ranked_buckets(deals, overrides=overrides)
    assert {i.deal.product_id for i in fixed["Mobiles"]} == {"k2", "m1"}
    assert [i.deal.product_id for i in fixed["Home & Kitchen"]] == ["k1"]

    # Second run: everything cached, no AI call.
    again = guard_categories(buckets, ai_call=fake_ai, cache_path=cache_path)
    assert again == {"k2": "Mobiles"}
    assert len(calls) == 1


def test_guard_ai_failure_keeps_rules(tmp_path: Path):
    buckets = build_ranked_buckets(_deals())
    overrides = guard_categories(
        buckets, ai_call=lambda *_: None, cache_path=tmp_path / "cache.json"
    )
    assert overrides == {}
    assert not (tmp_path / "cache.json").exists()


def test_guard_ignores_invalid_categories_and_drops(tmp_path: Path):
    buckets = build_ranked_buckets(_deals())
    overrides = guard_categories(
        buckets,
        ai_call=lambda *_: {"0": "Toys", "1": "DROP"},
        cache_path=tmp_path / "cache.json",
    )
    assert "drop" in overrides.values()
    assert "Toys" not in overrides.values()


def test_winners_never_cross_categories():
    deals = [_deal(f"m{i}", f"Samsung Galaxy A{i} smartphone") for i in range(8)]
    deals.append(_deal("k1", "Stainless kitchen pan"))
    winners = select_category_winners(deals, top_n=6)
    assert len(winners["Mobiles"]) == 6
    assert [p.deal.product_id for p in winners["Home & Kitchen"]] == ["k1"]


def test_wishes_off_by_default_and_boost_when_on():
    state = {"wishes": {"1": {"text": "phones under 15k"}}, "wish_cache": {}}
    assert resolve_wishes(state, ai_call=lambda *_: {"category": "Mobiles"}, enabled=False) == []

    calls = []

    def fake_ai(system, user, max_tokens):
        calls.append(user)
        return {"category": "Mobiles", "max_price": 15000, "keywords": []}

    wishes = resolve_wishes(state, ai_call=fake_ai, enabled=True)
    assert wishes[0].max_price == 15000
    resolve_wishes(state, ai_call=fake_ai, enabled=True)
    assert len(calls) == 1  # cached

    cheap = RankedDeal(deal=_deal("a", "Phone A", 9000, 12000), score=1.0, discount_pct=0.25, savings_egp=3000)
    pricey = RankedDeal(deal=_deal("b", "Phone B", 40000, 50000), score=1.1, discount_pct=0.2, savings_egp=10000)
    boosted = apply_wishes({"Mobiles": [pricey, cheap]}, [Wish(category="Mobiles", max_price=15000)])
    assert boosted["Mobiles"][0].deal.product_id == "a"
