"""One-off feasibility probe: drive the real site like a user and save the
JSON responses the site's own scripts receive. Not used at runtime."""
import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent.parent / "data" / "probe"
OUT.mkdir(parents=True, exist_ok=True)
PROFILE = Path(__file__).resolve().parent.parent / "data" / "profiles" / "probe"

captured: list[dict] = []


def on_response(resp):
    if "api.quickcompare.in" not in resp.url:
        return
    try:
        body = resp.json()
    except Exception:
        body = None
    captured.append({"url": resp.url, "status": resp.status, "body": body})


def main(query: str, pick_index: int, paths: list[str]):
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE), headless=False, channel="msedge", args=["--start-minimized"], viewport={"width": 1100, "height": 900},
            locale="en-IN", timezone_id="Asia/Kolkata",
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.on("response", on_response)
        page.goto("https://quickcompare.in/", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        okay = page.get_by_role("button", name="Okay")
        if okay.count():
            okay.first.click()
        page.locator("header button").first.click()
        box = page.get_by_placeholder("Search area, street or landmark")
        box.fill(query)
        page.wait_for_timeout(3000)
        items = page.locator("[role=dialog] li")
        print("suggestions:", [items.nth(i).inner_text().replace("\n", " | ") for i in range(items.count())])
        items.nth(pick_index).locator("button").first.click()
        page.wait_for_timeout(4000)
        print("geolocation:", page.evaluate("localStorage.getItem('geolocation')"))
        for path in paths:
            page.goto("https://quickcompare.in" + path, wait_until="domcontentloaded")
            page.wait_for_timeout(6000)
            page.screenshot(path=str(OUT / ((path.strip("/").replace("/", "_") or "home") + ".png")))
            (OUT / ((path.strip("/").replace("/", "_") or "home") + ".txt")).write_text(
                page.inner_text("body"), encoding="utf-8")
            time.sleep(2)
        ctx.close()
    (OUT / "responses.json").write_text(json.dumps(captured, indent=1, ensure_ascii=False), encoding="utf-8")
    for c in captured:
        print(c["status"], c["url"][:160], len(json.dumps(c["body"])) if c["body"] is not None else None)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), sys.argv[3:])
