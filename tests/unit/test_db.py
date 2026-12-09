"""Database behaviour with a temporary SQLite file (no network)."""
from database.db import Database


def _obs(**kw):
    base = {"product_key": "k1", "name": "Singara Flour", "platform": "zepto", "price": 40.0, "mrp": 180.0,
            "source": "product_page", "pack_raw": "500 g"}
    base.update(kw)
    return base


def test_history_one_per_scan_with_source_precedence(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    s1 = db.start_scan("loc", "test")
    db.add_observation(s1, "loc", _obs(price=50.0, source="deals_card", observed_at="2026-12-01T00:00:00+00:00"))
    db.add_observation(s1, "loc", _obs(price=45.0, source="product_page", observed_at="2026-12-01T00:00:01+00:00"))
    s2 = db.start_scan("loc", "test")
    db.add_observation(s2, "loc", _obs(price=60.0, source="category", observed_at="2026-12-02T00:00:00+00:00"))
    s3 = db.start_scan("loc", "test")
    db.add_observation(s3, "loc", _obs(price=10.0, observed_at="2026-12-03T00:00:00+00:00"))
    h = db.history("loc", "zepto", "k1", before_scan_id=s3)
    assert [r["price"] for r in h] == [45.0, 60.0]  # current scan excluded; product page beats deals card


def test_locations_are_isolated(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    s = db.start_scan("a", "test")
    db.add_observation(s, "a", _obs())
    s2 = db.start_scan("b", "test")
    assert db.history("b", "zepto", "k1", before_scan_id=s2 + 1) == []


def test_alert_dedup_persistence(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    fp = "k1|zepto|loc|40.00|500g"
    assert not db.alert_already_sent(fp)
    aid = db.create_alert(fp, "k1|zepto|loc", "new deal", None)
    assert db.alert_already_sent(fp)  # pending counts: a crash mid-send never causes a resend
    db.update_alert(aid, status="failed", error="HTTP 400")
    assert not db.alert_already_sent(fp)
    db.upsert_alert_state("k1|zepto|loc", last_alert_price=40.0, state="active", last_alert_at="2026-12-06T00:00:00+00:00")
    db.upsert_alert_state("k1|zepto|loc", state="ended")
    st = db.get_alert_state("k1|zepto|loc")
    assert st["state"] == "ended" and st["last_alert_price"] == 40.0


def test_crashed_scan_is_failed_not_zero_deals(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    sid = db.start_scan("loc", "schedule")
    assert db.mark_stale_running_scans() == 1
    row = db.last_scans(1, "loc")[0]
    assert row["id"] == sid and row["status"] == "failed" and row["error"]
    assert db.latest_ok_scan("loc") is None  # /deals will not present it as a clean scan


def test_overrides(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    db.update_overrides(threshold_percent=80, platforms={"zepto": False})
    db.update_overrides(platforms={"blinkit": False})
    o = db.overrides()
    assert o["threshold_percent"] == 80 and o["platforms"] == {"zepto": False, "blinkit": False}


def _read(db, loc, url, best, status="ok"):
    sid = db.start_scan(loc, "test")
    db.add_scan_category(sid, category="Tea", source="config", url=url, status=status, best_discount=best)
    return sid


def _scanner(db):
    import copy
    from config import load_static_config
    from scanner.scan import LocationScanner
    cfg = copy.deepcopy(load_static_config())
    cfg["paused"] = False
    cfg["scanner"]["cold_category_rescan_hours"] = 3
    return LocationScanner(db, cfg, cfg["locations"][0], "test")


def test_cold_category_skipped_until_rescan_due(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    sc = _scanner(db)
    cat = {"name": "Tea", "source": "config", "path": "/search-results?q=tea"}
    loc = sc.loc["id"]
    assert sc._cold_skip(cat) is None                 # never read: read it
    _read(db, loc, cat["path"], 30.0)
    assert sc._cold_skip(cat) is None                 # one cold read is not enough
    _read(db, loc, cat["path"], 0.0, status="empty")
    assert "cold" in sc._cold_skip(cat)               # two cold reads, last one just now: skip
    _read(db, "other_location", cat["path"], 90.0)
    assert "cold" in sc._cold_skip(cat)               # another location's reads do not count
    _read(db, loc, cat["path"], 45.0)                 # within 10 points of the lowest (staple) level 50%: warm
    assert sc._cold_skip(cat) is None
    with db.conn() as c:                              # cold again, but the last read is 4 h old: due
        _read(db, loc, cat["path"], 10.0)
        _read(db, loc, cat["path"], 10.0)
        c.execute("UPDATE scans SET started_at='2000-01-01T00:00:00+00:00'")
    assert sc._cold_skip(cat) is None


def test_failed_and_skipped_reads_do_not_make_a_category_cold(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    sc = _scanner(db)
    cat = {"name": "Tea", "source": "config", "path": "/search-results?q=tea"}
    _read(db, sc.loc["id"], cat["path"], None, status="failed")
    _read(db, sc.loc["id"], cat["path"], None, status="skipped")
    assert sc._cold_skip(cat) is None


def test_product_path_cache(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    assert db.get_product_path("k1") is None
    db.set_product_path("k1", "/p/a-1")
    db.set_product_path("k1", "/p/a-2")
    assert db.get_product_path("k1") == "/p/a-2"


def test_old_database_gains_best_discount_column(tmp_path):
    import sqlite3
    path = tmp_path / "old.sqlite3"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE scan_categories (scan_id INTEGER NOT NULL, category TEXT NOT NULL, source TEXT, url TEXT,"
              " status TEXT NOT NULL, groups_seen INTEGER DEFAULT 0, rows_seen INTEGER DEFAULT 0, site_summary TEXT, error TEXT)")
    c.commit(); c.close()
    db = Database(path)
    db = Database(path)  # idempotent
    with db.conn() as c:
        assert "best_discount" in {r[1] for r in c.execute("PRAGMA table_info(scan_categories)")}


def test_unknown_reads_never_make_a_category_cold(tmp_path):
    # Reads recorded before best_discount existed (NULL) are unknown, not "nothing found".
    db = Database(tmp_path / "t.sqlite3")
    sc = _scanner(db)
    cat = {"name": "Tea", "source": "config", "path": "/search-results?q=tea"}
    _read(db, sc.loc["id"], cat["path"], None)
    _read(db, sc.loc["id"], cat["path"], None)
    assert sc._cold_skip(cat) is None
    _read(db, sc.loc["id"], cat["path"], 10.0)
    assert sc._cold_skip(cat) is None                 # newest is measured, previous still unknown


def test_cold_skip_uses_lowest_level(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    sc = _scanner(db)
    cat = {"name": "Milk", "source": "config", "path": "/search-results?q=milk"}
    _read(db, sc.loc["id"], cat["path"], 45.0)
    _read(db, sc.loc["id"], cat["path"], 45.0)
    assert sc._cold_skip(cat) is None                 # a 45% staple listing is near the 50% level
    _read(db, sc.loc["id"], cat["path"], 30.0)
    _read(db, sc.loc["id"], cat["path"], 30.0)
    assert "cold" in sc._cold_skip(cat)


def test_listing_candidate_levels(tmp_path):
    sc = _scanner(Database(tmp_path / "t.sqlite3"))
    assert sc._good_level("Toned Milk", "Amul", "Dairy") == 50
    assert sc._good_level("Wireless Mouse", None, "mouse") == 75
    assert sc._good_level("Amaranth Red", None, "Leafy Vegetables") == 65


class _App:
    def __init__(self, db):
        self.db = db

    def cfg(self):
        from config import merged_config
        return merged_config(self.db.overrides())


def test_threshold_command_moves_other_only(tmp_path):
    from notifications.commands import CommandHandler
    h = CommandHandler(_App(Database(tmp_path / "t.sqlite3")))
    assert "80" in h.cmd_threshold(["80"])
    shown = h.cmd_threshold([])
    assert "Daily staple: 50%" in shown and "Electronics &amp; other: 80%" in shown
    assert "Fresh produce: 65%" in shown and "Packaged &amp; household: 65%" in shown


def test_pending_listings_best_margin_first(tmp_path):
    sc = _scanner(Database(tmp_path / "t.sqlite3"))
    cat = {"name": "mouse", "source": "config", "path": "/x"}
    sc.scan_id = sc.db.start_scan(sc.loc["id"], "test")
    row = {"platform": "zepto", "in_stock": True}
    pending = [(cat, {**row, "listing_key": "m", "name": "Wireless Mouse", "brand": None, "mrp": 100.0, "price": 22.0}),
               (cat, {**row, "listing_key": "t", "name": "Toned Milk", "brand": "Amul", "mrp": 32.0, "price": 12.0}),
               (cat, {**row, "listing_key": "c", "name": "Lay's Chips", "brand": None, "mrp": 20.0, "price": 6.0})]
    first, later = sc._plan(pending)
    # milk +12.5 over its 50% level, chips +5 over 65%; the mouse needs price history first
    assert [r["name"] for _, r in first] == ["Toned Milk", "Lay's Chips"]
    assert [r["name"] for _, r in later] == ["Wireless Mouse"]
    assert sc.cov["candidates"] == 3


def _plan_one(sc, r, cat=None):
    first, later = sc._plan([(cat or {"name": None}, r)])
    return "first" if first else "later" if later else "skipped"


def _row(**kw):
    base = {"platform": "zepto", "listing_key": "row1", "name": "Toned Milk", "brand": "Amul", "mrp": 32.0,
            "price": 12.0, "in_stock": True}
    base.update(kw)
    return base


def test_plan_skips_unchanged_settled_listing_and_keeps_its_alert_state(tmp_path):
    from datetime import datetime, timedelta, timezone
    db = Database(tmp_path / "t.sqlite3")
    sc = _scanner(db)
    sc.scan_id = db.start_scan(sc.loc["id"], "test")
    loc = sc.loc["id"]
    db.link_listing(loc, "zepto", "row1", "page1", "/p/x")
    recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    db.record_verification(loc, "zepto", "page1", price=12.0, mrp=32.0, in_stock=True, decision="handled", at=recent)
    assert _plan_one(sc, _row()) == "skipped"
    assert sc.cov["skipped_unchanged"] == 1 and f"page1|zepto|{loc}" in sc.unchanged_states
    # any change on the listing means it is opened again
    assert _plan_one(sc, _row(price=11.0)) == "first"
    assert _plan_one(sc, _row(mrp=40.0)) == "first"
    assert _plan_one(sc, _row(in_stock=False)) == "first"
    # a confirmed deal that was not alerted yet (cap, held) is never skipped
    db.record_verification(loc, "zepto", "page1", price=12.0, mrp=32.0, in_stock=True, decision="pending", at=recent)
    assert _plan_one(sc, _row()) == "first"
    # an old check is repeated
    old = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat(timespec="seconds")
    db.record_verification(loc, "zepto", "page1", price=12.0, mrp=32.0, in_stock=True, decision="handled", at=old)
    assert _plan_one(sc, _row()) == "first"


def test_plan_prescreens_permanent_gadget_discounts_with_listing_history(tmp_path):
    from datetime import datetime, timedelta, timezone
    db = Database(tmp_path / "t.sqlite3")
    sc = _scanner(db)
    loc = sc.loc["id"]
    now = datetime.now(timezone.utc)
    for i, price in enumerate([99.0, 99.0, 99.0]):       # always "90% off": never below its usual price
        s = db.start_scan(loc, "test")
        db.add_observation(s, loc, _obs(product_key="mouse", source="category", price=price, mrp=999.0,
                                        observed_at=(now - timedelta(hours=20 - 8 * i)).isoformat()))
    sc.scan_id = db.start_scan(loc, "test")
    mouse = _row(listing_key="mouse", name="Wireless Mouse", brand=None, mrp=999.0, price=99.0)
    assert _plan_one(sc, mouse) == "skipped" and sc.cov["prescreened"] == 1
    assert _plan_one(sc, {**mouse, "price": 49.0}) == "first"      # a genuine drop below its usual price
    assert _plan_one(sc, {**mouse, "listing_key": "new"}) == "later"  # no history yet: only if budget is left


# ---------------------------------------------------------------- V3: listing <-> product page identity
def test_history_merges_listing_and_product_page_keys_one_per_scan(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    db.link_listing("loc", "zepto", "row1", "page1", "/p/x")
    s1 = db.start_scan("loc", "test")
    db.add_observation(s1, "loc", _obs(product_key="row1", source="category", price=50.0,
                                       observed_at="2026-12-01T00:00:00+00:00"))
    db.add_observation(s1, "loc", _obs(product_key="page1", source="product_page", price=48.0,
                                       observed_at="2026-12-01T00:00:05+00:00"))
    s2 = db.start_scan("loc", "test")
    db.add_observation(s2, "loc", _obs(product_key="row1", source="category", price=52.0,
                                       observed_at="2026-12-02T00:00:00+00:00"))
    s3 = db.start_scan("loc", "test")
    keys = db.identity_keys("loc", "zepto", "page1")
    assert keys == ["page1", "row1"] and db.identity_keys("loc", "zepto", "row1") == ["page1", "row1"]
    # one observation per scan (product page wins), so seeing a product twice never inflates confidence
    assert [r["price"] for r in db.history("loc", "zepto", keys, before_scan_id=s3)] == [48.0, 52.0]
    # links are per location and platform
    assert db.identity_keys("other", "zepto", "page1") == ["page1"]
    assert db.identity_keys("loc", "blinkit", "page1") == ["page1"]


def test_verification_snapshot_reaches_every_linked_listing(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    db.link_listing("loc", "zepto", "row1", "page1", "/p/x")
    db.link_listing("loc", "zepto", "card1", "page1", "/p/x")
    db.record_verification("loc", "zepto", "page1", price=40.0, mrp=180.0, in_stock=True, decision="handled",
                           at="2026-12-01T00:00:00+00:00")
    for k in ("row1", "card1"):
        link = db.get_link("loc", "zepto", k)
        assert (link["verified_price"], link["verified_mrp"], link["verified_in_stock"], link["decision"]) == \
            (40.0, 180.0, 1, "handled")


def test_location_suffix_is_exact_not_a_like_pattern(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    db.upsert_alert_state("k|zepto|loc_a", state="active")
    db.upsert_alert_state("k|zepto|locXa", state="active")
    assert [r["key"] for r in db.all_alert_states("loc_a")] == ["k|zepto|loc_a"]


def test_scan_coverage_columns_exist(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    s = db.start_scan("loc", "test")
    db.finish_scan(s, status="ok", candidates=200, candidates_verified=60, skipped_unchanged=90, prescreened=30,
                   deferred=20, not_found=7)
    r = db.last_scans(1)[0]
    assert (r["candidates"], r["candidates_verified"], r["skipped_unchanged"], r["prescreened"], r["deferred"],
            r["not_found"]) == (200, 60, 90, 30, 20, 7)


def test_status_shows_last_scan_coverage(tmp_path):
    import copy
    from types import SimpleNamespace
    from config import load_static_config
    from notifications.commands import CommandHandler
    db = Database(tmp_path / "t.sqlite3")
    cfg = copy.deepcopy(load_static_config())
    cfg["paused"] = False
    loc = cfg["locations"][0]
    s = db.start_scan(loc["id"], "test")
    db.finish_scan(s, status="ok", candidates=45, candidates_verified=38, skipped_unchanged=12, prescreened=160,
                   deferred=0, not_found=3)
    app = SimpleNamespace(cfg=lambda: cfg, db=db, progress={}, next_scan_text=lambda: "soon",
                          block_status_text=lambda: "")
    text = CommandHandler(app).cmd_status([])
    assert "Candidates 45: verified 38 · unchanged 12 · no genuine drop 160 · deferred 0 · not found in list 3" in text


def test_listing_whose_key_equals_its_page_key_can_be_skipped(tmp_path):
    from datetime import datetime, timedelta, timezone
    db = Database(tmp_path / "t.sqlite3")
    sc = _scanner(db)
    sc.scan_id = db.start_scan(sc.loc["id"], "test")
    loc = sc.loc["id"]
    db.link_listing(loc, "zepto", "same", "same", "/p/x")      # row and page name the product identically
    recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    db.record_verification(loc, "zepto", "same", price=12.0, mrp=32.0, in_stock=True, decision="below", at=recent)
    assert db.identity_keys(loc, "zepto", "same") == ["same"]
    assert _plan_one(sc, _row(listing_key="same")) == "skipped"
