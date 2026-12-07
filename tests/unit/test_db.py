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
    pending = [(cat, {"name": "Wireless Mouse", "brand": None, "mrp": 100.0, "price": 22.0}),   # 78% vs 75: +3
               (cat, {"name": "Toned Milk", "brand": "Amul", "mrp": 32.0, "price": 12.0}),       # 62.5% vs 50: +12.5
               (cat, {"name": "Lay's Chips", "brand": None, "mrp": 20.0, "price": 6.0})]          # 70% vs 65: +5
    assert [r["name"] for _, r in sc._by_margin(pending)] == ["Toned Milk", "Lay's Chips", "Wireless Mouse"]
