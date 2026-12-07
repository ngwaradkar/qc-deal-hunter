"""One-off: which search terms surface >=60% MRP discounts at the first configured location? Read-only, throttled."""
import sys, time; sys.path.insert(0, ".")
from urllib.parse import quote_plus
from config import load_static_config
from scanner.browser import BrowserSession
from scanner import location, extract
from intelligence.units import mrp_discount
cfg = load_static_config(); loc = cfg["locations"][0]
terms = sys.argv[1:]
ROWS = "div[role=button][aria-label*='₹']"
with BrowserSession(loc["id"], cfg["scanner"]) as s:
    print("verified:", location.ensure(s, loc).ok, flush=True)
    for t in terms:
        t0 = time.time()
        p = s.goto(f"/search-results?q={quote_plus(t)}&sort=discount_high_low", settle_ms=2000)
        try:
            p.wait_for_selector(ROWS, timeout=20000)
        except Exception:
            print(f"[{t}] no rows; summary={extract.site_summary(p)}", flush=True); continue
        seen = {}
        for _ in range(3):
            for r in extract.category_rows(p):
                seen.setdefault((r.get("brand"), r["name"], r.get("platform"), r.get("pack_raw")), r)
            p.mouse.wheel(0, 2200); p.wait_for_timeout(1300)
        rows = sorted(seen.values(), key=lambda r: -(mrp_discount(r.get("mrp"), r.get("price")) or 0))
        top = [(round(mrp_discount(r.get('mrp'), r.get('price')) or 0), r['platform'], (r.get('brand') or '')[:12], r['name'][:34], r.get('pack_raw'), r.get('price'), r.get('mrp'), r.get('in_stock')) for r in rows[:4]]
        print(f"[{t}] rows={len(seen)} {time.time()-t0:.0f}s summary={extract.site_summary(p)}", flush=True)
        for x in top: print("    ", x, flush=True)
    print("still verified:", location.verify(s.page, loc).ok)
