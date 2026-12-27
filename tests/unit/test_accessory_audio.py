"""Phone accessories (screen guards, back covers, cables) carry inflated MRPs, so they
need 95% off MRP, like power banks, headphones and earbuds. The latter are judged on our own tracked prices only:
a one-day high in QuickCompare's 7-day table does not prove a drop."""
import copy
from datetime import datetime, timezone

import config
from intelligence import detector
from intelligence.history import HistoryStats


def _cfg():
    cfg = copy.deepcopy(config.load_static_config())
    cfg["alerts"]["alert_without_history"] = False   # the proof rule itself is tested here
    cfg["paused"] = False
    return cfg


def _item(name, mrp, price, category, site=None):
    return {"platform": "zepto", "name": name, "brand": "X", "mrp": mrp, "price": price, "in_stock": True,
            "pack_raw": "1 pc", "card_pack_raw": "1 pc", "url": "https://quickcompare.in/p/x",
            "observed_at": datetime.now(timezone.utc).isoformat(), "offer_text": "", "verified_product_page": True,
            "name_verified": True, "category": category, "site_history": site}


def _hist(usual=None, price=0.0):
    if usual is None:
        return HistoryStats(sufficient=False, note="not enough history")
    return HistoryStats(count=8, usual=usual, lowest=usual, change_vs_usual=price - usual,
                        change_vs_usual_pct=(price - usual) / usual * 100, sufficient=True, note="30-day median")


def _eval(c, h):
    cfg = _cfg()
    return detector.evaluate(c, h, [], cfg, config.enabled_platforms(cfg) | {"zepto"}, datetime.now(timezone.utc), True)


def test_screen_guard_at_90_percent_off_is_not_a_deal():
    d = _eval(_item("Vivo T3X Tempered Glass Screen Protector", 499.0, 49.0, "screen guard",
                    site={"max": 99.0, "max_date": "Dec 9"}), _hist())
    assert d.status == "below_threshold" and d.metrics["deal_type"] == "accessory"


def test_accessory_at_98_percent_off_with_a_drop_is_a_deal():
    d = _eval(_item("Type C Cable 1 m", 999.0, 9.0, "cable", site={"max": 49.0, "max_date": "Dec 9"}), _hist())
    assert d.status == "confirmed"


def test_five_product_types_start_at_95_percent_off():
    for name in ("Type C Cable 1 m", "Hard Mobile Cover for iPhone 16", "Tempered Glass", "TWS Earbuds",
                 "Ambrane Powerbank 10000 mAh"):
        assert _eval(_item(name, 1000.0, 50.0, "x"), _hist(usual=100.0, price=50.0)).status == "confirmed", name
        assert _eval(_item(name, 1000.0, 60.0, "x"), _hist(usual=100.0, price=60.0)).status == "below_threshold", name


def test_headphones_ignore_quickcompare_7_day_high():
    d = _eval(_item("Bash Over The Ear Wireless Bluetooth Headphones", 7999.0, 239.0, "Price drops",
                    site={"max": 935.0, "max_date": "Dec 8"}), _hist())
    assert d.status == "promising" and d.metrics["deal_type"] == "audio"
    assert "own price history" in d.reasons[0]


def test_headphones_confirmed_by_our_own_old_prices():
    d = _eval(_item("Bassheads 900 Pro Wired Headphones", 6990.0, 299.0, "headphones"), _hist(usual=566.0, price=299.0))
    assert d.status == "confirmed" and d.metrics["history_status"] == "genuine_drop"
    stays = _eval(_item("Bassheads 900 Pro Wired Headphones", 13990.0, 549.0, "headphones"), _hist(usual=566.0, price=549.0))
    assert stays.status == "rejected"
