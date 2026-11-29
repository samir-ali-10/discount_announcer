from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

RatingValue = Literal["up", "down"]


class RatingStore:
    """
    Persists thumbs-up / thumbs-down feedback for posted deals.

    Used by rule-based group preferences (and optional tiny AI refine).
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._data: dict[str, Any] = {
            "ratings": [],
            "products": {},
            "ref_to_product": {},
        }
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        self._data["ratings"] = list(raw.get("ratings") or [])
        self._data["products"] = dict(raw.get("products") or {})
        self._data["ref_to_product"] = dict(raw.get("ref_to_product") or {})

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self._data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    @staticmethod
    def make_ref(product_id: str) -> str:
        """Short stable id for Telegram callback_data (64-byte limit)."""
        return hashlib.sha1(product_id.encode("utf-8")).hexdigest()[:12]

    def register_product(
        self,
        *,
        product_id: str,
        title: str,
        category: str,
        source: str,
        product_url: str,
        image_url: str,
        chat_id: str,
        message_id: int | None = None,
        current_price: float | None = None,
    ) -> str:
        ref = self.make_ref(product_id)
        self._data["ref_to_product"][ref] = product_id
        product = dict(self._data["products"].get(product_id) or {})
        product.update(
            {
                "product_id": product_id,
                "ref": ref,
                "title": title,
                "category": category,
                "source": source,
                "product_url": product_url,
                "image_url": image_url,
                "chat_id": str(chat_id),
                "last_message_id": message_id,
                "up": int(product.get("up") or 0),
                "down": int(product.get("down") or 0),
            }
        )
        if isinstance(current_price, (int, float)) and current_price > 0:
            product["current_price"] = float(current_price)
        self._data["products"][product_id] = product
        self.save()
        return ref

    def resolve_ref(self, ref: str) -> str | None:
        value = self._data["ref_to_product"].get(ref)
        return str(value) if value else None

    def add_rating(
        self,
        *,
        product_id: str,
        rating: RatingValue,
        user_id: int,
        username: str | None,
        chat_id: str,
        message_id: int | None = None,
    ) -> dict[str, Any]:
        """Upsert one rating per user/product and refresh aggregate counts."""
        ratings: list[dict[str, Any]] = self._data["ratings"]
        existing_index = next(
            (
                i
                for i, row in enumerate(ratings)
                if row.get("product_id") == product_id
                and int(row.get("user_id") or -1) == int(user_id)
            ),
            None,
        )
        row = {
            "product_id": product_id,
            "rating": rating,
            "user_id": int(user_id),
            "username": username,
            "chat_id": str(chat_id),
            "message_id": message_id,
            "rated_at": datetime.now(timezone.utc).isoformat(),
        }
        product_meta = dict(self._data["products"].get(product_id) or {})
        for key in ("title", "category", "source", "product_url", "image_url", "current_price"):
            if product_meta.get(key) is not None and product_meta.get(key) != "":
                row[key] = product_meta[key]

        if existing_index is None:
            ratings.append(row)
        else:
            ratings[existing_index] = row

        # Recompute aggregates for this product.
        up = sum(
            1
            for item in ratings
            if item.get("product_id") == product_id and item.get("rating") == "up"
        )
        down = sum(
            1
            for item in ratings
            if item.get("product_id") == product_id and item.get("rating") == "down"
        )
        product_meta.update(
            {
                "product_id": product_id,
                "up": up,
                "down": down,
                "score": up - down,
            }
        )
        self._data["products"][product_id] = product_meta
        self._data["ratings"] = ratings
        self.save()
        return {
            "product_id": product_id,
            "rating": rating,
            "up": up,
            "down": down,
            "title": product_meta.get("title"),
            "category": product_meta.get("category"),
        }

    def summary(self) -> dict[str, Any]:
        return {
            "total_ratings": len(self._data["ratings"]),
            "products_rated": len(
                [p for p, meta in self._data["products"].items() if (meta.get("up") or 0) + (meta.get("down") or 0) > 0]
            ),
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "ratings": list(self._data["ratings"]),
            "products": dict(self._data["products"]),
            "ref_to_product": dict(self._data["ref_to_product"]),
        }

    def merge_from_dict(self, payload: dict[str, Any]) -> None:
        """Merge ratings/products from webhook sync without wiping local refs."""
        if not isinstance(payload, dict):
            return
        incoming_ratings = list(payload.get("ratings") or [])
        by_key: dict[tuple[Any, Any], dict[str, Any]] = {}
        for row in list(self._data["ratings"]) + incoming_ratings:
            # Prefer the newest rated_at when the same user/product collides.
            key = (row.get("product_id"), row.get("user_id"))
            existing = by_key.get(key)
            if existing is None or str(row.get("rated_at") or "") >= str(
                existing.get("rated_at") or ""
            ):
                by_key[key] = row
        self._data["ratings"] = list(by_key.values())

        products = dict(self._data["products"])
        for product_id, meta in dict(payload.get("products") or {}).items():
            current = dict(products.get(product_id) or {})
            incoming = dict(meta or {})
            # Keep richer local title/url if remote is empty.
            for field, value in incoming.items():
                if value is None or value == "":
                    continue
                current[field] = value
            products[product_id] = current

        # Recompute aggregates from merged ratings.
        for product_id, meta in products.items():
            up = sum(
                1
                for item in self._data["ratings"]
                if item.get("product_id") == product_id and item.get("rating") == "up"
            )
            down = sum(
                1
                for item in self._data["ratings"]
                if item.get("product_id") == product_id and item.get("rating") == "down"
            )
            meta["up"] = up
            meta["down"] = down
            meta["score"] = up - down
            products[product_id] = meta
        self._data["products"] = products

        refs = dict(self._data["ref_to_product"])
        refs.update(dict(payload.get("ref_to_product") or {}))
        self._data["ref_to_product"] = refs
        self.save()
