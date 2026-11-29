from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from discount_announcer.models import ProductDeal, SourceSite

logger = logging.getLogger(__name__)

# Noon is sensitive to fingerprinting; a minimal desktop-like header set is more reliable.
NOON_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "application/json",
    "Accept-Language": "en-EG,en;q=0.9",
    "Referer": "https://www.noon.com/egypt-en/",
    "x-locale": "en-eg",
    "x-platform": "web",
}

# Broad non-women queries so every category can reach 4 deals.
NOON_SEARCH_QUERIES = [
    "tv",
    "mobile",
    "laptop",
    "headphones",
    "appliance",
    "air conditioner",
    "washing machine",
    "kitchen",
    "coffee machine",
    "men shoes",
    "men watch",
    "sports",
    "dumbbell",
    "pampers",
    "detergent",
]

NOON_API_URLS = [
    "https://www.noon.com/_svc/catalog/api/v3/u/search",
]


def _image_url(hit: dict[str, Any]) -> str | None:
    if hit.get("image_url"):
        return str(hit["image_url"])
    image_key = hit.get("image_key") or hit.get("imageKey")
    if image_key:
        return f"https://f.nooncdn.com/products/tr:n-t_400/{image_key}.jpg"
    images = hit.get("image_keys") or hit.get("images") or []
    if isinstance(images, list) and images:
        first = images[0]
        if isinstance(first, str) and first.startswith("http"):
            return first
        if isinstance(first, str):
            return f"https://f.nooncdn.com/products/tr:n-t_400/{first}.jpg"
    return None


def _product_url(hit: dict[str, Any]) -> str | None:
    pdp = hit.get("pdp_url")
    if isinstance(pdp, str) and pdp:
        if pdp.startswith("http"):
            return pdp
        return f"https://www.noon.com/egypt-en{pdp if pdp.startswith('/') else '/' + pdp}"

    sku = hit.get("sku") or hit.get("offer_code")
    slug = hit.get("url") or hit.get("slug") or ""
    if isinstance(slug, str) and slug.startswith("http"):
        return slug
    if sku and slug:
        slug = str(slug).strip("/")
        return f"https://www.noon.com/egypt-en/{slug}/{sku}/p/"
    if sku:
        return f"https://www.noon.com/egypt-en/search?q={quote(str(sku))}"
    return None


def _category_signals(hit: dict[str, Any]) -> list[str]:
    signals: list[str] = []
    for key in ("name", "brand", "category", "department"):
        value = hit.get(key)
        if isinstance(value, str):
            signals.append(value)
    categories = hit.get("categories") or hit.get("breadcrumbs") or []
    if isinstance(categories, list):
        for item in categories:
            if isinstance(item, str):
                signals.append(item)
            elif isinstance(item, dict):
                name = item.get("name") or item.get("title")
                if name:
                    signals.append(str(name))
    wishlist = hit.get("wishlist_data") or {}
    if isinstance(wishlist, dict) and wishlist.get("cat_id") is not None:
        signals.append(f"cat:{wishlist['cat_id']}")
    return signals


def _to_deal(hit: dict[str, Any]) -> ProductDeal | None:
    sku = hit.get("sku")
    title = hit.get("name") or hit.get("title")
    if not sku or not title:
        return None

    sale_price = hit.get("sale_price")
    list_price = hit.get("price")
    try:
        if sale_price is None:
            return None
        current = float(sale_price)
        original = float(list_price)
    except (TypeError, ValueError):
        return None

    image_url = _image_url(hit)
    product_url = _product_url(hit)
    if not image_url or not product_url:
        return None

    return ProductDeal(
        product_id=f"noon:{sku}",
        title=str(title),
        image_url=image_url,
        product_url=product_url,
        current_price=current,
        original_price=original,
        source=SourceSite.NOON_EG,
        category_signals=_category_signals(hit),
    )


def _hits_from_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        hits = payload.get("hits")
        if isinstance(hits, list):
            return [h for h in hits if isinstance(h, dict)]
        data = payload.get("data")
        if isinstance(data, dict) and isinstance(data.get("hits"), list):
            return [h for h in data["hits"] if isinstance(h, dict)]
    return []


def _fetch_noon_json(client: httpx.Client, url: str) -> dict | list:
    """Single-attempt fetch with a tight timeout (Noon often stalls)."""
    logger.info("GET JSON %s", url)
    response = client.get(
        url,
        headers=NOON_HEADERS,
        timeout=httpx.Timeout(12.0, connect=8.0),
    )
    response.raise_for_status()
    return response.json()


def collect_noon_eg_deals(
    client: httpx.Client,
    *,
    max_candidates: int = 40,
) -> list[ProductDeal]:
    deals: list[ProductDeal] = []
    errors: list[str] = []
    seen: set[str] = set()
    consecutive_failures = 0

    for query in NOON_SEARCH_QUERIES:
        if len(deals) >= max_candidates:
            break
        for base in NOON_API_URLS:
            url = f"{base}?q={quote(query)}&limit=20&page=1"
            try:
                payload = _fetch_noon_json(client, url)
                hits = _hits_from_payload(payload)
                logger.info("Noon EG query=%s -> %s hits", query, len(hits))
                consecutive_failures = 0
                for hit in hits:
                    deal = _to_deal(hit)
                    if not deal or not deal.is_valid_discount():
                        continue
                    if deal.product_id in seen:
                        continue
                    seen.add(deal.product_id)
                    deals.append(deal)
                    if len(deals) >= max_candidates:
                        break
            except Exception as exc:  # noqa: BLE001
                message = f"{url}: {exc}"
                logger.warning("Noon EG collector failed for %s", message)
                errors.append(message)
                consecutive_failures += 1
                # Bail early when Noon is clearly unreachable from this network.
                if consecutive_failures >= 2 and not deals:
                    raise RuntimeError(
                        "Noon EG collector failed repeatedly: " + "; ".join(errors[:2])
                    ) from exc

    if not deals and errors:
        raise RuntimeError("Noon EG collector failed: " + "; ".join(errors[:3]))
    return deals[:max_candidates]
