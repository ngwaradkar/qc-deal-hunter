import re
from playwright.sync_api import sync_playwright
ROWS = 'div[role=button][aria-label*="₹"]'
with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context("data/profiles/probe", headless=False, channel="msedge", args=["--start-minimized"], viewport={"width":1280,"height":900}, locale="en-IN", timezone_id="Asia/Kolkata")
    def guard(route):
        r = route.request
        host = re.sub(r"^https?://([^/]+).*", r"\1", r.url)
        try:
            top = r.frame.parent_frame is None
        except Exception:
            top = True
        if r.is_navigation_request() and top and not host.endswith("quickcompare.in"):
            print("ABORT outbound", r.url[:120]); return route.abort()
        return route.continue_()
    ctx.route("**/*", guard)
    page = ctx.pages[0]
    page.goto("https://quickcompare.in/search-results?q=Curd&sort=discount_high_low"); page.wait_for_timeout(7000)
    print("url", page.url, "rows", page.locator(ROWS).count())
    print(page.locator(ROWS).evaluate_all("els=>els.slice(0,5).map(e=>e.getAttribute('aria-label'))"))
    # group structure: rows' container's parent
    info = page.locator(ROWS).first.evaluate("""e=>{let g=e.parentElement.parentElement; return {groupText:g.innerText.slice(0,200), groupTag:g.tagName, prev:g.firstElementChild.outerHTML.replace(/ class=\"[^\"]*\"/g,'').slice(0,600), anchors:[...g.querySelectorAll('a')].map(a=>a.href)}}""")
    print(info)
    # sidebar apps
    side = page.get_by_text(re.compile(r"^Apps · \d+/\d+$", re.I)).first
    print("apps heading count", page.get_by_text(re.compile(r"Apps · \d+/\d+", re.I)).count())
    blk = side.evaluate("e=>{let n=e; for(let i=0;i<3;i++) n=n.parentElement; return n.innerText.split(String.fromCharCode(10)).join(' | ').slice(0,700)}")
    print("apps block:", blk)
    # click group name
    name_el = page.locator(ROWS).first.evaluate_handle("e=>e.parentElement.parentElement.firstElementChild")
    name_el.as_element().click(); page.wait_for_timeout(5000)
    print("after name click url:", page.url)
    page.go_back(); page.wait_for_timeout(5000)
    page.locator(ROWS).first.click(); page.wait_for_timeout(5000)
    print("after row click url:", page.url)
    ctx.close()
