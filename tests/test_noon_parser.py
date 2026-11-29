from discount_announcer.collectors.noon_eg import _hits_from_payload, _to_deal


SAMPLE = {
    "hits": [
        {
            "sku": "N70357053V",
            "brand": "Infinix",
            "name": "Smart 20 Dual SIM Shadow Black 128GB",
            "price": 11399,
            "sale_price": 8350,
            "url": "smart-20-dual-sim-shadow-black",
            "image_url": "https://f.nooncdn.com/p/example.jpg",
            "pdp_url": "/smart-20-dual-sim-shadow-black/N70357053V/p/?o=abc",
        }
    ]
}


def test_noon_hit_normalization():
    hits = _hits_from_payload(SAMPLE)
    deal = _to_deal(hits[0])
    assert deal is not None
    assert deal.product_id == "noon:N70357053V"
    assert deal.source.value == "Noon EG"
    assert deal.current_price == 8350
    assert deal.original_price == 11399
    assert deal.product_url.startswith("https://www.noon.com/egypt-en/")
    assert deal.is_valid_discount()
