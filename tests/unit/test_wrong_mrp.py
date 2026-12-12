"""A wrong MRP on one app (too low, too high or missing) is replaced by the MRP
other apps agree on for the same product, so a real discount is not missed and
a fake one is not believed."""
import copy
from datetime import datetime, timezone

import config
from intelligence import detector
from intelligence.history import HistoryStats
from intelligence.units import reference_mrp


def test_reference_mrp_rules():
    assert reference_mrp(49.0, [110.0, 110.0], 1.6) == (110.0, "low")
    assert reference_mrp(400.0, [110.0, 112.0], 1.6) == (111.0, "high")
    assert reference_mrp(None, [110.0, 110.0, 108.0], 1.6) == (110.0, "missing")
    assert reference_mrp(100.0, [110.0, 110.0], 1.6) == (100.0, None)        # within normal variation
    assert reference_mrp(49.0, [110.0], 1.6) == (49.0, None)                 # one other app: can't tell who is wrong
    assert reference_mrp(49.0, [110.0, 200.0], 1.6) == (49.0, None)          # other apps disagree
    assert reference_mrp(None, [], 1.6) == (None, None)


def _cfg():
    cfg = copy.deepcopy(config.load_static_config())
    cfg["paused"] = False
    cfg["alerts"]["require_history"] = False   # isolates the MRP rule from the drop-proof rule
    return cfg


def _choc(mrp, price, platform="zepto"):
    return {"platform": platform, "name": "Dairy Milk Chocolate Bar", "brand": "Cadbury", "mrp": mrp, "price": price,
            "in_stock": True, "pack_raw": "110 g", "card_pack_raw": "110 g",
            "url": "https://quickcompare.in/p/dairy-milk-110-g", "observed_at": datetime.now(timezone.utc).isoformat(),
            "offer_text": "", "verified_product_page": True, "name_verified": True, "category": "chocolate"}


PEERS = [_choc(110.0, 105.0, "blinkit"), _choc(110.0, 104.0, "bigbasket")]


def _eval(c, peers=PEERS):
    cfg = _cfg()
    return detector.evaluate(c, HistoryStats(sufficient=False, note="not enough history"), peers, cfg,
                             config.enabled_platforms(cfg) | {"zepto"}, datetime.now(timezone.utc), True)


def test_too_low_mrp_is_replaced_and_the_real_discount_counts():
    d = _eval(_choc(49.0, 30.0))                    # listed 39% off; really 73% off ₹110
    assert d.status == "confirmed" and round(d.discount_pct) == 73
    assert d.metrics["mrp_used"] == 110.0 and d.metrics["mrp_listed"] == 49.0 and d.metrics["mrp_note"] == "low"


def test_too_high_mrp_is_replaced_instead_of_rejected_when_apps_agree():
    d = _eval(_choc(400.0, 104.0))                  # listed 74% off; really ~5% off
    assert d.status == "below_threshold" and d.metrics["mrp_note"] == "high"


def test_inflated_mrp_with_one_other_app_is_still_rejected():
    d = _eval(_choc(400.0, 30.0), peers=PEERS[:1])
    assert d.status == "rejected" and any("inflated" in r for r in d.reasons)


def test_alert_shows_the_mrp_used_and_what_the_app_listed():
    from notifications.formatting import deal_message
    c = _choc(49.0, 30.0)
    d = _eval(c)
    text, _, _ = deal_message(c, d, HistoryStats(sufficient=False), PEERS, {"label": "L"}, "new deal")
    assert "MRP ₹110" in text and "Zepto lists ₹49" in text


def test_category_rows_use_the_mrp_other_apps_agree_on():
    from scanner.scan import correct_row_mrps
    rows = [{"brand": "Cadbury", "name": "Dairy Milk", "pack_raw": "110 g", "platform": "zepto", "mrp": 49.0, "price": 30.0},
            {"brand": "Cadbury", "name": "Dairy Milk", "pack_raw": "110 g", "platform": "blinkit", "mrp": 110.0, "price": 105.0},
            {"brand": "Cadbury", "name": "Dairy Milk", "pack_raw": "110 g", "platform": "bigbasket", "mrp": 110.0, "price": 104.0},
            {"brand": "Cadbury", "name": "Dairy Milk", "pack_raw": "55 g", "platform": "zepto", "mrp": 49.0, "price": 45.0}]
    correct_row_mrps(rows, 1.6)
    assert rows[0]["mrp_ref"] == 110.0                 # judged as 73% off, so it gets opened
    assert "mrp_ref" not in rows[1] and "mrp_ref" not in rows[3]   # other pack size: not compared
