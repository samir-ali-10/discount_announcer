from __future__ import annotations

import re

from discount_announcer.models import ProductDeal

# English + Arabic signals for women's fashion / beauty segments.
WOMEN_DENYLIST = [
    r"\bwomen\b",
    r"\bwoman\b",
    r"\bwomens\b",
    r"\bwomen'?s\b",
    r"\bladies\b",
    r"\blady\b",
    r"\bfemale\b",
    r"\bgirls?\b",
    r"\bmaternity\b",
    r"\blingurie\b",
    r"\blingirie\b",
    r"\bbingirie\b",
    r"\babaya\b",
    r"\bhijab\b",
    r"\bniqab\b",
    r"\bheels?\b",
    r"fashion[-_/ ]women",
    r"women[-_/ ]fashion",
    r"نساء",
    r"نسائي",
    r"نسائية",
    r"حريمي",
    r"للنساء",
    r"سيدات",
    r"بنات",
    r"عباية",
    r"حجاب",
    r"لانجري",
]

WOMEN_PATTERN = re.compile("|".join(WOMEN_DENYLIST), re.IGNORECASE)


def is_womens_product(deal: ProductDeal) -> bool:
    haystack = " | ".join([deal.title, *deal.category_signals])
    return bool(WOMEN_PATTERN.search(haystack))


def exclude_womens_categories(deals: list[ProductDeal]) -> list[ProductDeal]:
    return [deal for deal in deals if not is_womens_product(deal)]
