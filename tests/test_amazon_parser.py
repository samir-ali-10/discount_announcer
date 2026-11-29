from discount_announcer.collectors.amazon_eg import _extract_raw_products, _to_deal


SAMPLE = r'''
{"asin":"B0GWKBHQTQ","title":"Samsung 55 Inch QLED TV","link":"/Samsung/dp/B0GWKBHQTQ",
"price":{"priceToPay":{"label":"Deal Price:","price":"28729.0","strikethrough":false},
"basisPrice":{"label":"List:","price":"35999.0","strikethrough":true}},
"image":{"hiRes":{"baseUrl":"https://m.media-amazon.com/images/I/81ZyktLDlLL","extension":"jpg","width":2560}}}
'''


def test_extract_and_normalize_amazon_product():
    raw = _extract_raw_products(SAMPLE)
    assert len(raw) == 1
    deal = _to_deal(raw[0])
    assert deal is not None
    assert deal.product_id == "amazon:B0GWKBHQTQ"
    assert deal.current_price == 28729.0
    assert deal.original_price == 35999.0
    assert "amazon.eg" in deal.product_url
    assert deal.image_url.endswith(".jpg")
    assert deal.is_valid_discount()
