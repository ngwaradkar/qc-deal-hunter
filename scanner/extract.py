"""DOM extractors for the rendered QuickCompare pages. Selectors come from the
live site's accessible structure (aria-labels, roles, <s> for MRP) observed
during the feasibility study; see docs/FEASIBILITY.md."""
from __future__ import annotations

import re

from config import canonical_platform
from intelligence.units import all_rupees, parse_rupees

# ---------------------------------------------------------------- deals page
DEALS_JS = r"""
() => {
  const out = [];
  const cards = [...document.querySelectorAll('button')].filter(b =>
      b.querySelector('s') && b.querySelector('[role=link][aria-label^="Open on "]'));
  cards.forEach((b, i) => {
    b.setAttribute('data-qcdh-card', String(i));
    const plat = b.querySelector('[role=link][aria-label^="Open on "]').getAttribute('aria-label');
    const img = b.querySelector('img');
    const s = b.querySelector('s');
    const priceEl = [...b.querySelectorAll('span')].find(x => !x.closest('s') && /^₹/.test(x.textContent.trim())
                         && x.children.length === 0);
    const off = [...b.querySelectorAll('span')].find(x => /% OFF$/.test(x.textContent.trim()));
    const divs = [...b.children].filter(x => x.tagName === 'DIV');
    const nameEl = b.querySelector('.line-clamp-2') || divs[1];
    const badge = divs.length ? divs[divs.length - 1].textContent.trim() : '';
    out.push({idx: i, platform_text: plat, name: (nameEl ? nameEl.textContent : (img ? img.alt : '')).trim(),
              mrp_text: s ? s.textContent : null, price_text: priceEl ? priceEl.textContent : null,
              off_text: off ? off.textContent.trim() : null, badge: badge,
              image: img ? img.src : null});
  });
  return out;
}
"""


def parse_deal_card(raw: dict) -> dict:
    badge = raw.get("badge") or ""
    pack = badge.split("·", 1)[1].strip() if "·" in badge else None
    return {
        "card_idx": raw["idx"],
        "platform": canonical_platform(raw.get("platform_text")),
        "platform_text": raw.get("platform_text"),
        "name": (raw.get("name") or "").strip(),
        "mrp": parse_rupees(raw.get("mrp_text")),
        "price": parse_rupees(raw.get("price_text")),
        "site_off_text": raw.get("off_text"),
        "site_badge": badge or None,
        "pack_raw": pack or None,
        "image_url": raw.get("image") if (raw.get("image") or "").startswith("https://") else None,
    }


def deal_cards(page) -> list[dict]:
    return [parse_deal_card(r) for r in page.evaluate(DEALS_JS)]


# ------------------------------------------------------ category / search
ROWS_JS = r"""
() => {
  const rows = [...document.querySelectorAll('div[role=button][aria-label*="₹"]')];
  const out = [];
  for (const r of rows) {
    const group = r.parentElement && r.parentElement.parentElement;
    if (!group) continue;
    const head = group.firstElementChild;
    const hk = head ? [...head.children].map(x => x.textContent.trim()) : [];
    const prices = [...r.querySelectorAll('span')].filter(x => x.children.length === 0 && /^₹[0-9,.]+$/.test(x.textContent.trim()));
    let mrp = null, price = null;
    for (const p of prices) {
      const st = getComputedStyle(p);
      const struck = p.closest('s') || /line-through/.test(st.textDecorationLine || st.textDecoration);
      if (struck) mrp = p.textContent.trim(); else price = p.textContent.trim();
    }
    const packEl = r.querySelector('div[title]');
    const unitEl = [...r.querySelectorAll('div')].find(x => x.children.length === 0 && /\/\s*\d*\s*\w+$/.test(x.textContent.trim()) && x.textContent.includes('₹'));
    // Product picture: the nearest ancestor (card) holding an https image that is not a platform logo.
    const isProductImg = im => /^https:/.test(im.src) && !/\/(platforms|logos)\//.test(im.src);
    let img = null; let n = group;
    for (let i = 0; i < 3 && n && !img; i++) { n = n.parentElement; img = n && [...n.querySelectorAll('img')].find(isProductImg); }
    const off = n ? [...n.querySelectorAll('span')].find(x => /% OFF$/.test(x.textContent.trim())) : null;
    out.push({aria: r.getAttribute('aria-label'), brand: hk.length > 1 ? hk[0] : null,
              name: hk.length > 1 ? hk[1] : (hk[0] || null), mrp_text: mrp, price_text: price,
              pack: packEl ? packEl.getAttribute('title') : null, unit: unitEl ? unitEl.textContent.trim() : null,
              logo_alt: (r.querySelector('img') || {}).alt || null, text: r.innerText,
              image: img ? img.src : null, off_text: off ? off.textContent.trim() : null});
  }
  return out;
}
"""

APPS_JS = r"""
() => {
  const h = [...document.querySelectorAll('*')].find(e => e.children.length === 0 && /^apps\s*·\s*\d+\/\d+$/i.test(e.textContent.trim()));
  if (!h) return null;
  let n = h; for (let i = 0; i < 3; i++) n = n.parentElement;
  return n.innerText;
}
"""

SUMMARY_JS = r"""
() => { const e = [...document.querySelectorAll('*')].find(e => e.children.length === 0 && /^Checked \d+ apps/.test(e.textContent.trim()));
        return e ? e.textContent.trim() : null; }
"""


def parse_aria(aria: str) -> dict:
    """'Zepto, ₹28, 8 min, 1 pack (500 ml)' / 'Milkbasket, ₹33, out of stock, 500 ML'."""
    parts = [p.strip() for p in (aria or "").split(",")]
    if len(parts) < 3:
        return {}
    plat, price_s, status = parts[0], parts[1], parts[2]
    pack = ", ".join(parts[3:]) or None
    oos = "out of stock" in status.lower()
    return {"platform_text": plat, "platform": canonical_platform(plat), "price": parse_rupees(price_s),
            "in_stock": not oos, "delivery_info": None if oos else status, "pack_raw": pack}


def parse_row(raw: dict) -> dict:
    a = parse_aria(raw.get("aria") or "")
    if not a:
        return {}
    price = parse_rupees(raw.get("price_text")) or a.get("price")
    mrp = parse_rupees(raw.get("mrp_text"))
    return {**a, "brand": raw.get("brand"), "name": (raw.get("name") or "").strip(), "price": price, "mrp": mrp,
            "pack_raw": raw.get("pack") or a.get("pack_raw"), "unit_price_text": raw.get("unit"),
            "image_url": raw.get("image") if (raw.get("image") or "").startswith("https://") else None,
            "site_off_text": raw.get("off_text"), "row_text": raw.get("text")}


def category_rows(page) -> list[dict]:
    rows = [parse_row(r) for r in page.evaluate(ROWS_JS)]
    return [r for r in rows if r]


_APP_LINE = re.compile(r"^(?P<name>[A-Za-z][A-Za-z ]+?)\s*\|\s*(?P<status>[^|]+?)\s*\|\s*(?P<n>\d+)\s*\|\s*results")


def parse_apps(text: str | None) -> list[dict]:
    """Sidebar 'APPS' block: name / delivery-or-Closed / N results."""
    if not text:
        return []
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    out, i = [], 0
    while i < len(lines):
        if i + 3 < len(lines) and lines[i + 3].lower() == "results" and lines[i + 2].isdigit():
            pid = canonical_platform(lines[i])
            if pid:
                st = lines[i + 1]
                out.append({"platform": pid, "delivery_text": st, "results_count": int(lines[i + 2]),
                            "available": st.lower() not in ("closed", "unavailable", "not serviceable")})
                i += 4
                continue
        i += 1
    return out


def apps_status(page) -> list[dict]:
    return parse_apps(page.evaluate(APPS_JS))


def site_summary(page) -> str | None:
    return page.evaluate(SUMMARY_JS)


# ------------------------------------------------------------ product page
PRODUCT_JS = r"""
() => {
  const h1s = [...document.querySelectorAll('h1')].map(h => h.textContent.trim()).filter(Boolean);
  const sub = [...document.querySelectorAll('*')].find(e => e.children.length === 0 && /app(s)? compared$/.test(e.textContent.trim()));
  const cards = [];
  document.querySelectorAll('button[aria-label^="Open in "]').forEach((b, i) => {
    b.setAttribute('data-qcdh-open', String(i));
    let root = b;
    while (root.parentElement) {
      const par = root.parentElement;
      if (par.querySelectorAll('button[aria-label^="Open in "]').length > 1 || par.querySelector('h1,h2') ||
          /Buy on |Price History/.test(par.innerText)) break;
      root = par;
    }
    if (!root) return;
    const head = b.parentElement && b.parentElement.parentElement;
    const names = head ? [...head.firstElementChild.children].map(x => x.textContent.trim()) : [];
    const s = root.querySelector('s');
    const priceEl = [...root.querySelectorAll('span')].find(x => x.children.length === 0 && !x.closest('s') && /^₹[0-9,.]+$/.test(x.textContent.trim()));
    const logo = root.querySelector('img[alt]');
    const spans = logo && logo.parentElement ? [...logo.parentElement.querySelectorAll('span')].map(x => x.textContent.trim()) : [];
    const leafDivs = [...root.querySelectorAll('div')].filter(x => x.children.length === 0).map(x => x.textContent.trim());
    cards.push({idx: i, open_label: b.getAttribute('aria-label'), brand: names.length > 1 ? names[0] : null,
                name: names.length > 1 ? names[1] : (names[0] || null), logo_alt: logo ? logo.alt : null,
                spans: spans, mrp_text: s ? s.textContent : null, price_text: priceEl ? priceEl.textContent : null,
                leaf_divs: leafDivs, text: root.innerText});
  });
  const body = document.body.innerText;
  const og = document.querySelector('meta[property="og:image"]');
  // Gallery images are labelled "<name>, photo N from <app>" (older pages: exactly "<name>").
  const hn = h1s[h1s.length-1];
  const gallery = h1s.length ? [...document.querySelectorAll('img')].find(im => im.alt && /^https:/.test(im.src) &&
      (im.alt.trim() === hn || im.alt.startsWith(hn + ', photo'))) : null;
  return {h1: h1s[h1s.length - 1] || null, subtitle: sub ? sub.textContent.trim() : null, cards: cards,
          image: gallery ? gallery.src : (og ? og.content : null),
          low7: (body.match(/7-day low ₹[0-9,.]+ on [A-Za-z]+ \d+/) || [null])[0],
          today: (body.match(/₹[0-9,.]+ today/) || [null])[0],
          title: document.title, url: location.href};
}
"""

_STOCK_WORDS = ("out of stock", "sold out", "unavailable", "not available", "currently unavailable")


def parse_product_card(raw: dict) -> dict:
    plat = canonical_platform(raw.get("open_label")) or canonical_platform(raw.get("logo_alt"))
    text = raw.get("text") or ""
    low = text.lower()
    in_stock = not any(w in low for w in _STOCK_WORDS)
    spans = [s for s in raw.get("spans") or [] if s and s.lower() not in ("cheapest",)]
    delivery = next((s for s in spans if re.search(r"\b(min|mins|hr|hrs|tom|today|am|pm)\b", s, re.I)), None)
    leaf = [d for d in raw.get("leaf_divs") or [] if d]
    unit = next((d for d in leaf if "/" in d and "₹" in d), None)
    pack = next((d for d in leaf if d not in (raw.get("brand"), raw.get("name")) and "₹" not in d
                 and re.search(r"\d", d)), None)
    prices = all_rupees(text)
    return {
        "platform": plat, "platform_text": raw.get("open_label"), "brand": raw.get("brand"),
        "name": (raw.get("name") or "").strip(), "mrp": parse_rupees(raw.get("mrp_text")),
        "price": parse_rupees(raw.get("price_text")), "in_stock": in_stock,
        "delivery_info": None if not in_stock else delivery, "pack_raw": pack, "unit_price_text": unit,
        "cheapest_tag": "Cheapest" in (raw.get("spans") or []), "offer_text": text, "open_idx": raw["idx"],
        "all_prices": prices,
    }


# QuickCompare's Price History table on a product page: one row per app with its
# lowest and highest selling price in the shown window (7 days by default) and the
# dates. It renders only once scrolled into view.
PRICE_HISTORY_JS = r"""
() => { const t = [...document.querySelectorAll('table')].find(t => /Min Price/.test(t.innerText));
  if (!t) return null;
  return [...t.querySelectorAll('tr')].map(tr => [...tr.children].map(td => ({
      text: td.innerText.trim().replace(/\n+/g, ' | '), imgs: [...td.querySelectorAll('img')].map(i => i.alt)}))); }
"""
_HIST_CELL = re.compile(r"₹\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*\|\s*([A-Z][a-z]{2} \d{1,2})")


def parse_price_history(rows: list | None) -> dict[str, dict]:
    """{platform: {min, min_date, max, max_date}} from the table rows; a row whose
    app or prices cannot be read is left out."""
    out: dict[str, dict] = {}
    for row in rows or []:
        if len(row) < 3:
            continue
        pid = next((canonical_platform(a) for a in row[0].get("imgs") or [] if canonical_platform(a)), None)
        lo, hi = _HIST_CELL.search(row[1].get("text") or ""), _HIST_CELL.search(row[2].get("text") or "")
        if pid and lo and hi:
            out[pid] = {"min": float(lo.group(1).replace(",", "")), "min_date": lo.group(2),
                        "max": float(hi.group(1).replace(",", "")), "max_date": hi.group(2)}
    return out


def price_history(page, timeout_ms: int = 6000) -> dict[str, dict]:
    """Scroll the Price History section into view and read its table ({} if absent)."""
    head = page.get_by_text("Price History", exact=True)
    if not head.count():
        return {}
    head.first.scroll_into_view_if_needed(timeout=timeout_ms)
    page.mouse.wheel(0, 600)
    page.wait_for_selector("table:has-text('Min Price')", timeout=timeout_ms)
    return parse_price_history(page.evaluate(PRICE_HISTORY_JS))


def product_page(page) -> dict:
    raw = page.evaluate(PRODUCT_JS)
    path = re.sub(r"^https://quickcompare\.in", "", raw.get("url") or "")
    return {
        "h1": raw.get("h1"), "subtitle": raw.get("subtitle"), "url": raw.get("url"), "qc_path": path,
        "image_url": raw.get("image") if (raw.get("image") or "").startswith("https://")
        and not (raw.get("image") or "").endswith("/og-image.png") else None,
        "site_low_7d": raw.get("low7"), "site_today": raw.get("today"),
        "cards": [parse_product_card(c) for c in raw.get("cards") or []],
    }
