"""Genuine deals only: every product type needs evidence that the price is below
normal (our 30-day history, else QuickCompare's price table). Permanent MRP
markdowns are never alerted. Discount levels are unchanged."""
import copy
from datetime import datetime, timezone

import config
from intelligence import detector
from intelligence.deal_types import load_types, required_drop
from intelligence.history import HistoryStats


def _cfg(require=True, big=False):
    """`big`: with the shipped rule that food from 60% off needs no drop."""
    cfg = copy.deepcopy(config.load_static_config())
    for t in cfg["deal_types"] if not big else ():
        t.pop("enough_off", None)
    cfg["paused"] = False
    cfg.setdefault("alerts", {})["require_history"] = require
    cfg["alerts"]["alert_without_history"] = False
    return cfg


def test_required_drop_per_type():
    on, off = _cfg(True), _cfg(False)
    assert {t.id: required_drop(t, on) for t in load_types(on)} == {
        "phone": 25, "appliance": 25, "power_bank": 25, "accessory": 25, "audio": 30, "staple": 25, "packaged": 25, "fresh": 30, "other": 30,
        "electronics": 30, "baby_wipes": 25, "personal_care": 25, "shampoo": 25}
    assert {t.id: required_drop(t, off) for t in load_types(off)} == {
        "phone": None, "appliance": None, "power_bank": None, "accessory": None, "audio": 30, "staple": None, "packaged": None, "fresh": 30, "other": 30,
        "electronics": 30, "baby_wipes": None, "personal_care": None, "shampoo": None}


def _staple(price=40.0, site=None):
    return {"platform": "bigbasket", "name": "Singara Flour", "brand": "bb Royal", "mrp": 180.0, "price": price,
            "in_stock": True, "pack_raw": "500 g", "card_pack_raw": "500 g",
            "url": "https://quickcompare.in/p/singara-flour-500-g-1",
            "observed_at": datetime.now(timezone.utc).isoformat(), "offer_text": "", "verified_product_page": True,
            "name_verified": True, "category": "Atta", "site_history": site}


def _hist(usual=None, price=40.0):
    if usual is None:
        return HistoryStats(sufficient=False, note="not enough history")
    pct = (price - usual) / usual * 100
    return HistoryStats(count=6, usual=usual, lowest=usual, change_vs_usual=price - usual, change_vs_usual_pct=pct,
                        sufficient=True, note="30-day median")


def _eval(c, h, require=True, big=False):
    cfg = _cfg(require, big)
    return detector.evaluate(c, h, [], cfg, config.enabled_platforms(cfg) | {"bigbasket"},
                             datetime.now(timezone.utc), True)


def test_usual_price_staple_is_not_alerted():
    assert _eval(_staple(), _hist(usual=40.0)).status == "rejected"


def test_staple_drop_in_own_history_is_confirmed():
    d = _eval(_staple(price=40.0), _hist(usual=60.0, price=40.0))     # 33% below usual
    assert d.status == "confirmed" and d.metrics["history_status"] == "genuine_drop"


def test_staple_without_history_confirmed_by_site_table():
    big = _eval(_staple(site={"max": 58.0, "max_date": "Dec 9", "min": 40.0}), _hist())   # 31% below the high
    assert big.status == "confirmed" and big.metrics["history_status"] == "site_drop"
    small = _eval(_staple(site={"max": 44.0, "max_date": "Dec 9", "min": 40.0}), _hist())
    assert small.status != "confirmed"


def test_staple_without_any_history_is_promising():
    assert _eval(_staple(), _hist()).status == "promising"


def test_own_history_beats_site_table():
    d = _eval(_staple(site={"max": 80.0, "max_date": "Dec 9", "min": 40.0}), _hist(usual=40.0))
    assert d.status == "rejected"


def test_require_history_off_keeps_mrp_only():
    assert _eval(_staple(), _hist(), require=False).status == "confirmed"


def test_product_page_price_table_is_read_for_every_type_needing_a_drop(tmp_path):
    from database.db import Database
    from scanner.scan import LocationScanner
    on = LocationScanner(Database(tmp_path / "a.sqlite3"), _cfg(True), {"id": "l", "label": "L"}, "test")
    off = LocationScanner(Database(tmp_path / "b.sqlite3"), _cfg(False), {"id": "l", "label": "L"}, "test")
    assert on._needs_drop_evidence("bb Royal Singara Flour", "Atta")
    assert on._needs_drop_evidence("Lay's Classic Chips", "chips")
    assert not off._needs_drop_evidence("bb Royal Singara Flour", "Atta")
    assert off._needs_drop_evidence("Wireless Mouse", "mouse")      # electronics always need a drop


# ------------------------------------------------------------------ far cheaper than other shops
def _serum(price=250.0, mrp=1250.0, name="Hydro Boost Serum 30 ml"):
    return {**_staple(price), "name": name, "brand": "Neutrogena", "mrp": mrp, "category": "face serum",
            "pack_raw": "30 ml", "card_pack_raw": None}


def _shop(price, mrp=1250.0, platform="blinkit", name="Hydro Boost Serum 30 ml"):
    return {"platform": platform, "name": name, "price": price, "mrp": mrp, "in_stock": True}


def _versus(peers, c=None, h=None, on=True):
    cfg = _cfg()
    cfg["alerts"]["cheaper_than_other_shops_proves"] = on
    return detector.evaluate(c or _serum(), h or _hist(), peers, cfg, config.enabled_platforms(cfg) | {"bigbasket"},
                             datetime.now(timezone.utc), True)


def test_far_cheaper_than_every_other_shop_is_proof():
    d = _versus([_shop(988.0), _shop(1250.0, None, "zepto")])      # no MRP shown: sold at MRP
    assert d.status == "confirmed" and d.metrics["history_status"] == "cheaper_elsewhere"
    assert d.metrics["below_other_shops_pct"] == 74.7
    # also when this shop always sells it that cheap
    assert _versus([_shop(988.0)], h=_hist(usual=250.0, price=250.0)).status == "confirmed"
    assert _versus([_shop(988.0)], on=False).status == "promising"


def test_other_shops_do_not_prove_a_deal_unless_the_product_is_surely_the_same():
    assert _versus([]).status == "promising"
    assert _versus([_shop(988.0, 1999.0)]).status == "promising"                                  # another MRP
    assert _versus([_shop(988.0, name="Hydro Boost Plus Serum 30 ml")]).status == "promising"     # another variant
    assert _versus([_shop(300.0)]).status == "promising"                                          # not far enough
    assert _versus([_shop(988.0), _shop(260.0, 1999.0, "zepto")]).status == "promising"           # a shop is as cheap


def test_other_shops_do_not_lower_the_discount_level_or_judge_fresh_produce():
    assert _versus([_shop(988.0)], c=_serum(price=760.0)).status == "below_threshold"
    tomato = {**_staple(20.0), "name": "Tomato", "brand": None, "mrp": 100.0, "category": "vegetables"}
    assert _versus([_shop(80.0, 100.0, name="Tomato")], c=tomato).status == "promising"


def test_alert_says_it_is_cheaper_than_other_shops():
    from notifications.formatting import deal_message
    peers = [_shop(988.0)]
    text, _, _ = deal_message(_serum(), _versus(peers), _hist(), peers, {"label": "A"}, "new deal")
    first, second = text.splitlines()[:2]
    assert first == "<b>Neutrogena Hydro Boost Serum 30 ml</b> · 30 ml" and "80% off" in second
    assert "75% below the cheapest other shop" in text and "₹738 cheaper than Blinkit" in text
    assert "not confirmed" not in text


# ------------------------------------------------------------------ very big discounts on food need no drop
def _onion(price, name="Onion", mrp=100.0):
    return {**_staple(price), "name": name, "brand": None, "mrp": mrp, "category": "onion"}


def test_food_from_60_percent_off_is_alerted_at_its_normal_price_and_says_so():
    from types import SimpleNamespace
    from notifications.formatting import deal_message
    for h, words in ((_hist(usual=40.0), "About its usual price"), (_hist(), "not confirmed as a real drop")):
        d = _eval(_onion(40.0), h, big=True)
        assert d.status == "confirmed" and d.metrics["enough_off"] == 60
        assert words in deal_message(_onion(40.0), d, h, [], {"label": "A"}, "new deal")[0]
    assert _eval(_onion(41.0), _hist(usual=41.0, price=41.0), big=True).status == "rejected"      # 59% off still needs a drop


def test_big_discount_is_no_deal_while_dearer_than_usual_or_than_another_shop():
    assert _eval(_onion(40.0), _hist(usual=30.0), big=True).status == "rejected"
    cfg = _cfg(big=True)
    peer = {"platform": "zepto", "name": "Onion", "price": 30.0, "mrp": 100.0, "in_stock": True}
    d = detector.evaluate(_onion(40.0), _hist(usual=40.0), [peer], cfg, config.enabled_platforms(cfg) | {"bigbasket"},
                          datetime.now(timezone.utc), True)
    assert d.status == "rejected"


def test_only_food_and_household_skip_the_proof():
    assert {t.id: t.enough_off for t in load_types(_cfg(big=True)) if t.enough_off} == {"staple": 60, "packaged": 60, "fresh": 60}
    assert _eval({**_onion(4.0, "Capsicum umbrella"), "category": "capsicum"}, _hist(usual=4.0, price=4.0), big=True).status == "rejected"
