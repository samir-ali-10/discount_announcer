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

# Compact product objects embedded in deals/landing page JS payloads.
PRODUCT_RE = re.compile(
    r'\{"asin":"(?P<asin>[A-Z0-9]{10})","title":"(?P<title>(?:\\.|[^"\\])*)"'
    r'.*?"link":"(?P<link>[^"]*)"'
    r'.*?"priceToPay":\{[^}]*?"price":"(?P<current>[0-9.]+)"'
    r'.*?"basisPrice":\{[^}]*?"price":"(?P<original>[0-9.]+)"'
    r'.*?"hiRes":\{"baseUrl":"(?P<img_base>[^"]+)","extension":"(?P<img_ext>[^"]+)"',
    re.DOTALL,
)

# Slightly looser fallback when link/image ordering differs.
PRODUCT_LOOSE_RE = re.compile(
    r'\{"asin":"(?P<asin>[A-Z0-9]{10})","title":"(?P<title>(?:\\.|[^"\\])*)"'
    r'.*?"priceToPay":\{[^}]*?"price":"(?P<current>[0-9.]+)"'
    r'.*?"basisPrice":\{[^}]*?"price":"(?P<original>[0-9.]+)"',
    re.DOTALL,
)

IMAGE_NEAR_ASIN_RE = re.compile(
    r'"asin":"(?P<asin>[A-Z0-9]{10})".{0,2500}?"hiRes":\{"baseUrl":"(?P<img_base>[^"]+)","extension":"(?P<img_ext>[^"]+)"'
    r'|"hiRes":\{"baseUrl":"(?P<img_base2>[^"]+)","extension":"(?P<img_ext2>[^"]+)".{0,2500}?"asin":"(?P<asin2>[A-Z0-9]{10})"',
    re.DOTALL,
)


def _unescape_js_string(value: str) -> str:
    try:
        return bytes(value, "utf-8").decode("unicode_escape")
    except Exception:  # noqa: BLE001
        return value.replace('\\"', '"').replace("\\/", "/")


def _image_map(html: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for match in IMAGE_NEAR_ASIN_RE.finditer(html):
        asin = match.group("asin") or match.group("asin2")
        base = match.group("img_base") or match.group("img_base2")
        ext = match.group("img_ext") or match.group("img_ext2")
        if asin and base and ext:
            mapping[asin] = f"{base}.{ext}"
    return mapping


def _extract_raw_products(html: str) -> list[dict[str, Any]]:
    images = _image_map(html)
    products: list[dict[str, Any]] = []
    seen: set[str] = set()

    for match in PRODUCT_RE.finditer(html):
        asin = match.group("asin")
        if asin in seen:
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

    if len(products) >= 5:
        return products

    for match in PRODUCT_LOOSE_RE.finditer(html):
        asin = match.group("asin")
        if asin in seen:
            continue
        image_url = images.get(asin)
        if not image_url:
            continue
        seen.add(asin)
        products.append(
            {
                "asin": asin,
                "title": _unescape_js_string(match.group("title")),
                "link": f"/dp/{asin}",
                "current": match.group("current"),
                "original": match.group("original"),
                "image_url": image_url,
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
