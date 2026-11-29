from __future__ import annotations

from discount_announcer.models import ProductDeal, RankedDeal


def _normalize(values: list[float]) -> list[float]:
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    if hi - lo < 1e-9:
        return [1.0 for _ in values]
    return [(v - lo) / (hi - lo) for v in values]


def rank_deals(deals: list[ProductDeal]) -> list[RankedDeal]:
    """Mixed score: 0.55 * normalized % off + 0.45 * normalized EGP savings."""
    valid = [d for d in deals if d.is_valid_discount()]
    if not valid:
        return []

    pcts = [d.discount_pct for d in valid]
    savings = [d.savings_egp for d in valid]
    norm_pcts = _normalize(pcts)
    norm_savings = _normalize(savings)

    ranked: list[RankedDeal] = []
    for deal, n_pct, n_sav in zip(valid, norm_pcts, norm_savings, strict=True):
        score = 0.55 * n_pct + 0.45 * n_sav
        ranked.append(
            RankedDeal(
                deal=deal,
                score=score,
                discount_pct=deal.discount_pct,
                savings_egp=deal.savings_egp,
            )
        )

    ranked.sort(key=lambda item: item.score, reverse=True)
    return ranked


def pick_winner(
    ranked: list[RankedDeal],
    *,
    exclude_ids: set[str] | None = None,
) -> RankedDeal | None:
    top = pick_top_n(ranked, n=1, exclude_ids=exclude_ids)
    return top[0] if top else None


def pick_top_n(
    ranked: list[RankedDeal],
    *,
    n: int = 4,
    exclude_ids: set[str] | None = None,
) -> list[RankedDeal]:
    """Pick up to n highest-ranked deals, skipping recently posted IDs when possible."""
    if n <= 0 or not ranked:
        return []

    exclude_ids = exclude_ids or set()
    selected: list[RankedDeal] = []
    for item in ranked:
        if item.deal.product_id in exclude_ids:
            continue
        selected.append(item)
        if len(selected) >= n:
            return selected

    # If exclusions wiped the list, fall back to top-N ignoring dedupe.
    if not selected:
        return ranked[:n]
    return selected
