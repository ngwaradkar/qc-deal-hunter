import json
from playwright.sync_api import sync_playwright
ROWS = 'div[role=button][aria-label*="₹"]'
with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context("data/profiles/probe", headless=False, channel="msedge", args=["--start-minimized"], viewport={"width":1280,"height":900}, locale="en-IN", timezone_id="Asia/Kolkata")
    page = ctx.pages[0]
    page.goto("https://quickcompare.in/c/milk"); page.wait_for_timeout(6000)
    print("loc:", json.loads(page.evaluate("localStorage.getItem('geolocation')"))["formatted_address"])
    print("header loc btn:", page.locator("header button").first.evaluate("e=>[e.title,e.getAttribute(\"aria-label\"),e.outerHTML.slice(0,300)]"))
    print("rows before sort", page.locator(ROWS).count())
    page.get_by_text("Discount: High to Low", exact=True).first.click(); page.wait_for_timeout(4000)
    print("url after sort:", page.url, "rows", page.locator(ROWS).count())
    for i in range(5):
        page.mouse.wheel(0, 6000); page.wait_for_timeout(2000)
        print(" scroll", i, page.locator(ROWS).count())
    labels = page.locator(ROWS).evaluate_all("els=>els.slice(0,6).map(e=>e.getAttribute('aria-label'))")
    print(labels)
    # deals
    page.goto("https://quickcompare.in/deals"); page.wait_for_timeout(6000)
    cards = 'main button:has(s)'
    print("deal cards", page.locator(cards).count())
    for i in range(4):
        page.mouse.wheel(0, 8000); page.wait_for_timeout(2500)
        print(" scroll", i, page.locator(cards).count())
    print("deal filter imgs:", page.locator("main button img").evaluate_all("els=>[...new Set(els.map(e=>e.alt))].slice(0,15)"))
    # home trending
    page.goto("https://quickcompare.in/"); page.wait_for_timeout(5000)
    page.get_by_role("button", name="Curd").first.click(); page.wait_for_timeout(4000)
    print("trending Curd ->", page.url)
    ctx.close()
