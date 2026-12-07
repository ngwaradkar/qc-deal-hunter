"""Feasibility probe for a Linux CI runner (GitHub Actions): can QuickCompare be
read here at all? Same honest browser setup as on Windows (visible browser, under
a virtual display; no stealth). Read-only, a handful of throttled page loads.
Exit code 0 only if location verification and product data both work."""
import json
import sys
import time

sys.path.insert(0, ".")
import httpx  # noqa: E402

from config import EVIDENCE_DIR, ensure_dirs, load_static_config  # noqa: E402
from intelligence.units import mrp_discount  # noqa: E402
from scanner import extract, location  # noqa: E402
from scanner.browser import BrowserSession  # noqa: E402

ROWS = 'div[role=button][aria-label*="₹"]'
DEAL_CARDS = "button:has(s) [role=link][aria-label^='Open on ']"


def main() -> int:
    ensure_dirs()
    try:
        ip = httpx.get("https://ipinfo.io/json", timeout=10).json()
        print("runner network:", {k: ip.get(k) for k in ("country", "region", "org")})
    except Exception as e:  # noqa: BLE001
        print("runner network: unknown", e)
    cfg = load_static_config()
    loc = cfg["locations"][0]
    scfg = dict(cfg["scanner"], browser_channel=None, start_minimized=False)
    result = {"location_ok": False, "deal_cards": 0, "category_rows": 0}
    t0 = time.time()
    with BrowserSession(loc["id"], scfg) as s:
        chk = location.ensure(s, loc)
        result["location_ok"] = chk.ok
        print("location verified:", chk.ok, "| problems:", len(chk.problems))  # no address: CI logs can be public
        if chk.ok:
            p = s.goto("/deals", settle_ms=3000)
            try:
                p.wait_for_selector(DEAL_CARDS, timeout=25000)
                cards = extract.deal_cards(p)
                result["deal_cards"] = len(cards)
                print("deal cards:", len(cards), [(c["name"][:30], c["platform"], c["price"], c["mrp"]) for c in cards[:3]])
            except Exception as e:  # noqa: BLE001
                print("deal cards: none rendered:", str(e)[:200], "| summary:", extract.site_summary(p))
            p = s.goto("/c/milk?sort=discount_high_low", settle_ms=2500)
            try:
                p.wait_for_selector(ROWS, timeout=25000)
                rows = extract.category_rows(p)
                result["category_rows"] = len(rows)
                best = sorted(rows, key=lambda r: -(mrp_discount(r.get("mrp"), r.get("price")) or 0))[:3]
                print("milk rows:", len(rows), [(r["name"][:30], r["platform"], r["price"], r["mrp"]) for r in best])
                print("site summary:", extract.site_summary(p))
            except Exception as e:  # noqa: BLE001
                print("milk rows: none rendered:", str(e)[:200], "| summary:", extract.site_summary(p))
        s.screenshot(EVIDENCE_DIR / "gh_probe.png")
    result["seconds"] = round(time.time() - t0)
    print("RESULT", json.dumps(result))
    return 0 if result["location_ok"] and (result["deal_cards"] or result["category_rows"]) else 1


if __name__ == "__main__":
    sys.exit(main())
