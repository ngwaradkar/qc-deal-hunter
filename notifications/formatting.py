"""Mobile-friendly Telegram message builders (HTML parse mode)."""
from __future__ import annotations

import html
from datetime import datetime, timezone

from config import IST, PLATFORM_DISPLAY
from intelligence.units import parse_pack, unit_price
from intelligence.detector import COUPON_WORDS


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=False)


def rs(v: float | None) -> str:
    if v is None:
        return "?"
    return f"₹{v:,.0f}" if abs(v - round(v)) < 0.005 else f"₹{v:,.2f}"


def ist(ts: str | datetime | None) -> str:
    if ts is None:
        return "?"
    dt = datetime.fromisoformat(ts) if isinstance(ts, str) else ts
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")


def plat(pid: str | None) -> str:
    return PLATFORM_DISPLAY.get(pid or "", pid or "?")


def offer_conditions(text: str | None) -> str:
    t = (text or "").lower()
    hits = [w for w in COUPON_WORDS if w in t]
    return ("⚠️ " + ", ".join(hits)) if hits else "None shown on QuickCompare"


def deal_message(c: dict, d, h, peers: list[dict], loc: dict, reason: str) -> tuple[str, list[tuple[str, str]], str | None]:
    pack = parse_pack(c.get("pack_raw"))
    up = unit_price(c.get("price"), pack)
    savings = (c["mrp"] - c["price"]) if c.get("mrp") and c.get("price") else None
    head = {"new deal": "🔥 NEW DEAL", "further price drop": "📉 PRICE DROPPED AGAIN", "back in stock": "🔁 BACK IN STOCK",
            "deal is back": "♻️ DEAL IS BACK"}.get(reason, "🔥 DEAL")
    lines = [f"<b>{head} · {d.discount_pct:.0f}% off MRP</b>", "",
             f"🛒 <b>{esc(display_name(c.get('brand'), c.get('name')))}</b>"]
    approx = bool(pack and pack.approx)
    lines.append(f"📦 {esc(c.get('pack_raw'))}" + (" (variable weight)" if approx else "")
                 + (f" · {'~' if approx else ''}{rs(up[0])}/{up[1]}" if up else ""))
    lines.append(f"💰 MRP {rs(c.get('mrp'))} → <b>{rs(c.get('price'))}</b>  (MRP discount {d.discount_pct:.1f}%, save {rs(savings)})")
    if h.previous is not None:
        lines.append(f"⏮ Previous: {rs(h.previous)} · Usual (30-day median): {rs(h.usual)} · Lowest seen: {rs(h.lowest)}")
    drop_abs = d.metrics.get("drop_vs_usual_abs")
    drop_pct = d.metrics.get("drop_vs_usual_pct")
    hs = d.metrics.get("history_status")
    if hs == "genuine_drop" and drop_abs is not None:
        lines.append(f"📉 Genuine drop: {rs(drop_abs)} ({drop_pct:.1f}%) below its usual price · {h.count} past observations")
    elif hs == "usual_price":
        lines.append(f"📊 Our history: about its usual price ({-drop_pct:+.1f}% vs usual {rs(h.usual)}, "
                     f"{h.count} observations)")
    else:
        lines.append(f"📊 Our history: {esc(h.note)} — MRP discount verified, price trend not yet known")
    lines.append(f"🏬 {plat(c.get('platform'))} · {'✅ In stock' if c.get('in_stock') else '❌ Out of stock'}"
                 + (f" · ⏱ {esc(c['delivery_info'])}" if c.get("delivery_info") else ""))
    lines.append(f"📍 {esc(loc['label'])}")
    if peers:
        others = []
        for p in sorted(peers, key=lambda x: (x.get("price") or 1e9)):
            s = f"{plat(p.get('platform'))} {rs(p.get('price'))}" if p.get("in_stock") else f"{plat(p.get('platform'))} OOS"
            others.append(s)
        lines.append("🔁 Other platforms: " + " · ".join(others[:5]))
        adv = d.metrics.get("cross_platform_advantage_pct")
        if adv is not None and adv > 0:
            lines.append(f"🥇 Cheapest verified: {plat(c.get('platform'))} ({adv:.0f}% below next best)")
    else:
        lines.append("🔁 Other platforms: none listed for this product")
    if d.metrics.get("best_before"):
        lines.append(f"🗓 Listing shows best-before {esc(d.metrics['best_before'])}")
    lines.append(f"🧾 Offer conditions: {offer_conditions(c.get('offer_text'))}")
    lines.append("💸 Fees & final payable: unverified (QuickCompare does not show delivery/handling fees)")
    lines.append(f"🕒 Verified {ist(c.get('observed_at'))}")
    buttons = []
    if c.get("outbound_url"):
        buttons.append((f"🛍 View deal on {plat(c.get('platform'))}", c["outbound_url"]))
    if c.get("url"):
        buttons.append(("🔍 Compare on QuickCompare", c["url"]))
    return "\n".join(lines), buttons, c.get("image_url")


def display_name(brand: str | None, name: str | None) -> str:
    """Brand + name ("Coriander Leaves", "bb Royal Singara Flour"), without repeating
    a brand the name already starts with."""
    name = (name or "").strip()
    brand = (brand or "").strip()
    if not brand or brand.lower() in ("unbranded", "generic") or name.lower().startswith(brand.lower()):
        return name or brand
    return f"{brand} {name}"


def deal_line(i: int, r, loc_label: str) -> str:
    """One-line summary for /deals, /top3 and the daily summary. `r` is a row
    joined deals+observations."""
    import json
    m = json.loads(r["metrics"]) if r["metrics"] else {}
    drop = m.get("drop_vs_usual_pct")
    return (f"{i}. <b>{esc(display_name(r['brand'], r['name']))}</b> ({esc(r['pack_raw'])}) — {plat(r['platform'])} "
            f"{rs(r['price'])} <s>{rs(r['mrp'])}</s> · {r['discount_pct']:.0f}% off MRP"
            + (f" · {drop:.0f}% below usual" if drop is not None else "") + f" · {esc(loc_label)}")
