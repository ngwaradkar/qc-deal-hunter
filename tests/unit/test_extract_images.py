"""Product pictures from saved QuickCompare DOM (category rows and product page)."""
from pathlib import Path

import pytest

from scanner import extract

FIX = Path(__file__).parent.parent / "fixtures"


@pytest.fixture(scope="module")
def page():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="msedge", headless=True)
        except Exception:  # noqa: BLE001
            try:
                browser = p.chromium.launch(headless=True)
            except Exception as e:  # noqa: BLE001
                pytest.skip(f"no browser available: {e}")
        pg = browser.new_page()
        pg.route("**/*", lambda r: r.abort())   # offline: never fetch the images themselves
        yield pg
        browser.close()


def test_category_row_images(page):
    page.set_content(FIX.joinpath("category_rows_mouse.html").read_text(encoding="utf-8"))
    rows = extract.category_rows(page)
    assert rows
    first = [r for r in rows if r["name"] and "Toad 101" in r["name"]]
    assert first and first[0]["image_url"].startswith("https://rukminim1.flixcart.com/image/300/300/")
    for r in rows:
        assert r["image_url"] is None or "/platforms/" not in r["image_url"]


def test_product_page_gallery_image(page):
    page.set_content(FIX.joinpath("product_page_gallery.html").read_text(encoding="utf-8"))
    pp = extract.product_page(page)
    assert pp["image_url"] == "https://img.fkcdn.com/image/xif0q/vegetable/o/7/e/-resized-original-imahmy4vdaq26g8u.png"
