"""How 👍/👎 votes on alerts affect later alerts. Pure functions, no I/O.

Votes never change discount levels. A 👎 mutes that product until it is cheaper
than when it was disliked (database `is_muted`). Net votes on a brand and on a
listing's search category move a qualifying deal's score, which decides which
deals are checked and alerted first when a scan has more than it can send."""
from __future__ import annotations

PER_VOTE = 5          # score points per net vote
MAX_VOTES = 2         # per brand and per category, so a few taps cannot dominate the discount


def kind_of(category: str | None) -> str | None:
    """The kind of product a listing's search category names ("hair oil"), or
    None when the category says nothing about the product (the price-drops page)."""
    k = (category or "").strip().lower()
    return None if not k or k.startswith("price drops") else k


def preference_bonus(prefs: dict, brand: str | None, category: str | None) -> float:
    """`prefs` maps ("brand", name) and ("category", kind) to net votes."""
    def capped(n: int) -> int:
        return max(-MAX_VOTES, min(MAX_VOTES, n))
    b = prefs.get(("brand", (brand or "").strip().lower()), 0) if brand else 0
    k = kind_of(category)
    return PER_VOTE * (capped(b) + capped(prefs.get(("category", k), 0) if k else 0))


def prefs_from_votes(votes) -> dict:
    """Net votes per ("brand", name) and ("category", kind) from each product's
    latest vote (rows with vote, brand, category)."""
    prefs: dict = {}
    for r in votes:
        for k in (("brand", (r["brand"] or "").strip().lower()), ("category", kind_of(r["category"]))):
            if k[1]:
                prefs[k] = prefs.get(k, 0) + r["vote"]
    return prefs
