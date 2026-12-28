"""Product identity and cross-platform matching.

QuickCompare already groups listings across apps; we re-check every grouping
with brand, name/variant tokens and normalised pack size before treating two
listings as the same product."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from .units import Pack, packs_equal, parse_pack, unit_price

_STOP = {"the", "and", "with", "of", "for", "in", "a", "an", "pack", "pouch", "jar", "bottle", "combo", "new",
         "fresh", "premium", "pc", "pcs", "x", "g", "gm", "gms", "kg", "ml", "l", "ltr", "litre", "liter", "u",
         "unit", "units"}
_UNIT_TOKEN = re.compile(r"^\d+(\.\d+)?(g|gm|kg|ml|l|ltr|pcs?|u)?$")
# Tokens that distinguish variants; a mismatch here means a different product.
VARIANT_WORDS = {
    "toned", "double", "full", "cream", "skimmed", "lite", "light", "diet", "zero", "sugar", "sugarfree", "salted",
    "unsalted", "masala", "plain", "classic", "original", "chocolate", "vanilla", "strawberry", "mango", "lemon",
    "orange", "elaichi", "kesar", "spicy", "tangy", "tomato", "cheese", "onion", "garlic", "mint", "pudina",
    "rose", "jasmine", "lavender", "sandal", "sandalwood", "neem", "aloe", "honey", "almond", "coconut", "cow",
    "buffalo", "a2", "organic", "brown", "white", "black", "green", "red", "yellow", "small", "medium", "large",
    "xl", "xxl", "newborn", "plus", "super", "pro", "max", "mini", "ultra", "neo", "prime", "advanced", "deluxe",
    "jumbo", "refill",
}


def norm_text(s: str | None) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"\(bbd[^)]*\)", " ", s)
    s = re.sub(r"[^a-z0-9.]+", " ", s)
    return " ".join(s.split())


def tokens(s: str | None) -> set[str]:
    return {t for t in norm_text(s).split() if t not in _STOP and not _UNIT_TOKEN.match(t)}


def full_name(brand: str | None, name: str | None) -> str:
    b, n = (brand or "").strip(), (name or "").strip()
    if b and not norm_text(n).startswith(norm_text(b)):
        return f"{b} {n}".strip()
    return n


def product_key(brand: str | None, name: str | None, pack: Pack | None, pack_raw: str | None) -> str:
    ident = norm_text(full_name(brand, name)) + "|" + (pack.key if pack else norm_text(pack_raw))
    return hashlib.sha1(ident.encode("utf-8")).hexdigest()[:16]


def name_similarity(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    return inter / min(len(ta), len(tb)) * 0.5 + inter / len(ta | tb) * 0.5


def variant_difference(a: str | None, b: str | None) -> list[str]:
    """Variant words only one of the two names has (Speedmix Plus / Speedmix Super)."""
    return sorted((tokens(a) ^ tokens(b)) & VARIANT_WORDS)


@dataclass
class MatchResult:
    same: bool
    similarity: float
    pack_match: bool
    reasons: list[str]


def match(a_brand: str | None, a_name: str, a_pack: str | None, b_brand: str | None, b_name: str,
          b_pack: str | None, min_similarity: float = 0.6) -> MatchResult:
    reasons: list[str] = []
    fa, fb = full_name(a_brand, a_name), full_name(b_brand, b_name)
    sim = name_similarity(fa, fb)
    pa, pb = parse_pack(a_pack), parse_pack(b_pack)
    pack_ok = packs_equal(pa, pb)
    if not pack_ok:
        reasons.append(f"pack mismatch ({a_pack!r} vs {b_pack!r})")
    if a_brand and b_brand and norm_text(a_brand) != norm_text(b_brand) \
            and not (norm_text(a_brand) in norm_text(fb) or norm_text(b_brand) in norm_text(fa)):
        reasons.append(f"brand mismatch ({a_brand!r} vs {b_brand!r})")
    variant = variant_difference(fa, fb)
    if variant:
        reasons.append(f"variant mismatch ({variant})")
    if sim < min_similarity:
        reasons.append(f"name similarity {sim:.2f} < {min_similarity}")
    return MatchResult(same=not reasons, similarity=round(sim, 3), pack_match=pack_ok, reasons=reasons)


def cheapest(rows: list[dict], enabled: set[str]) -> dict | None:
    """Cheapest in-stock listing on an enabled platform. Rows must already be
    verified as the same product (same normalised pack)."""
    cands = [r for r in rows if r.get("in_stock") and r.get("price") and r.get("platform") in enabled]
    return min(cands, key=lambda r: r["price"]) if cands else None


def with_unit_price(row: dict) -> dict:
    up = unit_price(row.get("price"), parse_pack(row.get("pack_raw")))
    return {**row, "unit_price": up}
