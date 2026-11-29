from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, field_validator


class SourceSite(str, Enum):
    AMAZON_EG = "Amazon EG"
    NOON_EG = "Noon EG"


class ProductDeal(BaseModel):
    """Normalized deal candidate from a marketplace collector."""

    product_id: str
    title: str
    image_url: str
    product_url: str
    current_price: float = Field(gt=0)
    original_price: float = Field(gt=0)
    source: SourceSite
    category_signals: list[str] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        return " ".join(value.split())

    @property
    def discount_pct(self) -> float:
        if self.original_price <= 0:
            return 0.0
        return max(0.0, (self.original_price - self.current_price) / self.original_price)

    @property
    def savings_egp(self) -> float:
        return max(0.0, self.original_price - self.current_price)

    def is_valid_discount(self) -> bool:
        """Reject incomplete or suspicious price pairs."""
        if self.current_price <= 0 or self.original_price <= 0:
            return False
        if self.current_price >= self.original_price:
            return False
        # Ignore tiny or absurd "was" prices (likely noise / fake strikethrough).
        if self.discount_pct < 0.05:
            return False
        if self.discount_pct > 0.90:
            return False
        if not self.image_url or not self.product_url:
            return False
        return True


class RankedDeal(BaseModel):
    deal: ProductDeal
    score: float
    discount_pct: float
    savings_egp: float
    blurb: str | None = None
