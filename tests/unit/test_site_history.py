"""QuickCompare's own Price History table (per app: lowest and highest price in
the window, with dates) as evidence of a genuine drop when our history is short."""
import copy
from datetime import datetime, timezone

import config
from intelligence import detector
from intelligence.history import HistoryStats
from scanner import extract

# Rows as read from the live table (cells: text with newlines joined by ' | ', logo alts).
ROWS = [
    [{"text": "Platform", "imgs": []}, {"text": "Min Price", "imgs": []}, {"text": "Max Price", "imgs": []}],
    [{"text": "", "imgs": ["BigBasket"]}, {"text": "🎉 ₹15.5 | Dec 8", "imgs": []}, {"text": "₹31 | Dec 8", "imgs": []}],
    [{"text": "", "imgs": ["Minutes"]}, {"text": "₹30 | Dec 9", "imgs": []}, {"text": "₹31 | Dec 8", "imgs": []}],
    [{"text": "", "imgs": ["Now"]}, {"text": "₹30 | Dec 9", "imgs": []}, {"text": "₹1,030 | Dec 9", "imgs": []}],
    [{"text": "", "imgs": ["Swiggy"]}, {"text": "₹29 | Dec 8", "imgs": []}, {"text": "₹31 | Dec 9", "imgs": []}],
    [{"text": "", "imgs": ["Unknown app"]}, {"text": "₹1 | Dec 8", "imgs": []}, {"text": "₹2 | Dec 8", "imgs": []}],
    [{"text": "", "imgs": ["Zepto"]}, {"text": "garbled", "imgs": []}, {"text": "₹31 | Dec 9", "imgs": []}],
]


def test_parse_price_history_table():
    h = extract.parse_price_history(ROWS)
    assert h["bigbasket"] == {"min": 15.5, "min_date": "Dec 8", "max": 31.0, "max_date": "Dec 8"}
    assert h["flipkart_minutes"]["max"] == 31.0
    assert h["amazon_now"]["max"] == 1030.0          # "Now" is Amazon Now's logo; thousands separator
    assert h["instamart"]["min"] == 29.0             # "Swiggy" is Instamart
    assert "zepto" not in h                          # unreadable row is left out, not guessed
    assert len(h) == 4
    assert extract.parse_price_history(None) == {} and extract.parse_price_history([]) == {}


def _cfg():
    cfg = copy.deepcopy(config.load_static_config())
    cfg["alerts"]["alert_without_history"] = False   # the proof rule itself is tested here
    for t in cfg["deal_types"]:
        t.pop("enough_off", None)      # the drop rule is tested here; test_genuine_deals.py covers big discounts
    return cfg


def _cand(name, price, mrp, site=None, platform="instamart"):
    return {"platform": platform, "name": name, "brand": None, "mrp": mrp, "price": price, "in_stock": True,
            "pack_raw": "1 pc", "url": "https://quickcompare.in/p/x", "observed_at": datetime.now(timezone.utc).isoformat(),
            "offer_text": "", "verified_product_page": True, "name_verified": True, "category": "Price drops",
            "site_history": site}


def _eval(c):
    cfg = _cfg()
    return detector.evaluate(c, HistoryStats(sufficient=False, note="not enough history"), [], cfg,
                             config.enabled_platforms(cfg) | {"instamart"}, datetime.now(timezone.utc), True)


def test_site_history_confirms_genuine_drop_for_fresh_produce():
    d = _eval(_cand("Organic Certified Cabbage", 9, 40, {"min": 9, "min_date": "Dec 8", "max": 35, "max_date": "Dec 6"}))
    assert d.status == "confirmed", d.reasons
    assert d.metrics["history_status"] == "site_drop" and round(d.metrics["drop_vs_usual_pct"]) == 74
    assert d.metrics["site_high"] == 35 and d.metrics["site_high_date"] == "Dec 6"


def test_site_history_without_a_higher_price_still_needs_history():
    d = _eval(_cand("Organic Certified Cabbage", 9, 40, {"min": 9, "min_date": "Dec 8", "max": 9, "max_date": "Dec 8"}))
    assert d.status == "promising"


def test_site_history_drop_too_small_is_rejected():
    d = _eval(_cand("Organic Certified Cabbage", 9, 40, {"min": 9, "min_date": "Dec 8", "max": 11, "max_date": "Dec 6"}))
    assert d.status == "rejected" and "7-day high" in d.reasons[0]


def test_no_site_history_keeps_previous_behaviour():
    assert _eval(_cand("Organic Certified Cabbage", 9, 40)).status == "promising"


def test_alert_text_mentions_quickcompare_history():
    from notifications.formatting import deal_message
    c = _cand("Organic Certified Cabbage", 9, 40, {"min": 9, "min_date": "Dec 8", "max": 35, "max_date": "Dec 6"})
    d = _eval(c)
    text, _, _ = deal_message(c, d, HistoryStats(sufficient=False), [], {"label": "L"}, "new deal")
    assert "was ₹35 on Dec 6" in text


def test_deals_cards_waiting_for_history_are_opened(monkeypatch, tmp_path):
    """Fresh-produce and gadget cards used to be deferred until our own history
    existed, which a card alone can never build; their product page now decides."""
    from database.db import Database
    from scanner.scan import LocationScanner
    cfg = _cfg()
    db = Database(tmp_path / "t.sqlite3")
    sc = LocationScanner(db, cfg, {"id": "l", "enabled": True}, "test")
    sc.scan_id = db.start_scan("l", "test")
    sc._check_location = lambda s: None
    cards = [{"card_idx": 0, "platform": "instamart", "name": "Organic Certified Cabbage", "mrp": 40.0, "price": 9.0,
              "pack_raw": "1 pc", "image_url": None, "site_badge": "Lowest ever · 1 pc"},
             {"card_idx": 1, "platform": "zepto", "name": "Toor Dal", "mrp": 300.0, "price": 120.0,
              "pack_raw": "1 kg", "image_url": None, "site_badge": "Lowest ever · 1 kg"}]
    monkeypatch.setattr(extract, "deal_cards", lambda page: [dict(c) for c in cards])
    opened = []

    class _Loc:
        def click(self):
            pass

    class _Page:
        url = "https://quickcompare.in/deals"

        def wait_for_selector(self, *a, **k):
            pass

        def wait_for_url(self, *a, **k):
            pass

        def locator(self, sel):
            return _Loc()

    class _S:
        page = _Page()

        def goto(self, path, settle_ms=0):
            return self.page

        def throttle(self):
            pass

        def check_deadline(self):
            pass

    sc.read_product_page = lambda s, origin, cat: opened.append(origin["name"])
    sc.scan_deals(_S())
    assert sorted(opened) == ["Organic Certified Cabbage", "Toor Dal"]
    assert sc.cov["deferred"] == 0
