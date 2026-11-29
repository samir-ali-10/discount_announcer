from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urljoin

import httpx

from discount_announcer.http_client import fetch_text
from discount_announcer.models import ProductDeal, SourceSite

logger = logging.getLogger(__name__)

AMAZON_DEAL_URLS = [
    "https://www.amazon.eg/gp/goldbox?language=en_AE",
    "https://www.amazon.eg/deals?ref_=nav_cs_gb&language=en_AE",
]

# Amazon deal payloads use this field order inside each product object:
# asin -> title -> link -> hiRes image -> priceToPay -> basisPrice
# Matching image AFTER price wrongly attaches the *next* product's photo.
PRODUCT_RE = re.compile(
    r'\{"asin":"(?P<asin>[A-Z0-9]{10})","title":"(?P<title>(?:\\.|[^"\\])*)"'
    r'.*?"link":"(?P<link>[^"]*)"'
    r'.*?"hiRes":\{"baseUrl":"(?P<img_base>[^"]+)","extension":"(?P<img_ext>[^"]+)"'
    r'.*?"priceToPay":\{[^}]*?"price":"(?P<current>[0-9.]+)"'
    r'.*?"basisPrice":\{[^}]*?"price":"(?P<original>[0-9.]+)"',
    re.DOTALL,
)


def _unescape_js_string(value: str) -> str:
    try:
        return bytes(value, "utf-8").decode("unicode_escape")
    except Exception:  # noqa: BLE001
        return value.replace('\\"', '"').replace("\\/", "/")


def _extract_raw_products(html: str) -> list[dict[str, Any]]:
    products: list[dict[str, Any]] = []
    seen: set[str] = set()

    for match in PRODUCT_RE.finditer(html):
        asin = match.group("asin")
        if asin in seen:
            continue
        # Guard against rare cross-object spans: reject if another asin
        # appears between this asin and its captured image.
        span = match.group(0)
        embedded = re.findall(r'"asin":"([A-Z0-9]{10})"', span)
        if len(set(embedded)) > 1:
            continue
        seen.add(asin)
        products.append(
            {
                "asin": asin,
                "title": _unescape_js_string(match.group("title")),
                "link": match.group("link") or f"/dp/{asin}",
                "current": match.group("current"),
                "original": match.group("original"),
                "image_url": f"{match.group('img_base')}.{match.group('img_ext')}",
            }
        )
    return products


def _to_deal(item: dict[str, Any]) -> ProductDeal | None:
    asin = item.get("asin")
    title = item.get("title")
    image_url = item.get("image_url")
    if not asin or not title or not image_url:
        return None
    try:
        current = float(item["current"])
        original = float(item["original"])
    except (KeyError, TypeError, ValueError):
        return None

    link = item.get("link") or f"/dp/{asin}"
    product_url = urljoin("https://www.amazon.eg", str(link))

    return ProductDeal(
        product_id=f"amazon:{asin}",
        title=str(title),
        image_url=str(image_url),
        product_url=product_url,
        current_price=current,
        original_price=original,
        source=SourceSite.AMAZON_EG,
        category_signals=[str(title)],
    )


def collect_amazon_eg_deals(
    client: httpx.Client,
    *,
    max_candidates: int = 40,
) -> list[ProductDeal]:
    deals: list[ProductDeal] = []
    errors: list[str] = []

    for url in AMAZON_DEAL_URLS:
        try:
            html = fetch_text(client, url)
            raw_products = _extract_raw_products(html)
            logger.info("Amazon EG %s -> %s raw products", url, len(raw_products))
            for item in raw_products:
                deal = _to_deal(item)
                if deal and deal.is_valid_discount():
                    deals.append(deal)
                if len(deals) >= max_candidates:
                    break
        except Exception as exc:  # noqa: BLE001 - collector must not crash the job
            message = f"{url}: {exc}"
            logger.warning("Amazon EG collector failed for %s", message)
            errors.append(message)
        if len(deals) >= max_candidates:
            break

    unique: dict[str, ProductDeal] = {}
    for deal in deals:
        unique.setdefault(deal.product_id, deal)

    result = list(unique.values())[:max_candidates]
    if not result and errors:
        raise RuntimeError("Amazon EG collector failed: " + "; ".join(errors))
    return result
