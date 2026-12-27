"""Reads the rendered Catch-A-Price grocery pages (selectors observed 2026-12-27).

A card groups offers from several shops and can mix different models, so an
offer is identified by its own shop link: the link holds the shop's product id
and, except on Instamart, the product's name."""
from __future__ import annotations

import logging
import re
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from config import canonical_platform
from intelligence.matching import full_name, name_similarity, norm_text
from intelligence.units import packs_equal, parse_pack, parse_rupees
from scanner.browser import SiteBlocked
from scanner.location import LocationCheck, distance_m
from sites import CATCHAPRICE

log = logging.getLogger("scanner.catchaprice")

HOME = "/grocery"
CARD = "main [role=button][aria-label]:has(a[href])"
MAX_PLACE_ERROR_M = 500
CHALLENGE_WORDS = ("captcha", "verify you are human", "are you a robot", "access denied", "too many requests",
                   "just a moment", "rate limit")

_OFFERS_JS = r"""root => [...root.querySelectorAll('a[href^="http"]')].map(a => ({
    url: a.href, shop: (a.querySelector('img[alt]') || {}).alt || null,
    amounts: [...a.querySelectorAll('p')].map(p => p.textContent.trim()).filter(t => /^₹/.test(t)),
    delivery: ((a.querySelector('span[title]') || [...a.querySelectorAll('span')]
        .find(x => !/best price/i.test(x.textContent)) || {}).textContent || '').trim(),
    text: a.textContent.trim()})).filter(o => o.shop)"""
_PACK_JS = r"""root => { const b = [...root.querySelectorAll('button')].filter(x =>
    x.children.length === 2 && /^\d+ platforms?$/.test(x.children[1].textContent.trim()));
    const on = b.filter(x => x.classList.contains('border-blue-500'));
    return on.length === 1 ? on[0].children[0].textContent.trim() : b.length === 1 ? b[0].children[0].textContent.trim() : null; }"""
CARDS_JS = f"""() => {{ const offers = {_OFFERS_JS}; const pack = {_PACK_JS};
  return [...document.querySelectorAll('main [role=button][aria-label]')].filter(c => c.querySelector('a[href]'))
    .map(c => {{ const p = [...c.querySelectorAll('p')].filter(x => !x.closest('a')); const img = c.querySelector('img');
      return {{brand: p.length > 1 ? p[0].textContent.trim() : null, name: (p[p.length - 1] || {{}}).textContent || '',
               pack: pack(c), image: img ? img.src : null, offers: offers(c)}}; }}); }}"""
PRODUCT_JS = f"""() => {{ const offers = {_OFFERS_JS}; const pack = {_PACK_JS};
  const m = document.querySelector('main'); const h = m && m.querySelector('h1'); if (!h) return null;
  const b = h.previousElementSibling; const img = m.querySelector('img');
  return {{brand: b ? b.textContent.trim() : null, name: h.textContent.trim(), pack: pack(m),
           image: img ? img.src : null, offers: offers(m)}}; }}"""

# ------------------------------------------------------------------ shop links
_LINKS = {   # shop: (product id, product name) patterns on the link's path
    "blinkit": r"^/prn/(?P<name>.+)/prid/(?P<id>\d+)",
    "zepto": r"^/pn/(?P<name>.+)/pvid/(?P<id>[\w-]+)",
    "bigbasket": r"^/pd/(?P<id>\d+)(?:/(?P<name>[^/]+))?",
    "flipkart_minutes": r"^/(?P<name>[^/]+)/p/(?P<id>itm\w+)",
    "instamart": r"^/instamart/(?:item|p)/(?P<id>[\w-]+)",
    "milkbasket": r"^/product/(?P<id>\d+)",
    "jiomart": r"^/p(?:roduct)?/(?:[^/]+/)?(?P<name>.+)-(?P<id>\d+)$",
    "dmart": r"^/product/(?P<name>[^/]+)",
}
_LINK_PACK = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(kg|kgs|g|gm|gms|ml|l|ltr|litre|litres)\b", re.I)
_MODEL = re.compile(r"^(?=.*\d{3})[a-z]*\d+[a-z]*$")
_NOT_MODEL = re.compile(r"^\d+(?:mah|ml|gm?s?|kg|hz|gb|tb|mbps|mbs|mb|w|mm|cm|db|pcs?|h|hrs?|k)$")


def parse_link(shop: str, url: str) -> tuple[str | None, str | None]:
    """(shop's product id, product name in the link); None for what the link lacks."""
    u = urlsplit(url)
    m = re.match(_LINKS.get(shop, r"(?!)"), unquote(u.path))
    if not m:
        return None, None
    g = m.groupdict()
    if shop == "dmart":
        g["id"] = (parse_qs(u.query).get("selectedProd") or [None])[0]
    if shop == "flipkart_minutes":   # one Flipkart page can hold several variants
        pid = (parse_qs(u.query).get("pid") or [None])[0]
        g["id"] = pid or g["id"]
    name = re.sub(r"\s+", " ", (g.get("name") or "").replace("-", " ")).strip() or None
    return g.get("id"), name


def link_packs(link_name: str | None) -> list:
    """Weights and volumes written in a link name ("select atta 5 kg pouch")."""
    return [p for p in (parse_pack(f"{n} {u}") for n, u in _LINK_PACK.findall(link_name or "")) if p]


def same_model(a: str | None, b: str | None) -> bool:
    """False when both names carry model numbers and none is shared (Rockerz 425 / Rockerz 650)."""
    def models(s):
        return {t for t in norm_text(s).split() if _MODEL.match(t) and not _NOT_MODEL.match(t)}
    ma, mb = models(a), models(b)
    return not (ma and mb) or bool(ma & mb)


def names_agree(a: str, b: str, min_similarity: float) -> bool:
    return same_model(a, b) and name_similarity(a, b) >= min_similarity


# ------------------------------------------------------------------ cards
def parse_card(raw: dict, min_similarity: float = 0.6) -> list[dict]:
    """One dict per priced offer. "Unavailable" offers are left out: shops drop in and
    out between page loads, so absence is unknown, not out of stock."""
    brand, name = (raw.get("brand") or "").strip() or None, (raw.get("name") or "").strip()
    title, pack_raw = full_name(brand, name), raw.get("pack")
    out = []
    for o in raw.get("offers") or []:
        shop = canonical_platform(o.get("shop"))
        pid, link_name = parse_link(shop, o["url"]) if shop else (None, None)
        amounts = [parse_rupees(a) for a in o.get("amounts") or []]
        if not pid or not amounts or amounts[0] is None:
            continue
        packs = link_packs(link_name)
        pack = parse_pack(pack_raw)
        pack_ok = not packs or pack is None or any(packs_equal(p, pack) for p in packs) or pack.unit not in ("g", "ml")
        out.append({
            "product_key": f"cap:{shop}:{pid}", "platform": shop, "outbound_url": o["url"],
            "name": link_name[:1].upper() + link_name[1:] if link_name else name,
            "brand": brand, "listing_brand": brand, "title": title, "link_name": link_name, "pack_raw": pack_raw,
            "price": amounts[0], "mrp": amounts[1] if len(amounts) > 1 else None, "in_stock": True,
            "delivery_info": o.get("delivery") or None, "image_url": raw.get("image"),
            "name_verified": bool(link_name) and pack_ok and names_agree(title, link_name, min_similarity)})
    # Instamart's link has no name: accept it alone on its card, or when a name-checked shop shows the same MRP.
    for r in out:
        if not r["link_name"]:
            r["name_verified"] = len(raw["offers"]) == 1 or any(
                p["name_verified"] and p["link_name"] and p["mrp"] and p["mrp"] == r["mrp"] for p in out if p is not r)
    for r in out:
        r["listing_name"] = full_name(brand, r["name"])
        r["peers"] = [p for p in out if p is not r and p["name_verified"] and r["name_verified"]
                      and same_model(p["name"], r["name"])]
    return out


def list_path(entry: dict) -> str:
    """A category list, or the site's own search for `search` (some categories are badly sorted there)."""
    if entry.get("search"):
        return f"{HOME}/s/{quote(entry['search'])}"
    q = {"category": entry["category"]}
    if entry.get("sub_category"):
        q["sub_category"] = entry["sub_category"]
    if entry.get("sort"):
        q["sort"] = entry["sort"]
    return f"{HOME}/s?{urlencode(q)}"


# ------------------------------------------------------------------ refusals
def refusals(page) -> list[int]:
    """Statuses of the site's own data requests that were refused, collected from now on."""
    seen: list[int] = []

    def on_response(r):
        if r.status in CATCHAPRICE.refused and r.request.resource_type in ("xhr", "fetch") and (
                CATCHAPRICE.owns(urlsplit(r.url).hostname) or "grocery-api" in (urlsplit(r.url).hostname or "")):
            seen.append(r.status)
    page.on("response", on_response)
    return seen


def stop_if_refused(page, refused: list[int]) -> None:
    if refused:
        raise SiteBlocked(f"Catch-A-Price refused its data requests (HTTP {refused[0]})")
    text = (page.evaluate("() => document.querySelector('main [role=button] a') ? '' : "
                          "((document.body && document.body.innerText) || '').slice(0, 3000)") or "").lower()
    hit = next((w for w in CHALLENGE_WORDS if w in text), None)
    if hit:
        raise SiteBlocked(f"Catch-A-Price shows a check page ({hit!r})")


# ------------------------------------------------------------------ place
PLACE_JS = """() => { try { return {lat: localStorage.lat, lon: localStorage.lon, pincode: localStorage.pincode,
    address: localStorage.address}; } catch (e) { return null; } }"""     # storage is denied on a browser error page


def evaluate_place(state: dict | None, loc: dict, max_distance_m: float = MAX_PLACE_ERROR_M) -> LocationCheck:
    """Pure check of the place the site stored against the configured one. Problems never
    contain the address: they can reach public logs."""
    chk = LocationCheck(ok=False)
    st = state or {}
    chk.address, chk.pincode = st.get("address"), str(st.get("pincode") or "").strip('"') or None
    try:
        chk.lat, chk.lon = float(str(st.get("lat")).strip('"')), float(str(st.get("lon")).strip('"'))
    except ValueError:
        chk.problems.append("no location stored by the site")
        return chk
    if chk.pincode != str(loc["expected_pincode"]):
        chk.problems.append("PIN code differs from the expected one")
    d = distance_m(chk.lat, chk.lon, loc["expected_lat"], loc["expected_lon"])
    if d > max_distance_m:
        chk.problems.append(f"place is {d:.0f} m from the expected one (limit {max_distance_m:.0f} m)")
    chk.ok = not chk.problems
    return chk


def verify_place(page, loc: dict) -> LocationCheck:
    return evaluate_place(page.evaluate(PLACE_JS), loc)


def place_queries(loc: dict) -> list[str]:
    """Ways to write the place, tried in turn: the site's lookup is exact for one form
    and kilometres off for another, depending on the address."""
    forms = [loc.get("search_query"), loc.get("expected_formatted_address"),
             f"{loc.get('search_query') or ''} {loc.get('expected_pincode') or ''}".strip()]
    return list(dict.fromkeys(f for f in forms if f))


def dismiss_popups(page) -> None:
    """Close the app advert whenever it covers the page and decline optional cookies."""
    advert = page.get_by_role("button", name="Not now", exact=True)
    page.add_locator_handler(advert, lambda b: b.click())
    decline = page.get_by_role("button", name="Reject optional cookies", exact=True)
    if decline.count():
        decline.first.click()


def open_page(s, path: str, settle_ms: int = 4500):
    """Open a page of the site, set up to close popups and notice refused data requests
    (set up again if the browser had to be restarted)."""
    page = s.goto(path, settle_ms=settle_ms)
    if getattr(s, "prepared_page", None) is not page:
        s.prepared_page, s.refused = page, refusals(page)
        dismiss_popups(page)
    stop_if_refused(page, s.refused)
    return page


def ensure_place(s, loc: dict) -> LocationCheck:
    page = open_page(s, HOME)
    chk = verify_place(page, loc)
    for query in place_queries(loc):
        if chk.ok:
            break
        s.throttle()
        page.get_by_label("Change delivery location").first.click()
        page.get_by_placeholder("Search a new address").fill(query)
        page.get_by_role("button", name="Search", exact=True).last.click()
        chk = _wait_place(page, loc)
        stop_if_refused(page, s.refused)
        if page.get_by_placeholder("Search a new address").count():   # lookup failed: the box stays open
            page.keyboard.press("Escape")
    return chk


def _wait_place(page, loc: dict, tries: int = 10) -> LocationCheck:
    for _ in range(tries):
        page.wait_for_timeout(1000)
        chk = verify_place(page, loc)
        if chk.ok:
            break
    return chk
