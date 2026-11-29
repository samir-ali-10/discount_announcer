from __future__ import annotations

import re
from collections import defaultdict

from discount_announcer.models import ProductDeal

# Display order for Telegram posts.
CATEGORY_ORDER = [
    "Mobiles",
    "Electronics",
    "Home Appliances",
    "Home & Kitchen",
    "Grocery & Baby",
    "Fashion",
    "Sports",
    "Other",
]

# First matching rule wins. Patterns are checked against title + category signals.
_CATEGORY_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "Mobiles",
        re.compile(
            r"\b(iphone|smartphone|smart\s?phone|mobile|cellphone|phones?|"
            r"galaxy\s*[as]\d+\w*|redmi|xiaomi|infinix|oppo|realme|huawei|"
            r"honor|nokia|tablet|ipad)\b|"
            r"موبايل|هاتف|جوال",
            re.IGNORECASE,
        ),
    ),
    (
        "Home Appliances",
        re.compile(
            r"\b(air\s?conditioner|conditioner|\bac\b|split\s+air|"
            r"cool(?:ing)?\s+only|heat(?:ing)?\s+only|"
            r"\d+(?:\.\d+)?\s*hp\b|inverter\s+air|"
            r"washer|washing\s?machine|dryer|refrigerator|fridge|freezer|"
            r"dishwasher|water\s?heater|microwave|oven|vacuum|"
            r"blender|mixer|iron|fan)\b|"
            r"تكييف|غسالة|ثلاجة|ميكروويف|مكنسة",
            re.IGNORECASE,
        ),
    ),
    (
        "Electronics",
        re.compile(
            r"\b(tv|television|qled|oled|mini\s?led|monitor|laptop|notebook|"
            r"macbook|headphone|earbud|earphone|speaker|soundbar|camera|"
            r"console|playstation|xbox|ssd|hdd|router|keyboard|mouse|"
            r"kindle|tablet\s?pc)\b|"
            r"تلفزيون|لابتوب|سماعات",
            re.IGNORECASE,
        ),
    ),
    (
        "Grocery & Baby",
        re.compile(
            r"\b(diaper|pampers|baby|infant|kids?\s+shampoo|milk\b|detergent|"
            r"laundry|shampoo|toothpaste|grocery|snack|tea\b|rice)\b|"
            r"حفاض|أطفال|منظف|أرز",
            re.IGNORECASE,
        ),
    ),
    (
        "Home & Kitchen",
        re.compile(
            r"\b(kitchen|cookware|cooking\s+utensil|utensils?|pan\b|pot\b|"
            r"kettle|toaster|coffee|espresso|nespresso|grill|waffle|"
            r"sandwich\s+maker|furniture|sofa|mattress|pillow|bedding|"
            r"lamp|decor|storage|organizer|cabinet)\b|"
            r"مطبخ|أثاث|سرير",
            re.IGNORECASE,
        ),
    ),
    (
        "Fashion",
        re.compile(
            r"\b(men'?s|shirt|jeans|jacket|hoodie|sneakers|shoes|"
            r"running\s+shoes|watch|wallet|backpack|perfume|cologne)\b|"
            r"رجالي|حذاء|ساعة|عطر",
            re.IGNORECASE,
        ),
    ),
    (
        "Sports",
        re.compile(
            r"\b(sport|fitness|gym|dumbbell|treadmill|bicycle|bike|"
            r"football|soccer|yoga|protein)\b|"
            r"رياض|جيم|دراجة",
            re.IGNORECASE,
        ),
    ),
]


def classify_deal(deal: ProductDeal) -> str:
    haystack = " | ".join([deal.title, *deal.category_signals])
    for name, pattern in _CATEGORY_RULES:
        if pattern.search(haystack):
            return name
    return "Other"


def group_by_category(deals: list[ProductDeal]) -> dict[str, list[ProductDeal]]:
    grouped: dict[str, list[ProductDeal]] = defaultdict(list)
    for deal in deals:
        grouped[classify_deal(deal)].append(deal)
    return dict(grouped)
