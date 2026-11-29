from discount_announcer.collectors.amazon_eg import _extract_raw_products, _to_deal


# Field order mirrors Amazon EG deal payloads: image before prices.
SAMPLE = r'''
{"asin":"B0DFCMFD8J","title":"Haier Air Conditioner 1.5 HP","link":"/Haier-Conditioner/dp/B0DFCMFD8J",
"image":{"hiRes":{"baseUrl":"https://m.media-amazon.com/images/I/61Yt50oxEgL","extension":"jpg","width":1000},
"lowRes":{"baseUrl":"https://m.media-amazon.com/images/I/41ACLOWRES","extension":"jpg"}},
"price":{"priceToPay":{"label":"Deal Price:","price":"19199.0","strikethrough":false},
"basisPrice":{"label":"List:","price":"28765.0","strikethrough":true}}}
{"asin":"B0HNKXGP6J","title":"Samsung 43-inch Mini LED Smart TV","link":"/Samsung-TV/dp/B0HNKXGP6J",
"image":{"hiRes":{"baseUrl":"https://m.media-amazon.com/images/I/7197rvUc5gL","extension":"jpg","width":1000}},
"price":{"priceToPay":{"label":"Deal Price:","price":"12000.0","strikethrough":false},
"basisPrice":{"label":"List:","price":"18000.0","strikethrough":true}}}
'''


def test_extract_and_normalize_amazon_product():
    raw = _extract_raw_products(SAMPLE)
    assert len(raw) == 2
    deal = _to_deal(raw[0])
    assert deal is not None
    assert deal.product_id == "amazon:B0DFCMFD8J"
    assert deal.current_price == 19199.0
    assert deal.original_price == 28765.0
    assert "amazon.eg" in deal.product_url
    assert deal.image_url.endswith("61Yt50oxEgL.jpg")
    assert deal.is_valid_discount()


def test_image_is_not_taken_from_next_product():
    raw = _extract_raw_products(SAMPLE)
    by_asin = {item["asin"]: item for item in raw}
    assert by_asin["B0DFCMFD8J"]["image_url"].endswith("61Yt50oxEgL.jpg")
    assert by_asin["B0HNKXGP6J"]["image_url"].endswith("7197rvUc5gL.jpg")
    assert "7197rvUc5gL" not in by_asin["B0DFCMFD8J"]["image_url"]
