"""Product types and how good a deal is for that type. Pure functions, no I/O.

A product's type comes from words in its name, else from the listing's
category/search term. Each type has its own Good/Hot/Steal MRP-discount levels
(config `deal_types`); the last type, `other`, takes its Good level from
`threshold_percent` so `/threshold` keeps working. This module is the only
owner of these decisions: the detector, scanner and messages use its results."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

TIER_LABEL = {"good": "🔥 GOOD DEAL", "hot": "🔥🔥 HOT DEAL", "steal": "🔥🔥🔥 STEAL"}
TIER_EMOJI = {"good": "🔥", "hot": "🔥🔥", "steal": "🔥🔥🔥"}


@dataclass(frozen=True)
class DealType:
    id: str
    label: str
    good: float
    hot: float
    steal: float
    min_below_usual: float | None = None
    keywords: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    name_only: bool = False       # only the product name can select this type, never the search term
    exclude_context: tuple[str, ...] = ()   # category/search terms whose listings are never this type ("hair oil")
    enough_off: float | None = None  # from this MRP discount the price needs no proof of a drop
    own_history_only: bool = False  # only our own tracked prices prove a drop, not QuickCompare's 7-day high


def load_types(cfg: dict) -> list[DealType]:
    # Gadget, appliance and tool words (config `non_food_words`) keep every food
    # type from matching ("Rice Cooker", "Mint Green Earbuds"); one shared list.
    non_food = tuple(cfg.get("non_food_words", ()))
    out = []
    for e in cfg.get("deal_types", []):
        if e["id"] == "other":
            continue
        # Gadget types (`"non_food": true`) are made of those words, so they keep their own excludes only.
        ex = tuple(e.get("exclude", ())) + (() if e.get("non_food") else non_food)
        out.append(_make({**e, "exclude": ex}, float(e["good"])))
    other = next((e for e in cfg.get("deal_types", []) if e["id"] == "other"),
                 {"id": "other", "label": "Other", "hot": 85, "steal": 90})
    out.append(_make(other, float(cfg["threshold_percent"])))
    return out


def _make(e: dict, good: float) -> DealType:
    hot = max(float(e["hot"]), good)
    return DealType(e["id"], e.get("label", e["id"]), good, hot, max(float(e["steal"]), hot),
                    float(e["min_below_usual"]) if e.get("min_below_usual") is not None else None,
                    tuple(e.get("keywords", ())), tuple(e.get("exclude", ())), bool(e.get("name_only", False)),
                    tuple(e.get("exclude_context", ())),
                    float(e["enough_off"]) if e.get("enough_off") is not None else None, bool(e.get("own_history_only", False)))


@lru_cache(maxsize=256)
def _words(words: tuple[str, ...]) -> re.Pattern | None:
    if not words:
        return None
    return re.compile(r"\b(?:" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")\b", re.I)


def _match(t: DealType, text: str) -> bool:
    kw = _words(t.keywords)
    return bool(kw and kw.search(text)) and not _excluded(t, text)


def _excluded(t: DealType, text: str | None) -> bool:
    ex = _words(t.exclude)
    return bool(text and ex and ex.search(text))


def _blocked_by_context(t: DealType, context: str | None) -> bool:
    ex = _words(t.exclude_context)
    return bool(context and ex and ex.search(context))


def classify(name: str | None, context: str | None, types: list[DealType], cfg: dict | None = None) -> DealType:
    for text, is_name in ((name, True), (context, False)):
        if not text:
            continue
        for t in types[:-1]:
            if not (is_name or not t.name_only) or _blocked_by_context(t, context):
                continue
            if _match(t, text) and (is_name or t.id != "fresh" or not _excluded(t, name)):   # "Capsicum" also makes scales
                return t
    return types[-1]


def required_drop(t: DealType, cfg: dict) -> float | None:
    """How far below its normal price (our 30-day usual, or the app's recent high on
    QuickCompare) a deal of this type must be, in percent; None = the MRP discount
    alone is enough. The only owner of this rule: a type's own `min_below_usual`,
    else `history.genuine_drop_min_percent` when `alerts.require_history` is on."""
    if t.min_below_usual is not None:
        return t.min_below_usual
    if cfg.get("alerts", {}).get("require_history"):
        return float(cfg["history"]["genuine_drop_min_percent"])
    return None


def tier(discount: float | None, t: DealType) -> str | None:
    if discount is None or discount < t.good:
        return None
    if discount >= t.steal:
        return "steal"
    if discount >= t.hot:
        return "hot"
    return "good"


def min_good(types: list[DealType]) -> float:
    return min(t.good for t in types)


def deal_score(discount: float, t: DealType, below_usual_pct: float | None, cheaper_pct: float | None) -> float:
    """40 for just meeting the type's Good level, up to 100 with a deeper
    discount, a price well below its usual price, and other apps costing more."""
    span = max(100.0 - t.good, 1e-9)
    d = min(max((discount - t.good) / span, 0.0), 1.0)
    b = min(max(below_usual_pct or 0.0, 0.0), 50.0) / 50
    c = min(max(cheaper_pct or 0.0, 0.0), 50.0) / 50
    return round(min(100.0, 40 + 35 * d + 15 * b + 10 * c), 1)
