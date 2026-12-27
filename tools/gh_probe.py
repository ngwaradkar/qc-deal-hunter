"""Feasibility probe for a Linux CI runner (GitHub Actions): can Catch-A-Price be read
here at all? Same honest browser setup as on Windows (visible browser, under a virtual
display; no stealth). Read-only: the home page and one category page, no secrets. The site
lists nothing without a delivery place, so a public landmark is used, never a real address.
Exit code 0 only if priced products were read."""
import json
import sys
import time

sys.path.insert(0, ".")
import httpx  # noqa: E402

from config import EVIDENCE_DIR, ensure_dirs, load_static_config  # noqa: E402
from scanner import catchaprice as cap  # noqa: E402
from scanner.browser import BrowserSession, SiteBlocked  # noqa: E402
from sites import CATCHAPRICE  # noqa: E402

LANDMARK = {"search_query": "Connaught Place, New Delhi", "expected_pincode": "110001",
            "expected_lat": 28.6315, "expected_lon": 77.2167}


def main() -> int:
    ensure_dirs()
    try:
        ip = httpx.get("https://ipinfo.io/json", timeout=10).json()
        print("runner network:", {k: ip.get(k) for k in ("country", "org")})
    except Exception as e:  # noqa: BLE001
        print("runner network: unknown", type(e).__name__)
    cfg = load_static_config()
    entry = cfg["catchaprice"]["lists"][0]
    scfg = dict(cfg["scanner"], browser_channel=None, start_minimized=False)
    result = {"page_opened": False, "place_set": False, "blocked": None, "cards": 0, "offers": 0}
    t0 = time.time()
    with BrowserSession("gh_probe", scfg, site=CATCHAPRICE) as s:
        try:
            chk = cap.ensure_place(s, LANDMARK)
            result.update(page_opened=True, place_set=chk.lat is not None, place_problems=chk.problems)
            page = cap.open_page(s, cap.list_path(entry))
            for _ in range(25):
                cap.stop_if_refused(page, s.refused)
                if page.locator(cap.CARD).count():
                    page.wait_for_timeout(1500)
                    break
                page.wait_for_timeout(1000)
            raws = page.evaluate(cap.CARDS_JS)
            offers = [o for r in raws for o in cap.parse_card(r)]
            result.update(cards=len(raws), offers=len(offers), shops=sorted({o["platform"] for o in offers}))
            print("sample:", [(o["name"][:30], o["platform"], o["price"], o["mrp"]) for o in offers[:3]])
        except SiteBlocked as e:
            result["blocked"] = str(e)[:300]
        except Exception as e:  # noqa: BLE001 - the result line must always be printed
            result["error"] = str(e).splitlines()[0][:200]
        if s.page is not None:
            s.screenshot(EVIDENCE_DIR / "gh_probe.png")
    result["seconds"] = round(time.time() - t0)
    print("RESULT", json.dumps(result))
    return 0 if result["offers"] else 1


if __name__ == "__main__":
    sys.exit(main())
