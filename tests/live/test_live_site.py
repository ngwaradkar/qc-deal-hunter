"""Live integration test against quickcompare.in. Opens a minimised Edge
window using the first configured location's profile (locations.json). Run explicitly:

    .venv\\Scripts\\python.exe -m pytest tests/live -m live -s
"""
import pytest

from config import load_static_config
from intelligence.units import mrp_discount
from scanner import extract, location
from scanner.browser import BrowserSession

pytestmark = pytest.mark.live
LOC = load_static_config()["locations"][0]
SCFG = load_static_config()["scanner"]


@pytest.fixture(scope="module")
def session():
    with BrowserSession(LOC["id"], SCFG) as s:
        yield s


def test_location_verified(session):
    chk = location.ensure(session, LOC)
    assert chk.ok, chk.problems
    assert chk.address == LOC["expected_formatted_address"]


def test_deals_page_parses(session):
    page = session.goto("/deals", settle_ms=3000)
    page.wait_for_selector("button:has(s) [role=link][aria-label^='Open on ']", timeout=25000)
    cards = extract.deal_cards(page)
    assert len(cards) >= 5
    for c in cards:
        assert c["platform"] is not None, c
        assert c["price"] and c["price"] > 0
        if c["mrp"]:
            assert c["mrp"] >= c["price"]
            assert mrp_discount(c["mrp"], c["price"]) is not None
    assert location.verify(page, LOC).ok


def test_category_rows_parse(session):
    page = session.goto("/c/milk?sort=discount_high_low", settle_ms=2000)
    page.wait_for_selector('div[role=button][aria-label*="₹"]', timeout=25000)
    rows = extract.category_rows(page)
    assert len(rows) >= 5
    assert all(r["platform_text"] and r["price"] for r in rows)
    assert any(r["platform"] in ("zepto", "blinkit", "instamart", "bigbasket", "flipkart_minutes") for r in rows)
    apps = extract.apps_status(page)
    assert apps, "APPS sidebar not parsed"
    assert "Checked" in (extract.site_summary(page) or "")
