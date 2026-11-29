from discount_announcer.ai_curator import _apply_curation, _extract_json, curate_category_deals
from discount_announcer.models import ProductDeal, RankedDeal, SourceSite


def _ranked(product_id: str, title: str, score: float) -> RankedDeal:
    deal = ProductDeal(
        product_id=product_id,
        title=title,
        image_url="https://example.com/img.jpg",
        product_url="https://www.amazon.eg/dp/TEST",
        current_price=100,
        original_price=200,
        source=SourceSite.AMAZON_EG,
    )
    return RankedDeal(
        deal=deal,
        score=score,
        discount_pct=deal.discount_pct,
        savings_egp=deal.savings_egp,
    )


def test_extract_json_from_fenced_response():
    text = """Here you go:
```json
{"picks":[{"product_id":"a","blurb":"Solid phone deal"}]}
```
"""
    data = _extract_json(text)
    assert data["picks"][0]["product_id"] == "a"


def test_apply_curation_orders_and_adds_blurbs():
    shortlist = [
        _ranked("a", "Phone A", 0.9),
        _ranked("b", "Phone B", 0.8),
        _ranked("c", "Phone C", 0.7),
        _ranked("d", "Phone D", 0.6),
    ]
    curated = _apply_curation(
        shortlist,
        [
            {"product_id": "c", "blurb": "Best value midranger."},
            {"product_id": "a", "blurb": "Strong savings."},
            {"product_id": "missing", "blurb": "ignore"},
        ],
        top_n=4,
    )
    assert [item.deal.product_id for item in curated] == ["c", "a", "b", "d"]
    assert curated[0].blurb == "Best value midranger."
    assert curated[1].blurb == "Strong savings."


def test_curator_falls_back_without_api_key():
    shortlist = [_ranked("a", "Phone A", 0.9), _ranked("b", "Phone B", 0.8)]
    # client unused when disabled / no key
    result = curate_category_deals(
        client=None,  # type: ignore[arg-type]
        category="Mobiles",
        shortlist=shortlist,
        top_n=1,
        api_key=None,
        enabled=True,
    )
    assert len(result) == 1
    assert result[0].deal.product_id == "a"
