"""Reopening a category list to click a listing: QuickCompare lists change between
loads, so a listing seen earlier may be absent; the lookup must stop once the list
ends and count the miss instead of scrolling empty space."""
import copy

import config
from database.db import Database
from scanner.scan import LocationScanner


class _Page:
    def __init__(self, rounds):
        self.rounds = rounds      # per scroll round: (found, header names visible)
        self.i = 0
        self.wheels = 0
        self.clicked = False

    def wait_for_selector(self, *a, **k):
        pass

    def wait_for_url(self, *a, **k):
        pass

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, js, arg=None):
        if arg is None:  # the click
            self.clicked = True
            return None
        found, heads = self.rounds[min(self.i, len(self.rounds) - 1)]
        return {"found": found, "heads": heads}

    @property
    def mouse(self):
        page = self

        class _M:
            def wheel(self, dx, dy):
                page.wheels += 1
                page.i += 1
        return _M()


class _Session:
    def __init__(self, page):
        self.page = page

    def goto(self, path, settle_ms=0):
        return self.page

    def throttle(self):
        pass


def _scanner(tmp_path):
    cfg = copy.deepcopy(config.load_static_config())
    db = Database(tmp_path / "t.sqlite3")
    sc = LocationScanner(db, cfg, {"id": "l", "enabled": True}, "test")
    sc.scan_id = db.start_scan("l", "test")
    return sc


def test_lookup_stops_when_list_ends_and_counts_miss(tmp_path):
    sc = _scanner(tmp_path)
    page = _Page([(False, ["a", "b"]), (False, ["b", "c"]), (False, ["c"]), (False, ["c"])])
    assert sc.open_group(_Session(page), {"path": "/c/x", "name": "x"}, {"brand": "B", "name": "gone"}) is False
    assert page.wheels <= 4 and not page.clicked
    assert sc.cov["not_found"] == 1


def test_lookup_clicks_when_found(tmp_path):
    sc = _scanner(tmp_path)
    page = _Page([(False, ["a"]), (True, ["a", "b"])])
    assert sc.open_group(_Session(page), {"path": "/c/x", "name": "x"}, {"brand": "B", "name": "b"}) is True
    assert page.clicked and sc.cov["not_found"] == 0


# ---------------------------------------------------------------- stale product links
class _Loc:
    def __init__(self, n):
        self.n = n

    def or_(self, other):
        return self

    @property
    def first(self):
        return self

    def wait_for(self, timeout=0):
        pass

    def count(self):
        return self.n


class _ProductPage:
    def __init__(self, buttons):
        self.buttons = buttons

    def locator(self, sel):
        return _Loc(self.buttons)

    def get_by_text(self, pattern):
        return _Loc(0 if self.buttons else 1)


def test_unavailable_product_page_stops_at_once():
    import pytest

    from scanner.scan import GONE_TEXT, ProductUnavailable, wait_product_page
    wait_product_page(_ProductPage(buttons=3))
    with pytest.raises(ProductUnavailable):
        wait_product_page(_ProductPage(buttons=0))
    assert GONE_TEXT.search("We couldn't find this product near you")
    assert GONE_TEXT.search("We couldn’t find this product near you")


def test_stale_link_falls_back_to_name_search_before_the_list(tmp_path):
    from scanner.scan import ProductUnavailable
    sc = _scanner(tmp_path)
    sc.db.set_product_path("k1", "/p/old-link")
    calls = []

    class _S(_Session):
        def goto(self, path, settle_ms=0):
            calls.append(path)
            return self.page

    def read(s, origin, cat):
        if calls[-1] == "/p/old-link":
            raise ProductUnavailable("gone")
    sc.read_product_page = read
    page = _Page([(True, ["B|Sweet Potato"])])
    page.url = "https://quickcompare.in/p/new-link"
    r = {"listing_key": "k1", "brand": "B", "name": "Sweet Potato"}
    assert sc.verify_listing(_S(page), {"path": "/c/potato", "name": "potato"}, r) is True
    assert calls[0] == "/p/old-link" and calls[1].startswith("/search-results?q=B+Sweet+Potato")
    assert "/c/potato" not in calls and sc.cov["not_found"] == 0
    assert sc.db.get_product_path("k1") == "/p/new-link"      # the working link is kept
