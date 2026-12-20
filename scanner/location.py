"""Location selection and verification.

The active QuickCompare location is read from two independent places the site
itself maintains: localStorage['geolocation'] and the header location button's
title. Both must match the configured place before any data is trusted."""
from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field

from scanner.browser import SiteBlocked

log = logging.getLogger("scanner.location")


@dataclass
class LocationCheck:
    ok: bool
    address: str | None = None
    place_id: str | None = None
    pincode: str | None = None
    lat: float | None = None
    lon: float | None = None
    header_title: str | None = None
    problems: list[str] = field(default_factory=list)


def distance_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def evaluate(geo_json: str | None, header_title: str | None, loc: dict, max_distance_m: float = 150) -> LocationCheck:
    """Pure check of the site's stored location against the configured one."""
    chk = LocationCheck(ok=False, header_title=header_title)
    if not geo_json:
        chk.problems.append("no location stored by the site")
        return chk
    try:
        g = json.loads(geo_json)
    except (TypeError, ValueError):
        chk.problems.append("unreadable stored location")
        return chk
    chk.address = g.get("formatted_address")
    chk.place_id = g.get("place_id")
    chk.pincode = str(g.get("pincode") or "") or None
    try:
        chk.lat, chk.lon = float(g.get("latitude")), float(g.get("longitude"))
    except (TypeError, ValueError):
        chk.problems.append("missing coordinates")
    if chk.place_id != loc["expected_place_id"]:
        chk.problems.append(f"place_id {chk.place_id!r} != expected {loc['expected_place_id']!r}")
    if chk.pincode != loc["expected_pincode"]:
        chk.problems.append(f"pincode {chk.pincode!r} != expected {loc['expected_pincode']!r}")
    if chk.address != loc["expected_formatted_address"]:
        chk.problems.append(f"address {chk.address!r} != expected")
    if chk.lat is not None:
        d = distance_m(chk.lat, chk.lon, loc["expected_lat"], loc["expected_lon"])
        if d > max_distance_m:
            chk.problems.append(f"coordinates {d:.0f} m from expected")
    if (header_title or "").strip() != loc["expected_formatted_address"]:
        chk.problems.append(f"header shows {header_title!r}")
    chk.ok = not chk.problems
    return chk


def read_state(page) -> tuple[str | None, str | None]:
    geo = page.evaluate("localStorage.getItem('geolocation')")
    title = None
    btn = page.locator("header button[title]").first
    if btn.count():
        title = btn.get_attribute("title")
    return geo, title


def verify(page, loc: dict) -> LocationCheck:
    geo, title = read_state(page)
    return evaluate(geo, title, loc)


def _open_dialog(page):
    okay = page.get_by_role("button", name="Okay")
    if okay.count():
        okay.first.click()
    page.locator("header button").first.click()
    box = page.get_by_placeholder("Search area, street or landmark")
    box.wait_for(state="visible", timeout=10000)
    return box


def list_suggestions(page, query: str) -> list[tuple[str, str]]:
    box = _open_dialog(page)
    box.fill("")
    box.press_sequentially(query, delay=50)
    page.wait_for_timeout(3500)
    out = []
    items = page.locator("[role=dialog] li")
    for i in range(items.count()):
        parts = [p.strip() for p in items.nth(i).inner_text().split("\n") if p.strip()]
        out.append((parts[0] if parts else "", parts[1] if len(parts) > 1 else ""))
    return out


GEO = "localStorage.getItem('geolocation')"
APPLY_TIMEOUT_MS = 20000   # the site looks the place up after the click; slow from far-away runners


def choose(page, query: str, index: int, timeout_ms: int = APPLY_TIMEOUT_MS) -> bool:
    """Click suggestion `index` and wait until the site stores a different location.
    Returns False when the stored location never changed (the click did not apply)."""
    list_suggestions(page, query)
    before = page.evaluate(GEO)
    page.locator("[role=dialog] li").nth(index).locator("button").first.click()
    try:
        page.wait_for_function(f"{GEO} !== {json.dumps(before)}", timeout=timeout_ms)
    except Exception:  # noqa: BLE001 - Playwright timeout: the location did not change
        return False
    page.wait_for_timeout(1500)   # let the header catch up with the stored location
    return True


def set_location(session, loc: dict) -> LocationCheck:
    """Select the configured place through the site's own location dialog,
    trying only suggestions whose title/subtitle match the configuration, and
    accept the result only if verification passes."""
    page = session.goto("/", settle_ms=4000)
    sugg = list_suggestions(page, loc["search_query"])
    cands = [i for i, (t, s) in enumerate(sugg)
             if t == loc["suggestion_title"] and loc["suggestion_subtitle_contains"] in s]
    log.info("location suggestions for %r: %s -> candidates %s", loc["search_query"], sugg, cands)
    page.keyboard.press("Escape")
    found = f"{len(sugg)} suggestions, {len(cands)} matching the configured place"
    last = LocationCheck(ok=False, problems=[f"no matching suggestion ({found})"])
    for i in cands:
        for attempt in (1, 2):
            page = session.goto("/", settle_ms=3000)
            applied = choose(page, loc["search_query"], i)
            last = verify(page, loc)
            if last.ok:
                return last
            note = (f"suggestion {i + 1} attempt {attempt}: "
                    + ("site stored a different place" if applied
                       else f"the site's location did not change within {APPLY_TIMEOUT_MS // 1000} s of the click"))
            log.warning("%s; %s", note, last.problems)
            last.problems.append(f"{note} ({found})")
    return last


def ensure(session, loc: dict) -> LocationCheck:
    page = session.goto("/", settle_ms=4000)
    chk = verify(page, loc)
    if chk.ok:
        return chk
    log.info("location not active (%s); selecting it", chk.problems)
    try:
        return set_location(session, loc)
    except SiteBlocked:
        raise
    except Exception as e:  # re-raised with what the site actually served
        first = str(e).strip().splitlines()[0] if str(e).strip() else ""
        raise RuntimeError(f"location setup failed: {type(e).__name__}: {first} | page: {session.describe_page()}") from e
