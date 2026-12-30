"""Mock-data unit tests: history stats, deal qualification, dedup."""
import copy
from datetime import date, datetime, timedelta, timezone

import pytest

from config import load_static_config
from intelligence import dedup, detector, history

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
ENABLED = {"blinkit", "zepto", "instamart", "bigbasket", "flipkart_minutes"}


@pytest.fixture
def cfg():
    c = copy.deepcopy(load_static_config())
    c["paused"] = False
    for t in c["deal_types"]:
        t.pop("enough_off", None)      # the drop rule is tested here; test_genuine_deals.py covers big discounts
    c["alerts"]["require_history"] = False   # tests below set it on where they need it
    c["alerts"]["alert_without_history"] = False
    return c


def obs(**kw):
    base = {"platform": "zepto", "name": "Singara Flour", "brand": "bb Royal", "mrp": 180.0, "price": 40.0,
            "in_stock": True, "pack_raw": "500 g", "card_pack_raw": "500 g",
            "url": "https://quickcompare.in/p/singara-flour-500-g-40053891", "observed_at": NOW.isoformat(),
            "offer_text": "bb Royal | Singara Flour | 8 min | MRP | ₹180 | ₹40 | 500 g", "verified_product_page": True,
            "name_verified": True}
    base.update(kw)
    return base


def hist_with(prices, hours_apart=6.0):
    prior = [{"price": p, "observed_at": (NOW - timedelta(hours=hours_apart * (len(prices) - i))).isoformat()}
             for i, p in enumerate(prices)]
    return history.compute(prior, 40.0, NOW, 3, 12)


def test_history_insufficient_and_never_fabricated():
    h = history.compute([], 40.0, NOW, 3, 12)
    assert h.count == 0 and h.previous is None and h.usual is None and not h.sufficient
    assert "insufficient" in h.note


def test_history_stats():
    h = hist_with([100, 110, 105, 100])
    assert h.count == 4 and h.previous == 100 and h.lowest == 100 and h.highest == 110
    assert h.median_7d == 102.5 and h.median_30d == 102.5 and h.sufficient
    assert h.change_since_last == -60 and h.change_vs_usual_pct == pytest.approx(-60.98, abs=0.01)


def test_confirmed_deal(cfg):
    d = detector.evaluate(obs(), hist_with([100, 110, 105, 100]), [], cfg, ENABLED, NOW, True)
    assert d.status == "confirmed", d.reasons
    assert d.discount_pct == 77.78 and d.score > 0


def test_discount_computed_not_taken_from_site(cfg):
    # Site badge says 90% but MRP/price give 50% -> below threshold.
    d = detector.evaluate(mouse(mrp=80.0, price=40.0), hist_with([100] * 4), [], cfg, ENABLED, NOW, True)
    assert d.status == "below_threshold" and d.discount_pct == 50.0


def test_alert_now_when_history_insufficient(cfg):
    d = detector.evaluate(obs(), history.compute([], 40.0, NOW, 3, 12), [], cfg, ENABLED, NOW, True)
    assert d.status == "confirmed" and d.metrics["history_status"] == "insufficient"
    assert "insufficient history" in d.reasons[0]


def test_promising_when_history_required_and_insufficient(cfg):
    cfg["alerts"]["require_history"] = True
    d = detector.evaluate(obs(), history.compute([], 40.0, NOW, 3, 12), [], cfg, ENABLED, NOW, True)
    assert d.status == "promising"


def test_usual_price_is_labelled_not_hidden(cfg):
    d = detector.evaluate(obs(), hist_with([40, 41, 40, 40]), [], cfg, ENABLED, NOW, True)
    assert d.status == "confirmed" and d.metrics["history_status"] == "usual_price"


def test_not_genuine_drop_when_history_required(cfg):
    cfg["alerts"]["require_history"] = True
    d = detector.evaluate(obs(), hist_with([40, 41, 40, 40]), [], cfg, ENABLED, NOW, True)
    assert d.status == "rejected" and "below usual" in d.reasons[0]


def test_genuine_drop_labelled(cfg):
    d = detector.evaluate(obs(), hist_with([100] * 4), [], cfg, ENABLED, NOW, True)
    assert d.status == "confirmed" and d.metrics["history_status"] == "genuine_drop"


def test_variable_weight_produce_accepted(cfg):
    d = detector.evaluate(obs(pack_raw="280-320g", card_pack_raw="280-320g"), hist_with([100] * 4), [], cfg,
                          ENABLED, NOW, True)
    assert d.status == "confirmed", d.reasons


@pytest.mark.parametrize("override,needle", [
    ({"in_stock": False}, "out of stock"),
    ({"platform": "dmart"}, "disabled"),
    ({"verified_product_page": False}, "product page"),
    ({"name_verified": False}, "name not verified"),
    ({"card_pack_raw": "1 kg"}, "pack size mismatch"),
    ({"pack_raw": "assorted", "card_pack_raw": None}, "pack size not verifiable"),
    ({"pack_raw": "190-210g", "card_pack_raw": "500 g"}, "pack size mismatch"),
    ({"url": ""}, "link"),
    ({"observed_at": (NOW - timedelta(hours=3)).isoformat()}, "stale"),
    ({"offer_text": "Get it at ₹40 with code SAVE on cart value above ₹499"}, "coupon"),
    ({"name": "Frubon Dahi (BBD:07-12-2026)"}, "near-expiry"),
    ({"name": "Frubon Dahi (BBD:01-12-2026)"}, "past best-before"),
])
def test_rejections(cfg, override, needle):
    d = detector.evaluate(obs(**override), hist_with([100] * 4), [], cfg, ENABLED, NOW, True, today=date(2026, 12, 6))
    assert d.status == "rejected"
    assert any(needle in r for r in d.reasons), d.reasons


def test_location_not_verified_rejects(cfg):
    d = detector.evaluate(obs(), hist_with([100] * 4), [], cfg, ENABLED, NOW, False)
    assert d.status == "rejected" and any("location" in r for r in d.reasons)


@pytest.mark.parametrize("mrp,price", [(0, 10), (None, 10), (100, 0), (100, None)])
def test_invalid_prices(cfg, mrp, price):
    d = detector.evaluate(obs(mrp=mrp, price=price), hist_with([100] * 4), [], cfg, ENABLED, NOW, True)
    assert d.status == "rejected" and "invalid" in d.reasons[0]


def test_inflated_mrp_rejected(cfg):
    peers = [{"platform": "blinkit", "mrp": 60.0, "price": 55.0, "in_stock": True},
             {"platform": "bigbasket", "mrp": 60.0, "price": 58.0, "in_stock": True}]
    d = detector.evaluate(obs(), hist_with([100] * 4), peers, cfg, ENABLED, NOW, True)
    # two other apps agree on ₹60: the inflated MRP is replaced, and the real discount is too small
    assert d.status != "confirmed" and d.metrics["mrp_note"] == "high" and d.metrics["mrp_used"] == 60.0


def test_cross_platform_advantage(cfg):
    peers = [{"platform": "blinkit", "mrp": 180.0, "price": 120.0, "in_stock": True}]
    d = detector.evaluate(obs(), hist_with([100] * 4), peers, cfg, ENABLED, NOW, True)
    assert d.status == "confirmed" and d.metrics["best_other_price"] == 120.0
    assert d.metrics["cross_platform_advantage_pct"] == pytest.approx(66.67, abs=0.01)


def test_threshold_configurable(cfg):
    # /threshold moves the "other" type only; staples keep their own level.
    cfg["threshold_percent"] = 80
    d = detector.evaluate(mouse(mrp=100.0, price=22.0), hist_with([100] * 4), [], cfg, ENABLED, NOW, True)
    assert d.status == "below_threshold"
    assert detector.evaluate(obs(), hist_with([100] * 4), [], cfg, ENABLED, NOW, True).status == "confirmed"


# ------------------------------------------------------------------ dedup
def test_fingerprint_and_key():
    assert dedup.fingerprint("k", "zepto", "loc", 40, "500g") == "k|zepto|loc|40.00|500g"
    assert dedup.state_key("k", "zepto", "loc") == "k|zepto|loc"


def test_first_alert(cfg):
    assert dedup.should_alert(None, 40, NOW, cfg) == (True, "new deal")


def test_no_repeat_same_price(cfg):
    st = {"last_alert_at": (NOW - timedelta(hours=5)).isoformat(), "last_alert_price": 40.0, "state": "active"}
    assert dedup.should_alert(st, 40, NOW, cfg)[0] is False


def test_further_drop_respects_cooldown(cfg):
    st = {"last_alert_at": (NOW - timedelta(minutes=30)).isoformat(), "last_alert_price": 40.0, "state": "active"}
    assert dedup.should_alert(st, 30, NOW, cfg) == (False, "further drop within cooldown")
    st["last_alert_at"] = (NOW - timedelta(minutes=61)).isoformat()
    assert dedup.should_alert(st, 30, NOW, cfg) == (True, "further price drop")
    assert dedup.should_alert(st, 39.5, NOW, cfg)[0] is False  # < 3% further drop


def test_back_in_stock_and_deal_back(cfg):
    st = {"last_alert_at": (NOW - timedelta(hours=7)).isoformat(), "last_alert_price": 40.0, "state": "out_of_stock"}
    assert dedup.should_alert(st, 40, NOW, cfg) == (True, "back in stock")
    st["state"] = "ended"
    # A deal that comes back at the same price is not news (review: 37 of 113 alerts) ...
    assert dedup.should_alert(st, 40, NOW, cfg)[0] is False
    st["last_alert_at"] = (NOW - timedelta(hours=1)).isoformat()
    assert dedup.should_alert(st, 40, NOW, cfg)[0] is False
    # ... unless it is cheaper than when we alerted, or a week has passed.
    assert dedup.should_alert(st, 38.5, NOW, cfg) == (True, "deal is back")
    assert dedup.should_alert(st, 39.5, NOW, cfg)[0] is False          # < 3% lower
    st["last_alert_at"] = (NOW - timedelta(days=7)).isoformat()
    assert dedup.should_alert(st, 40, NOW, cfg) == (True, "deal is back")


# ---------------------------------------------------------------- deal types
def mouse(**kw):
    return obs(**{"name": "Wireless Mouse", "brand": None, "pack_raw": "1 pc", "card_pack_raw": "1 pc",
                  "offer_text": "Wireless Mouse | 8 min", **kw})


def onion(**kw):
    return obs(name="Onion", brand=None, mrp=71.0, price=9.0, pack_raw="1 kg", card_pack_raw="1 kg",
               offer_text="Onion | 8 min", **kw)


def test_no_pack_shown_is_a_single_item_for_non_food(cfg):
    # Gadgets often show no pack at all; that is one item, not an unverifiable pack (V3, H-4).
    d = detector.evaluate(mouse(pack_raw=None, card_pack_raw=None, mrp=1999.0, price=99.0),
                          hist_with([500] * 4), [], cfg, ENABLED, NOW, True)
    assert d.status == "confirmed", d.reasons
    assert d.metrics.get("pack") == "not shown (single item)"


def test_no_pack_shown_still_rejected_for_food(cfg):
    d = detector.evaluate(obs(pack_raw=None, card_pack_raw=None), hist_with([100] * 4), [], cfg, ENABLED, NOW, True)
    assert d.status == "rejected" and any("pack size not verifiable" in r for r in d.reasons)


def test_descriptor_pack_accepted_and_mismatch_rejected(cfg):
    ok = detector.evaluate(mouse(pack_raw="1 m", card_pack_raw="1 m", mrp=1999.0, price=99.0),
                           hist_with([500] * 4), [], cfg, ENABLED, NOW, True)
    assert ok.status == "confirmed", ok.reasons
    bad = detector.evaluate(mouse(pack_raw="1 m", card_pack_raw="1.5 m", mrp=1999.0, price=99.0),
                            hist_with([500] * 4), [], cfg, ENABLED, NOW, True)
    assert bad.status == "rejected" and any("pack size mismatch" in r for r in bad.reasons)


def test_staple_confirmed_at_40(cfg):
    c = obs(name="Toned Milk", brand="Amul", mrp=30.0, price=18.0, pack_raw="500 ml", card_pack_raw="500 ml",
            offer_text="Amul | Toned Milk | 8 min")
    d = detector.evaluate(c, history.compute([], 18.0, NOW, 3, 12), [], cfg, ENABLED, NOW, True)
    assert d.status == "confirmed", d.reasons
    assert d.metrics["deal_type"] == "staple" and d.metrics["tier"] == "good"


def test_electronics_need_92(cfg):
    d = detector.evaluate(mouse(mrp=100.0, price=9.0), history.compute([], 9.0, NOW, 3, 12), [], cfg, ENABLED, NOW, True)
    assert d.status == "below_threshold" and d.metrics["deal_type"] == "electronics"


def test_fresh_without_history_is_promising(cfg):
    d = detector.evaluate(onion(), history.compute([], 9.0, NOW, 3, 12), [], cfg, ENABLED, NOW, True)
    assert d.status == "promising" and d.metrics["deal_type"] == "fresh"


def onion_hist(prices):
    prior = [{"price": p, "observed_at": (NOW - timedelta(hours=6.0 * (len(prices) - i))).isoformat()}
             for i, p in enumerate(prices)]
    return history.compute(prior, 9.0, NOW, 3, 12)


def test_fresh_needs_30pct_below_usual(cfg):
    assert detector.evaluate(onion(), onion_hist([10, 10, 11, 10]), [], cfg, ENABLED, NOW, True).status == "rejected"
    d = detector.evaluate(onion(), onion_hist([20, 20, 22, 20]), [], cfg, ENABLED, NOW, True)
    assert d.status == "confirmed", d.reasons
    assert d.metrics["tier"] == "steal"


def test_score_matches_deal_score(cfg):
    d = detector.evaluate(obs(), hist_with([100, 110, 105, 100]), [], cfg, ENABLED, NOW, True)
    assert d.status == "confirmed"
    assert d.score == d.metrics["score"] and 40 <= d.score <= 100


# ------------------------------------------------- product families (variants)
@pytest.mark.parametrize("a,b", [
    (("Fire Boltt", "Orbix 1.39 TFT BT Calling Smart Watch | Black"), ("Fire Boltt", "Orbix 1.39 TFT BT Calling Smart Watch | Gold Pink")),
    (("Fire Boltt", "Nexus 1.83 TFT BT Calling Smartwatch | Pink"), ("Fire Boltt", "Nexus 1.83 TFT BT Calling Smart Watch | Grey")),
    (("NOICE", "Millet Murukku (Homestyle Recipe No Palm Oil Snacks & Namkeen)"),
     ("NOICE", "Millet Murukku (Homestyle Recipe No Palm Oil Snacks & Namkeen)"))])
def test_same_family(a, b):
    assert dedup.same_family(dedup.family(*a), dedup.family(*b))


@pytest.mark.parametrize("a,b", [
    (("Amul", "Taaza Toned Milk"), ("Amul", "Gold Full Cream Milk")),
    (("Daily Good", "Unpolished Toor Dal"), ("Daily Good", "Raisin Afghan | Kismish")),
    (("Fire Boltt", "Orbix 1.39 TFT BT Calling Smart Watch"), ("boAt", "Airdopes 311 Pro TWS Earbuds"))])
def test_different_family(a, b):
    assert not dedup.same_family(dedup.family(*a), dedup.family(*b))
