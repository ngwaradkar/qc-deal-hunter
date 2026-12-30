"""Deal qualification. A listing is a *confirmed* (alertable) deal when every
verification check passes, and, for types with a required drop (see
`deal_types.required_drop`), the price is far enough below its normal price:
our 30-day history when sufficient, else QuickCompare's 7-day price table.
With `alerts.cheaper_than_other_shops_proves`, being that far below every other
shop's price for the same product proves a deal too (`cheaper_elsewhere_pct`).
From a type's `enough_off` discount, no drop is needed. Without any of these, such a deal is *promising* (listed, not alerted), unless
`alerts.alert_without_history` lets it through, marked as unproven, on its own
app's MRP (not one taken from other apps)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from statistics import median

from sites import site_of

from .deal_types import classify, deal_score, load_types, required_drop, tier
from .history import HistoryStats
from .matching import variant_difference
from .units import best_before, mrp_discount, packs_equal, parse_pack, reference_mrp

COUPON_WORDS = ("coupon", "promo code", "use code", "with code", "cart value", "on cart", "min order", "minimum order",
                "add items worth", "bank offer", "cashback", "on orders above", "membership", "pass price", "with pass",
                "first order", "new user")


def cheaper_elsewhere_pct(c: dict, peers: list[dict]) -> float | None:
    """How far the price is below the cheapest other shop, in percent; None without a shop that
    surely sells the same product: same MRP (a shop that shows none sells at MRP) within 10%, and
    the same variant words. A cheaper shop lowers the result even when it is not such a match."""
    others = [p for p in peers if p.get("price") and p.get("in_stock") and p.get("platform") != c.get("platform")]
    sure = [p for p in others if not variant_difference(p.get("name"), c.get("name"))
            and max(p.get("mrp") or p["price"], c["mrp"]) <= 1.1 * min(p.get("mrp") or p["price"], c["mrp"])]
    if not sure:
        return None
    best = min(p["price"] for p in others)
    return round((best - c["price"]) / best * 100, 2)


@dataclass
class Decision:
    status: str                       # confirmed | promising | rejected | below_threshold
    reasons: list[str] = field(default_factory=list)
    discount_pct: float | None = None
    metrics: dict = field(default_factory=dict)
    score: float = 0.0


def evaluate(c: dict, hist: HistoryStats, peers: list[dict], cfg: dict, enabled: set[str], now: datetime,
             location_verified: bool, today: date | None = None) -> Decision:
    """`c` is the candidate observation (product-page verified fields merged in):
    platform, name, brand, mrp, price, in_stock, pack_raw, card_pack_raw, url,
    observed_at, offer_text, verified_product_page, name_verified."""
    ver = cfg["verification"]
    reasons: list[str] = []
    # A wrong MRP on this app (other apps agree on another) is replaced before anything is judged.
    others = [p["mrp"] for p in peers if p.get("mrp") and p.get("platform") != c.get("platform")]
    mrp, mrp_note = reference_mrp(c.get("mrp"), others, float(ver["mrp_max_ratio_vs_other_platforms"]))
    listed_mrp = c.get("mrp")
    if mrp_note:
        c = {**c, "mrp": mrp}
    disc = mrp_discount(c.get("mrp"), c.get("price"))
    d = Decision(status="rejected", discount_pct=disc)
    if mrp_note:
        d.metrics.update(mrp_used=mrp, mrp_listed=listed_mrp, mrp_note=mrp_note)
    t = classify(" ".join(x for x in (c.get("brand"), c.get("name")) if x), c.get("category"), load_types(cfg))
    d.metrics["deal_type"] = t.id

    if c.get("mrp") is None or c.get("price") is None or (c.get("mrp") or 0) <= 0 or (c.get("price") or 0) <= 0:
        d.reasons = ["invalid or missing MRP/price"]
        return d
    if c["price"] > c["mrp"]:
        d.reasons = ["price above MRP"]
        return d
    if disc is None or disc < t.good:
        d.status = "below_threshold"
        d.reasons = [f"MRP discount {disc}% < {t.good:g}% ({t.label})"]
        return d

    if not location_verified:
        reasons.append("location not verified for this scan")
    if c.get("platform") not in enabled:
        reasons.append(f"platform {c.get('platform')} disabled/excluded")
    if not c.get("in_stock"):
        reasons.append("out of stock")
    if not c.get("verified_product_page"):
        reasons.append("not verified on the product page")
    if not c.get("name_verified"):
        reasons.append("product name not verified")
    pack = parse_pack(c.get("pack_raw"))
    if pack is None and t.id in ("other", "electronics") and not c.get("pack_raw") and not c.get("card_pack_raw"):
        # Gadgets and household items often show no pack at all: that is one item.
        d.metrics["pack"] = "not shown (single item)"
    elif pack is None:
        reasons.append(f"pack size not verifiable ({c.get('pack_raw')!r})")
    if c.get("card_pack_raw") and pack and not packs_equal(pack, parse_pack(c["card_pack_raw"])):
        reasons.append(f"pack size mismatch: listing {c['card_pack_raw']!r} vs product page {c.get('pack_raw')!r}")
    if site_of(c.get("url")) is None:
        reasons.append("no valid product link")
    try:
        age = now - datetime.fromisoformat(c["observed_at"])
        if age > timedelta(minutes=ver["max_price_age_minutes"]):
            reasons.append(f"stale price ({int(age.total_seconds() // 60)} min old)")
    except (KeyError, ValueError):
        reasons.append("missing observation time")
    offer = (c.get("offer_text") or "").lower()
    hits = [w for w in COUPON_WORDS if w in offer]
    if hits:
        reasons.append(f"coupon/cart-conditional offer ({', '.join(hits)})")
    bbd = best_before(c.get("name"))
    if bbd:
        days = (bbd - (today or now.date())).days
        d.metrics["best_before"] = bbd.isoformat()
        if days < 0:
            reasons.append(f"product past best-before date ({bbd.isoformat()})")
        elif days <= ver["near_expiry_reject_days"]:
            reasons.append(f"near-expiry clearance (best before {bbd.isoformat()}, {days} day(s))")

    # Misleading MRP: compare with MRPs other platforms show for the same product.
    peer_mrps = [p["mrp"] for p in peers if p.get("mrp") and p.get("platform") != c.get("platform")]
    if peer_mrps:
        ref = median(peer_mrps)
        d.metrics["peer_mrp_median"] = ref
        if c["mrp"] > ref * float(ver["mrp_max_ratio_vs_other_platforms"]):
            reasons.append(f"MRP ₹{c['mrp']:g} looks inflated vs other platforms (median ₹{ref:g})")
    peer_prices = [p["price"] for p in peers if p.get("price") and p.get("in_stock") and p.get("platform") != c.get("platform")]
    if peer_prices:
        best_other = min(peer_prices)
        d.metrics["best_other_price"] = best_other
        d.metrics["cross_platform_advantage_pct"] = round((best_other - c["price"]) / best_other * 100, 2)

    d.metrics["history"] = hist.as_dict()
    if reasons:
        d.reasons = reasons
        d.score = 0.0
        return d

    need = float(cfg["history"]["genuine_drop_min_percent"])
    need_drop = required_drop(t, cfg)   # None: the MRP discount alone qualifies
    elsewhere = None
    if cfg.get("alerts", {}).get("cheaper_than_other_shops_proves") and need_drop is not None \
            and not t.own_history_only and t.id != "fresh" and not mrp_note:   # produce: quality and MRPs vary by shop
        elsewhere = cheaper_elsewhere_pct(c, peers)
    site = c.get("site_history") or {}
    if not hist.sufficient and need_drop is not None and not t.own_history_only and (site.get("max") or 0) > c["price"]:
        # Our own history is too short: QuickCompare's Price History for this app on the
        # product page (highest selling price in the last 7 days) is the earlier price.
        drop_pct = (site["max"] - c["price"]) / site["max"] * 100
        d.metrics.update(site_high=site["max"], site_high_date=site.get("max_date"),
                         drop_vs_usual_pct=round(drop_pct, 2), drop_vs_usual_abs=round(site["max"] - c["price"], 2))
        since = f"₹{site['max']:g} on {site.get('max_date')}" if site.get("max_date") else f"₹{site['max']:g}"
        if drop_pct >= need_drop:
            d.metrics["history_status"] = "site_drop"
            d.status = "confirmed"
            d.reasons = [f"{drop_pct:.1f}% below this app's 7-day high {since} (QuickCompare price history)"]
        else:
            d.metrics["history_status"] = "site_small_drop"
            d.status = "rejected"
            d.reasons = [(f"{t.label}: only {drop_pct:.1f}% below this app's 7-day high {since} on QuickCompare "
                          f"(need ≥{need_drop:g}%)")]
    elif not hist.sufficient:
        d.metrics["history_status"] = "insufficient"
        unproven_ok = cfg.get("alerts", {}).get("alert_without_history") and not mrp_note
        if need_drop is not None and not unproven_ok:
            d.status = "promising"
            d.reasons = [f"{t.label}: needs {'our own ' if t.own_history_only else ''}price history to judge ({hist.note})"]
        else:
            d.status = "confirmed"
            d.reasons = [f"verified {disc:.1f}% below MRP; {hist.note}"]
    else:
        drop_pct = -(hist.change_vs_usual_pct or 0.0)
        d.metrics["drop_vs_usual_pct"] = round(drop_pct, 2)
        d.metrics["drop_vs_usual_abs"] = round(hist.usual - c["price"], 2) if hist.usual else None
        if need_drop is not None and drop_pct < need_drop:
            d.metrics["history_status"] = "usual_price"
            d.status = "rejected"
            d.reasons = [f"{t.label}: only {drop_pct:.1f}% below usual ₹{hist.usual:g} (need ≥{need_drop:g}%)"]
        elif drop_pct >= need:
            d.metrics["history_status"] = "genuine_drop"
            d.status = "confirmed"
            d.reasons = [f"{drop_pct:.1f}% below usual ₹{hist.usual:g} (30-day median of {hist.count} obs)"]
        else:
            d.metrics["history_status"] = "usual_price"
            d.status = "confirmed"
            d.reasons = [f"verified {disc:.1f}% below MRP; about its usual price ₹{hist.usual:g} in our history"]
    if d.status in ("promising", "rejected") and elsewhere is not None and elsewhere >= need_drop:
        d.metrics["history_status"] = "cheaper_elsewhere"
        d.metrics["below_other_shops_pct"] = elsewhere
        d.status = "confirmed"
        d.reasons = [f"{elsewhere:.1f}% below the cheapest other shop for the same product; {hist.note}"]
    if d.status in ("promising", "rejected") and t.enough_off is not None and disc >= t.enough_off and not mrp_note \
            and (hist.change_vs_usual_pct or 0) <= 10 \
            and d.metrics.get("cross_platform_advantage_pct", 0) >= 0:      # dearer than usual or than elsewhere: no
        # A very low price is worth knowing even when it is the normal one; the alert says which it is.
        d.metrics["enough_off"] = t.enough_off
        d.status = "confirmed"
        d.reasons = [f"{disc:.1f}% below MRP (no drop needed from {t.enough_off:g}%); " + d.reasons[0]]
    d.metrics["tier"] = tier(disc, t)
    d.score = d.metrics["score"] = deal_score(disc, t, d.metrics.get("drop_vs_usual_pct"),
                                              d.metrics.get("cross_platform_advantage_pct"))
    return d
