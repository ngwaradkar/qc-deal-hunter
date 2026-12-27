"""Genuine deals only: every product type needs evidence that the price is below
normal (our 30-day history, else QuickCompare's price table). Permanent MRP
markdowns are never alerted. Discount levels are unchanged."""
import copy
from datetime import datetime, timezone

import config
from intelligence import detector
from intelligence.deal_types import load_types, required_drop
from intelligence.history import HistoryStats


def _cfg(require=True):
    cfg = copy.deepcopy(config.load_static_config())
    cfg["paused"] = False
    cfg.setdefault("alerts", {})["require_history"] = require
    cfg["alerts"]["alert_without_history"] = False
    return cfg


def test_required_drop_per_type():
    on, off = _cfg(True), _cfg(False)
    assert {t.id: required_drop(t, on) for t in load_types(on)} == {
        "phone": 25, "appliance": 25, "power_bank": 25, "accessory": 25, "audio": 30, "staple": 25, "packaged": 25, "fresh": 30, "other": 30}
    assert {t.id: required_drop(t, off) for t in load_types(off)} == {
        "phone": None, "appliance": None, "power_bank": None, "accessory": None, "audio": 30, "staple": None, "packaged": None, "fresh": 30, "other": 30}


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


def _eval(c, h, require=True):
    cfg = _cfg(require)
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
