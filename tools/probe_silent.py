"""One-off: confirm the scanner browser stays out of the user's way.
Checks shop-link capture without new tabs, window position, which app has the
foreground, and that virtualised lists still render while off-screen."""
import ctypes, ctypes.wintypes as wt, sys, threading, time
sys.path.insert(0, ".")
from config import load_static_config
from scanner.browser import BrowserSession
from scanner import location, extract

u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
def fg_exe():
    h = u32.GetForegroundWindow(); pid = wt.DWORD(); u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    hp = k32.OpenProcess(0x1000, False, pid.value); buf = ctypes.create_unicode_buffer(512); n = wt.DWORD(512)
    ok = hp and k32.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(n)); hp and k32.CloseHandle(hp)
    return buf.value.rsplit("\\", 1)[-1] if ok else "?"
seen, stop = {}, threading.Event()
def watch():
    while not stop.is_set():
        e = fg_exe(); seen[e] = seen.get(e, 0) + 1; time.sleep(0.25)

cfg = load_static_config(); loc = cfg["locations"][0]
print("foreground before:", fg_exe())
t = threading.Thread(target=watch, daemon=True); t.start()
with BrowserSession(loc["id"], cfg["scanner"]) as s:
    print("verified:", location.ensure(s, loc).ok)
    p = s.goto("/p/singara-flour-500-g-40053891", settle_ms=2500)
    p.wait_for_selector('button[aria-label^="Open in "]', timeout=20000)
    before = len(s.ctx.pages)
    url = s.capture_outbound(lambda: p.locator('button[aria-label^="Open in "]').first.click())
    print("captured:", url, "| pages before/after:", before, len(s.ctx.pages))
    print("window screenX/Y:", p.evaluate("[window.screenX, window.screenY, document.visibilityState]"))
    p = s.goto("/c/milk?sort=discount_high_low", settle_ms=2000)
    p.wait_for_selector('div[role=button][aria-label*="₹"]', timeout=20000)
    rows = {}
    for _ in range(6):
        for r in extract.category_rows(p): rows[(r.get("brand"), r["name"], r.get("platform_text"), r.get("pack_raw"))] = r
        p.mouse.wheel(0, 2200); p.wait_for_timeout(1300)
    print("milk rows after 6 scrolls:", len(rows))
stop.set(); t.join()
print("foreground apps during test (samples):", seen)
