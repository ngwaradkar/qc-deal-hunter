"""Scan flow on Catch-A-Price: lists -> own history and rules -> product page -> alert.
The browser is replaced; page reading is covered by test_catchaprice.py."""
import copy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import config
from database.db import Database, iso
from intelligence import detector
from notifications.formatting import deal_message
from scanner import browser, cap_scan
from scanner import catchaprice as cap
from scanner.browser import BrowserSession, SiteBlocked
from scanner.cap_scan import CatchaScanner
from scanner.location import LocationCheck
from sites import CATCHAPRICE, QUICKCOMPARE, SITES, site_for

LOC = {"id": "a", "label": "A"}
BLINKIT = ("blinkit", "https://blinkit.com/prn/farm-basmati-rice/prid/7")
ZEPTO = ("zepto", "https://www.zepto.com/pn/farm-basmati-rice-long/pvid/z7")
KEY = "cap:blinkit:7"


def _card(price, mrp, shop=BLINKIT, name="Farm Basmati Rice"):
    return {"brand": "Farm", "name": name, "pack": "1 kg", "image": None,
            "offers": [{"shop": shop[0], "url": shop[1], "amounts": [f"₹ {price}", f"₹ {mrp}"], "delivery": "9 mins"}]}


class Notifier:
    def __init__(self):
        self.sent = []

    def send_deal(self, c, d, h, peers, loc, reason, alert_id=None):
        self.sent.append((c, d, reason))
        return SimpleNamespace(status="sent", message_id=len(self.sent), error=None, kind="text")


class Session:
    """Stands in for the browser: lists and product pages come from the test."""
    def __init__(self):
        self.page = SimpleNamespace(url="", evaluate=lambda js: None, wait_for_url=lambda pattern: None)
        self.deadline, self.refused = None, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def screenshot(self, path):
        pass

    def throttle(self):
        pass


@pytest.fixture
def world(tmp_path, monkeypatch):
    cfg = copy.deepcopy(config.load_static_config())
    cfg.update(paused=False, source="catchaprice")
    for t in cfg["deal_types"]:
        t.pop("enough_off", None)      # the drop rule is tested here; test_genuine_deals.py covers big discounts
    cfg["alerts"]["alert_without_history"] = False      # tests below set it on where they need it
    cfg["catchaprice"]["lists"] = [{"name": "atta, rice, dal", "category": "Atta, Rice & Dal", "loads": 1}]
    w = SimpleNamespace(db=Database(tmp_path / "t.sqlite3"), cfg=cfg, notifier=Notifier(), lists=[], page=None, opened=[])

    class Scanner(CatchaScanner):
        def _session(self, deadline):
            return Session()

        def _ensure_location(self, s):
            return LocationCheck(ok=True)

        _verify_location = _ensure_location

        def _read_list(self, s, path, loads):
            cards = w.lists.pop(0) if w.lists else []
            if isinstance(cards, Exception):
                raise cards
            return [o for c in cards for o in cap.parse_card(c)]

        def _find_card(self, s, c, path, loads):
            return SimpleNamespace(locator=lambda q: SimpleNamespace(first=SimpleNamespace(click=lambda: None)))

        def _read_offer(self, s, c):
            w.opened.append(c["product_key"])
            s.page.url = "https://catchaprice.com/grocery/product/55"
            return next((o for o in cap.parse_card(w.page) if o["product_key"] == c["product_key"]), None)

    monkeypatch.setattr(cap, "open_page", lambda s, path, settle_ms=0: s.page)

    def scan(cards, page=None, loc=LOC):
        w.lists, w.page = ([cards] if cards is not None else []), page or (cards or [None])[0]
        return Scanner(w.db, w.cfg, loc, "schedule", w.notifier).run()
    w.scan, w.Scanner = scan, Scanner
    return w


def _history(w, key=KEY, platform="blinkit", price=200, n=3, loc="a"):
    """n earlier sightings, 10 h apart."""
    for i in range(n, 0, -1):
        sid = w.db.start_scan(loc, "schedule")
        w.db.add_observation(sid, loc, {
            "product_key": key, "name": "Farm basmati rice", "platform": platform, "mrp": 400, "price": price,
            "source": "category", "observed_at": iso(datetime.now(timezone.utc) - timedelta(hours=10 * i))})


def test_real_drop_is_checked_on_its_page_and_alerted_once(world):
    _history(world)
    out = world.scan([_card(100, 400)])
    assert out.status == "ok" and len(world.notifier.sent) == 1 and world.opened == [KEY]
    c, d, _ = world.notifier.sent[0]
    assert d.status == "confirmed" and d.metrics["history_status"] == "genuine_drop"
    _, buttons, _ = deal_message(c, d, SimpleNamespace(usual=200, lowest=200), [], LOC, "new deal")
    assert buttons == [("🛍 View deal on Blinkit", BLINKIT[1]),
                       ("🔍 Compare on Catch-A-Price", "https://catchaprice.com/grocery/product/55")]
    world.scan([_card(100, 400)])
    assert len(world.notifier.sent) == 1


def test_without_history_nothing_is_opened_or_alerted(world):
    out = world.scan([_card(100, 400)])
    assert out.status == "ok" and len(out.promising) == 1 and not world.opened and not world.notifier.sent
    assert world.db.latest_observation("a", "blinkit", KEY)["url"] is None      # no made-up product link


def test_far_cheaper_than_another_shop_is_checked_and_alerted_without_history(world):
    card = _card(100, 400)
    card["offers"] += _card(350, 400, ZEPTO)["offers"]
    world.scan([card])
    (c, d, _), = world.notifier.sent
    assert c["platform"] == "blinkit" and d.metrics["history_status"] == "cheaper_elsewhere" and world.opened == [KEY]


def test_usual_price_is_not_a_deal(world):
    _history(world, price=100)
    out = world.scan([_card(100, 400)])
    assert not out.confirmed and not world.opened and not world.notifier.sent


@pytest.mark.parametrize("page", [_card(150, 400), _card(100, 500), _card(100, 400, ZEPTO)])
def test_page_that_disagrees_with_the_list_stops_the_alert(world, page):
    _history(world)
    out = world.scan([_card(100, 400)], page=page)
    assert world.opened and not world.notifier.sent and not out.confirmed


def _page_without_mrp(price=100):
    page = _card(price, 400)
    page["offers"][0]["amounts"].pop()
    return page


def test_page_that_shows_no_mrp_confirms_the_price_and_the_alert_says_so(world):
    # Some product pages show the shop's price without its MRP; that is missing, not different.
    _history(world)
    world.scan([_card(100, 400)], page=_page_without_mrp())
    (c, d, _), = world.notifier.sent
    assert d.status == "confirmed" and c["mrp"] == 400
    text, _, _ = deal_message(c, d, SimpleNamespace(usual=200, lowest=200), [], LOC, "new deal")
    assert "MRP ₹400, not shown on the product page" in text


def test_page_without_mrp_but_another_price_stops_the_alert(world):
    _history(world)
    world.scan([_card(100, 400)], page=_page_without_mrp(150))
    assert world.opened and not world.notifier.sent


def test_product_checks_are_capped(world):
    world.cfg["catchaprice"]["max_product_checks"] = 1
    shops = [("blinkit", f"https://blinkit.com/prn/farm-basmati-rice/prid/{i}") for i in (7, 8)]
    for i in (7, 8):
        _history(world, key=f"cap:blinkit:{i}")
    world.scan([_card(100, 400, s) for s in shops])
    assert len(world.opened) == 1 and world.db.last_scans(1, "a")[0]["deferred"] == 1


def test_shop_that_disappears_is_not_recorded_as_out_of_stock(world):
    _history(world)
    world.scan([_card(100, 400)])
    other = _card(300, 400, ("blinkit", "https://blinkit.com/prn/farm-basmati-rice/prid/99"))
    world.scan([other])
    st = world.db.get_alert_state(f"{KEY}|blinkit|a")
    assert st["state"] == "active" and st["unseen_count"] == 1


def test_scan_leaves_the_other_sites_deals_alone(world):
    world.db.upsert_alert_state("abc|zepto|a", state="active", unseen_count=0)
    for _ in range(3):
        world.scan([_card(300, 400)])
    st = world.db.get_alert_state("abc|zepto|a")
    assert (st["state"], st["unseen_count"]) == ("active", 0)


def test_dislike_covers_the_product_at_every_shop_but_not_other_models(world):
    _history(world)
    world.scan([_card(100, 400)])
    world.db.record_feedback(1, -1)
    s = world.Scanner(world.db, world.cfg, LOC, "schedule")
    same_page = {"product_key": "cap:zepto:z7", "price": 90, "brand": "Farm", "name": "Farm basmati rice long grain old",
                 "qc_path": "/grocery/product/55"}
    assert s._muted(same_page)
    assert s._muted({**same_page, "name": "Farm basmati rice", "qc_path": "/grocery/product/99"})
    assert not s._muted({**same_page, "qc_path": "/grocery/product/99"})
    world.db.set_product_path("cap:x:425", "/grocery/product/60")
    aid = world.db.create_alert("f", "k", "new deal", None, product_key="cap:x:425", brand="boAt", name="Rockerz 425", price=1)
    world.db.record_feedback(aid, -1)
    assert not s._muted({**same_page, "brand": "boAt", "name": "Rockerz 650", "qc_path": "/grocery/product/60"})


def test_three_empty_lists_fail_the_scan(world):
    world.cfg["catchaprice"]["lists"] *= 4
    out = world.scan(None)
    assert out.status == "failed" and "may have changed" in out.error


def test_one_unreadable_list_does_not_end_the_scan(world, monkeypatch):
    """A list that fails can leave the browser on an error page, where no place can be read."""
    world.cfg["catchaprice"]["lists"] *= 2
    _history(world)
    on_error_page = []
    read = world.Scanner._read_list

    def flaky(self, s, path, loads):
        on_error_page[:] = [True] if not on_error_page and world.lists else []
        return read(self, s, path, loads)
    monkeypatch.setattr(world.Scanner, "_read_list", flaky)
    monkeypatch.setattr(world.Scanner, "_verify_location", lambda self, s: LocationCheck(ok=not on_error_page))
    monkeypatch.setattr(cap, "open_page", lambda s, path, settle_ms=0: s.page)
    world.lists, world.page = [RuntimeError("net::ERR_CERT_AUTHORITY_INVALID"), [_card(100, 400)]], _card(100, 400)
    out = world.Scanner(world.db, world.cfg, LOC, "schedule", world.notifier).run()
    assert out.status == "partial" and len(world.notifier.sent) == 1


def test_error_page_has_no_place_instead_of_crashing():
    def denied(js):
        assert "try" in js      # reading storage on a browser error page throws
        return None
    assert not cap.verify_place(SimpleNamespace(evaluate=denied), LOC_FULL).ok


LOC_FULL = {"expected_pincode": "1", "expected_lat": 1.0, "expected_lon": 2.0}


def test_refusal_while_reading_is_blocked_not_zero_deals(world):
    world.lists = [SiteBlocked("HTTP 429")]
    out = world.Scanner(world.db, world.cfg, LOC, "schedule", world.notifier).run()
    assert out.status == "blocked" and world.db.last_scans(1, "a")[0]["status"] == "blocked"


def test_excluded_and_unchecked_offers_are_not_stored(world):
    dmart = _card(100, 400, ("dmart", "https://www.dmart.in/product/farm-basmati-rice?selectedProd=5"))
    wrong = _card(100, 400, ("blinkit", "https://blinkit.com/prn/plastic-water-bottle/prid/9"))
    out = world.scan([dmart, wrong])
    assert out.status == "ok" and world.db.last_scans(1, "a")[0]["observations"] == 0


def test_data_refusals_stop_the_scan():
    page = SimpleNamespace(evaluate=lambda js: "")
    cap.stop_if_refused(page, [])
    with pytest.raises(SiteBlocked):
        cap.stop_if_refused(page, [429])
    with pytest.raises(SiteBlocked):
        cap.stop_if_refused(SimpleNamespace(evaluate=lambda js: "Verify you are human"), [])


# ------------------------------------------------------------------ lists that take turns, another pack's prices
def _names(w, loc=LOC):
    return [e["name"] for e in w.Scanner(w.db, w.cfg, loc, "schedule")._todays_lists()]


def test_lists_take_turns_within_the_load_budget(world):
    turn = [{"name": n, "search": n, "loads": 1, "turns": True} for n in ("onion", "curd", "bread")]
    world.cfg["catchaprice"].update(lists=[{"name": "dal", "search": "dal", "loads": 2}, *turn], max_list_loads=4)
    seen = []
    for _ in range(3):
        names = _names(world)
        assert names[0] == "dal" and len(names) == 3
        seen.append(names[1:])
        world.scan([_card(300, 400)])
    assert seen == [["onion", "curd"], ["onion", "bread"], ["onion", "curd"]]     # longest unread first, then as listed
    assert _names(world, {"id": "b", "label": "B"}) == ["dal", "onion", "curd"]        # each location has its own turns


def test_deal_is_not_called_ended_while_its_list_waits_for_its_turn(world):
    _history(world)
    world.scan([_card(100, 400)])
    state = lambda: world.db.get_alert_state(f"{KEY}|blinkit|a")["state"]       # noqa: E731
    mine = world.cfg["catchaprice"]["lists"][0]
    mine["turns"] = True
    other = {"name": "curd", "search": "curd", "loads": 96}
    world.cfg["catchaprice"]["lists"] = [other, mine]
    for _ in range(3):
        world.scan([_card(300, 400, ZEPTO)])
    assert state() == "active"
    world.cfg["catchaprice"]["lists"] = [mine]
    for _ in range(2):
        world.scan([_card(300, 400, ZEPTO)])
    assert state() == "ended"


def test_prices_of_another_pack_under_the_same_number_prove_nothing(world):
    """A perfume listed at MRP 799 for 639 became one at MRP 249 for 192: not a 70% price drop."""
    _history(world, price=300)          # seen with MRP 400
    world.scan([_card(75, 150)])
    assert not world.notifier.sent
    world.scan([_card(75, 390)])        # about the same MRP: a real drop
    assert len(world.notifier.sent) == 1


def test_loose_produce_keeps_its_history_when_the_mrp_moves(world):
    _history(world, price=60)
    onion = _card(20, 100, ("blinkit", "https://blinkit.com/prn/onion/prid/7"), name="Onion")
    world.cfg["catchaprice"]["lists"][0]["name"] = "fruits, vegetables"
    world.scan([onion])
    assert len(world.notifier.sent) == 1


# ------------------------------------------------------------------ settings, browser, rules
def test_shipped_settings_alert_only_proven_drops():
    a = config.load_static_config()["alerts"]
    assert a["require_history"] and not a["alert_without_history"]


def test_groceries_are_read_checked_and_alerted_before_everything_else():
    lists = config.load_static_config()["catchaprice"]["lists"]      # deals are checked and sent in this order
    every_scan = [i for i, e in enumerate(lists) if not e.get("turns")]
    gadgets = [i for i, e in enumerate(lists) if "(electronics)" in e["name"]]
    everyday = [i for i, e in enumerate(lists) if e["name"] in ("onion", "tomato", "curd", "toor dal", "bread", "rice")]
    assert len(everyday) == 6 and max(every_scan) < min(everyday) and max(everyday) < min(gadgets)
    assert not any(lists[i].get("category") == "Electronics & Electricals" for i in every_scan)


def test_configured_lists_stay_within_the_load_budget():
    c = config.load_static_config()["catchaprice"]
    every_scan = sum(e["loads"] for e in c["lists"] if not e.get("turns"))
    turns = sum(e["loads"] for e in c["lists"] if e.get("turns"))
    assert c["max_list_loads"] <= 96
    assert turns <= 2 * (c["max_list_loads"] - every_scan)      # each list comes up at least every second scan
    assert len({e["name"] for e in c["lists"]}) == len(c["lists"])      # turns are counted by name
    assert c["min_interval_seconds"] >= 5 and c["max_product_checks"] <= 25


def test_unknown_source_is_an_error():
    assert site_for({}) is QUICKCOMPARE and site_for({"source": "catchaprice"}) is CATCHAPRICE
    with pytest.raises(KeyError):
        site_for({"source": "typo"})


def test_only_the_active_site_may_be_opened():
    assert CATCHAPRICE.owns("catchaprice.com") and CATCHAPRICE.owns("api.catchaprice.com")
    for host in ("notcatchaprice.com", "catchaprice.com.evil.in", "blinkit.com", None, ""):
        assert not CATCHAPRICE.owns(host)
    assert len({s.profile_suffix for s in SITES.values()}) == len(SITES)


@pytest.mark.parametrize("status", [403, 429])
def test_refused_page_is_not_retried(monkeypatch, status):
    asked = []
    monkeypatch.setattr(browser.robots, "check", lambda path, base: asked.append(base) or True)
    s = BrowserSession("l", {"retries": 3, "min_navigation_interval_seconds": 0}, site=CATCHAPRICE)
    calls = []
    s.page = SimpleNamespace(goto=lambda url, wait_until: calls.append(url) or SimpleNamespace(status=status),
                             evaluate=lambda js: {})
    with pytest.raises(SiteBlocked, match="Catch-A-Price"):
        s.goto("/grocery")
    assert calls == ["https://catchaprice.com/grocery"] and asked == ["https://catchaprice.com"]


def test_alert_link_must_belong_to_a_known_site():
    cfg = copy.deepcopy(config.load_static_config())
    c = {"platform": "blinkit", "name": "Rice", "mrp": 400, "price": 100, "in_stock": True, "pack_raw": "1 kg",
         "observed_at": iso(), "verified_product_page": True, "name_verified": True}
    from intelligence.history import HistoryStats

    def reasons(url):
        return detector.evaluate({**c, "url": url}, HistoryStats(), [], cfg, {"blinkit"}, datetime.now(timezone.utc),
                                 True).reasons
    assert "no valid product link" in reasons("https://evil.example/grocery/product/1") + reasons(None)
    assert "no valid product link" not in reasons("https://catchaprice.com/grocery/product/1")


def test_each_site_has_its_own_block_pause(monkeypatch, tmp_path):
    from scanner.scan import ScanOutcome
    from scheduler import runner
    monkeypatch.setattr(runner, "DB_PATH", tmp_path / "r.sqlite3")
    monkeypatch.setattr(runner, "load_secrets", lambda: config.Secrets(None, None, frozenset()))
    app = runner.App(mode="ci")
    cfg = copy.deepcopy(config.load_static_config())
    cfg.update(paused=False, source="quickcompare", locations=[{**LOC, "enabled": True}])
    app.cfg = lambda: cfg
    used = []

    def fake(name, status):
        return type(name, (), {"__init__": lambda self, *a, **k: used.append(name),
                               "run": lambda self: ScanOutcome(1, "a", status)})
    monkeypatch.setattr(runner, "LocationScanner", fake("qc", "blocked"))
    monkeypatch.setattr(runner, "CatchaScanner", fake("cap", "ok"))
    app.run_scans("schedule")
    assert "QuickCompare refused" in app.block_status_text() and app.run_scans("schedule") == []
    cfg["source"] = "catchaprice"
    assert app.block_status_text() == ""
    assert [o.status for o in app.run_scans("schedule")] == ["ok"] and used == ["qc", "cap"]
    cfg["source"] = "quickcompare"
    assert "QuickCompare refused" in app.block_status_text()        # still paused for the blocked site


# ------------------------------------------------------------------ alerts before there is price history
def test_new_product_is_alerted_as_unproven_when_allowed(world):
    world.cfg["alerts"]["alert_without_history"] = True
    world.scan([_card(100, 400)])
    (c, d, reason), = world.notifier.sent
    assert d.metrics["history_status"] == "insufficient" and world.opened
    text, _, _ = deal_message(c, d, SimpleNamespace(usual=None, lowest=None), [], LOC, reason)
    assert "not confirmed as a real drop" in text


def test_known_usual_price_is_still_not_a_deal_when_unproven_ones_are_allowed(world):
    world.cfg["alerts"]["alert_without_history"] = True
    _history(world, price=100)
    world.scan([_card(100, 400)])
    assert not world.notifier.sent


def test_discount_that_rests_on_other_shops_mrp_needs_history(world):
    world.cfg["alerts"]["alert_without_history"] = True
    world.scan([{**_card(100, 110), "offers": [
        {"shop": s, "url": u, "amounts": [f"₹ {p}", f"₹ {m}"], "delivery": None} for s, u, p, m in (
            (*BLINKIT, 100, 110), (*ZEPTO, 390, 400),
            ("bigbasket", "https://www.bigbasket.com/pd/9/farm-basmati-rice-1-kg", 390, 400))]}])
    assert not world.notifier.sent


def test_already_alerted_deal_does_not_use_up_page_checks(world):
    world.cfg["alerts"]["alert_without_history"] = True
    world.scan([_card(100, 400)])
    world.opened.clear()
    out = world.scan([_card(100, 400)])
    assert not world.opened and len(world.notifier.sent) == 1 and len(out.confirmed) == 1
    assert world.db.get_alert_state(f"{KEY}|blinkit|a")["state"] == "active"
