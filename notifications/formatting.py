"""Mobile-friendly Telegram message builders (HTML parse mode)."""
from __future__ import annotations

import html
from datetime import datetime, timezone

from config import IST, PLATFORM_DISPLAY
from intelligence.deal_types import TIER_EMOJI, TIER_LABEL
from intelligence.units import parse_pack
from sites import QUICKCOMPARE, site_of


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


REALERT_HEAD = {"further price drop": "📉 PRICE DROPPED AGAIN", "back in stock": "🔁 BACK IN STOCK",
                "deal is back": "♻️ DEAL IS BACK"}
MAX_NAME = 150


def deal_message(c: dict, d, h, peers: list[dict], loc: dict, reason: str) -> tuple[str, list[tuple[str, str]], str | None]:
    """Short alert: fits a Telegram photo caption (1024 characters), so the
    product photo can be shown with it."""
    t = d.metrics.get("tier")
    head = REALERT_HEAD.get(reason)
    head = f"{head} · {TIER_EMOJI[t]}" if head and t else head or TIER_LABEL.get(t, "🔥 DEAL")
    score = d.metrics.get("score", d.score)
    name = display_name(c.get("brand"), c.get("name"))
    if len(name) > MAX_NAME:
        name = name[:MAX_NAME - 1].rstrip() + "…"
    pack = parse_pack(c.get("pack_raw"))
    # The product name comes first: a phone's notification preview shows only the start.
    lines = [f"<b>{esc(name)}</b> · {esc(c.get('pack_raw'))}" + (" (variable weight)" if pack and pack.approx else ""),
             f"<b>{head} · {d.discount_pct:.0f}% off · score {score:.0f}</b>"]
    hs = d.metrics.get("history_status")
    mrp, note = d.metrics.get("mrp_used", c.get("mrp")), d.metrics.get("mrp_note")
    if note == "missing":
        mrp_text = f"MRP {rs(mrp)} on other apps"
    elif note:
        mrp_text = f"MRP {rs(mrp)}; {plat(c.get('platform'))} lists {rs(d.metrics.get('mrp_listed'))}"
    else:
        mrp_text = f"MRP {rs(mrp)}" + (", not shown on the product page" if c.get("mrp_not_on_page") else "")
    lines.append(f"<b>{rs(c.get('price'))}</b>  ({mrp_text})"
                 + (f" · usual {rs(h.usual)}" if hs in ("genuine_drop", "usual_price") and h.usual else "")
                 + (f" · was {rs(d.metrics.get('site_high'))} on {esc(d.metrics.get('site_high_date'))}"
                    if hs == "site_drop" and d.metrics.get("site_high_date") else ""))
    lines.append(" · ".join([plat(c.get("platform"))]
                            + ([f"⏱ {esc(c['delivery_info'])}"] if c.get("delivery_info") else [])
                            + [f"📍 {esc(loc['label'])}"]))
    if hs in ("genuine_drop", "usual_price") and h.lowest is not None and c["price"] < h.lowest:
        hist = "📉 Lowest we've seen"
    elif hs == "genuine_drop":
        hist = f"📉 {d.metrics.get('drop_vs_usual_pct', 0):.0f}% below usual"
    elif hs == "site_drop":
        hist = f"📉 {d.metrics.get('drop_vs_usual_pct', 0):.0f}% below its 7-day high (QuickCompare history)"
    elif hs == "cheaper_elsewhere":
        hist = f"🏷 {d.metrics['below_other_shops_pct']:.0f}% below the cheapest other shop"
        if h.usual and d.metrics.get("history", {}).get("sufficient"):
            hist += f" · usual here {rs(h.usual)}"
    elif hs == "usual_price":
        hist = "📊 About its usual price"
    else:
        hist = "🆕 No price history yet — not confirmed as a real drop"
    others = sorted((p for p in peers if p.get("in_stock") and p.get("price") and p.get("platform") != c.get("platform")),
                    key=lambda p: p["price"])
    if others and others[0]["price"] > c["price"]:
        hist += f" · {rs(others[0]['price'] - c['price'])} cheaper than {plat(others[0].get('platform'))}"
    lines.append(hist)
    buttons = []
    if c.get("outbound_url"):
        buttons.append((f"🛍 View deal on {plat(c.get('platform'))}", c["outbound_url"]))
    if c.get("url"):
        buttons.append((f"🔍 Compare on {(site_of(c['url']) or QUICKCOMPARE).name}", c["url"]))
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
    emoji = TIER_EMOJI.get(m.get("tier"), "")
    return (f"{i}. {emoji + ' ' if emoji else ''}<b>{esc(display_name(r['brand'], r['name']))}</b> ({esc(r['pack_raw'])}) — {plat(r['platform'])} "
            f"{rs(r['price'])} <s>{rs(r['mrp'])}</s> · {r['discount_pct']:.0f}% off MRP"
            + (f" · {drop:.0f}% below usual" if drop is not None else "") + f" · {esc(loc_label)}")
