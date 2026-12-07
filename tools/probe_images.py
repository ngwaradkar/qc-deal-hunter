"""One-off: find where QuickCompare puts product pictures on category rows and
product pages (rendered DOM only). Prints element attributes and saves trimmed
HTML fragments for regression tests. No location data is printed."""
import json, sys
sys.path.insert(0, ".")
from config import load_static_config
from scanner.browser import BrowserSession
from scanner import location

IMGS = r"""(sel) => [...document.querySelectorAll(sel)].slice(0, 40).map(im => ({
  alt: im.alt, src: (im.getAttribute('src') || '').slice(0, 140), srcset: (im.getAttribute('srcset') || '').slice(0, 140),
  data_src: (im.getAttribute('data-src') || '').slice(0, 140), current: (im.currentSrc || '').slice(0, 140),
  width: im.getAttribute('width'), loading: im.getAttribute('loading'), cls: (im.className || '').toString().slice(0, 60),
  w: im.getBoundingClientRect().width, h: im.getBoundingClientRect().height }))"""

cfg = load_static_config(); loc = next(l for l in cfg["locations"] if l.get("enabled"))
with BrowserSession(loc["id"], cfg["scanner"]) as s:
    print("verified:", location.ensure(s, loc).ok)
    p = s.goto("/search-results?q=mouse", settle_ms=2500)
    p.wait_for_selector('div[role=button][aria-label*="₹"]', timeout=20000)
    p.wait_for_timeout(1500)
    print("== category page images")
    for x in p.evaluate(IMGS, "img"):
        print(json.dumps(x, ensure_ascii=False))
    frag = p.evaluate("""() => { const r = document.querySelector('div[role=button][aria-label*="₹"]');
        let n = r.parentElement.parentElement; for (let i = 0; i < 3 && n.parentElement; i++) n = n.parentElement;
        return n.outerHTML; }""")
    open("data/probe_category_fragment.html", "w", encoding="utf-8").write(frag)
    print("category fragment chars:", len(frag))
    p = s.goto(sys.argv[1] if len(sys.argv) > 1 else "/p/potato-280-320g-VEGHCM6M8MFYPVHK", settle_ms=2500)
    p.wait_for_selector('button[aria-label^="Open in "]', timeout=20000)
    p.wait_for_timeout(1500)
    print("== product page", p.url.split("?")[0])
    print("h1:", p.evaluate("[...document.querySelectorAll('h1')].map(h => h.textContent.trim())"))
    for x in p.evaluate(IMGS, "img"):
        print(json.dumps(x, ensure_ascii=False))
    print("og:", p.evaluate("(document.querySelector('meta[property=\"og:image\"]') || {}).content || null"))
    html = p.evaluate("document.querySelector('main') ? document.querySelector('main').outerHTML : document.body.outerHTML")
    open("data/probe_product_fragment.html", "w", encoding="utf-8").write(html)
    print("product fragment chars:", len(html))
