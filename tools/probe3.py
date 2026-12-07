import json, re
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context("data/profiles/probe", headless=False, channel="msedge", args=["--start-minimized"], viewport={"width":1280,"height":900}, locale="en-IN", timezone_id="Asia/Kolkata")
    outbound = []
    def guard(route):
        host = re.sub(r"^https?://([^/]+).*", r"\1", route.request.url)
        if route.request.is_navigation_request() and not host.endswith("quickcompare.in"):
            outbound.append(route.request.url); return route.abort()
        return route.continue_()
    ctx.route("**/*", guard)
    page = ctx.pages[0]
    page.goto("https://quickcompare.in/deals"); page.wait_for_timeout(7000)
    sel = 'button:has(s)'
    print("cards", page.locator(sel).count())
    seen = {}
    for i in range(6):
        for t in page.locator(sel).evaluate_all("els=>els.map(e=>e.innerText.split(String.fromCharCode(10)).join(' | '))"):
            seen[t] = 1
        page.mouse.wheel(0, 3000); page.wait_for_timeout(1500)
    print("unique cards", len(seen)); print(list(seen)[:3])
    # open a multi-platform product: click first card that isn't DMart
    c = page.locator(sel).first
    page.goto("https://quickcompare.in/deals"); page.wait_for_timeout(6000)
    page.locator(sel).nth(4).click(); page.wait_for_url("**/p/**", timeout=15000); page.wait_for_timeout(5000)
    print("product url", page.url)
    print("platform cards:", page.locator('button[aria-label^="Open in "]').evaluate_all("els=>els.map(e=>e.getAttribute('aria-label'))"))
    buy = page.get_by_role("button", name=re.compile(r"^Buy on "))
    print("buy buttons", buy.count(), buy.first.inner_text() if buy.count() else None)
    if buy.count():
        try:
            with ctx.expect_page(timeout=8000) as pi:
                buy.first.click()
            pg = pi.value; pg.wait_for_timeout(1500); print("popup url", pg.url); pg.close()
        except Exception as e:
            print("no popup", type(e).__name__)
        page.wait_for_timeout(1500)
    print("outbound captured:", outbound)
    ctx.close()
