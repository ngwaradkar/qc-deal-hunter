"""One-off: how does QuickCompare's 'Open in X' button open the shop link
(window.open vs link target)? Read-only; the shop page itself is never loaded."""
import sys, json; sys.path.insert(0, ".")
from config import load_static_config
from scanner.browser import BrowserSession
from scanner import location
cfg = load_static_config(); loc = cfg["locations"][0]
SPY = """(() => { window.__opens = []; const o = window.open;
  window.open = function(...a){ window.__opens.push(a.map(String)); return o.apply(this, a); }; })();"""
with BrowserSession(loc["id"], cfg["scanner"]) as s:
    s.ctx.add_init_script(SPY)
    print("verified:", location.ensure(s, loc).ok)
    p = s.goto("/p/singara-flour-500-g-40053891", settle_ms=2500)
    p.wait_for_selector('button[aria-label^="Open in "]', timeout=20000)
    info = p.evaluate("""() => { const b = document.querySelector('button[aria-label^="Open in "]');
        const a = b.closest('a'); return {label: b.getAttribute('aria-label'), inAnchor: !!a, target: a && a.target, href: a && a.href}; }""")
    print("button:", info)
    before = len(s.ctx.pages)
    s.outbound.clear()
    p.locator('button[aria-label^="Open in "]').first.click()
    p.wait_for_timeout(4000)
    print("window.open calls:", json.dumps(p.evaluate("window.__opens")))
    print("pages before/after:", before, len(s.ctx.pages), [x.url[:80] for x in s.ctx.pages])
    print("navigations seen by router:", s.outbound)
