"""One-shot (GitHub Actions) mode: location loading, pruning, summary timing."""
import json
from datetime import datetime, timedelta, timezone

import config
from config import IST
from database.db import Database


def test_locations_from_env_override_file_and_example(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "LOCATIONS_PATH", tmp_path / "none.json")
    monkeypatch.delenv("QCDH_LOCATIONS", raising=False)
    assert [l["id"] for l in config.load_static_config()["locations"]] == ["example_location"]
    f = tmp_path / "locations.json"
    f.write_text(json.dumps([{"id": "from_file", "enabled": True}]), encoding="utf-8")
    monkeypatch.setattr(config, "LOCATIONS_PATH", f)
    assert config.load_static_config()["locations"][0]["id"] == "from_file"
    monkeypatch.setenv("QCDH_LOCATIONS", json.dumps([{"id": "from_secret", "enabled": True}]))
    assert config.load_static_config()["locations"][0]["id"] == "from_secret"


def test_browser_channel_env_override(monkeypatch):
    monkeypatch.setenv("QCDH_BROWSER_CHANNEL", "")
    assert config.load_static_config()["scanner"]["browser_channel"] is None


def test_prune_keeps_recent_and_product_pages_longer(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    sid = db.start_scan("loc", "test")
    old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(timespec="seconds")
    new = datetime.now(timezone.utc).isoformat(timespec="seconds")
    base = {"product_key": "k", "name": "n", "platform": "zepto", "price": 1.0, "mrp": 10.0}
    db.add_observation(sid, "loc", {**base, "source": "category", "observed_at": old})
    db.add_observation(sid, "loc", {**base, "source": "category", "observed_at": new})
    keep = db.add_observation(sid, "loc", {**base, "source": "product_page", "observed_at": old})
    db.add_deal(sid, "loc", "k", "zepto", keep, "confirmed", 1.0, [], {})
    n = db.prune({"category_observation_days": 7, "other_observation_days": 35})
    assert n == {"category": 1, "other": 0, "deals": 0}
    n = db.prune({"category_observation_days": 7, "other_observation_days": 5})
    assert n == {"category": 0, "other": 1, "deals": 1}
    db.vacuum()


def test_daily_summary_due_once_after_time(monkeypatch, tmp_path):
    import scheduler.runner as runner
    monkeypatch.setattr(runner, "DB_PATH", tmp_path / "t.sqlite3")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setattr(runner, "load_secrets", lambda: config.Secrets(None, None, frozenset()))
    app = runner.App(mode="ci")
    day = datetime(2026, 12, 7, tzinfo=IST)
    assert not app.summary_due(day.replace(hour=20, minute=59))
    assert app.summary_due(day.replace(hour=21, minute=7))
    app.db.set_setting("last_summary_date", "2026-12-07")
    assert not app.summary_due(day.replace(hour=22, minute=7))
    assert app.summary_due((day + timedelta(days=1)).replace(hour=21, minute=30))
    assert "GitHub" in app.request_scan("telegram")


class _FakeNotifier:
    def __init__(self):
        self.sent = []

    def send_deal(self, c, d, h, peers, loc, reason, alert_id=None):
        from notifications.telegram import SendResult
        self.sent.append((c["name"], reason))
        return SendResult("sent", 1, None)


def test_alert_sent_immediately_and_not_repeated_at_end(tmp_path):
    import copy
    from scanner.scan import LocationScanner, ScanOutcome
    db = Database(tmp_path / "t.sqlite3")
    cfg = copy.deepcopy(config.load_static_config())
    cfg["alerts"]["require_history"] = False   # alert mechanics, not deal proof
    cfg["paused"] = False
    loc = {"id": "test_loc", "label": "Sample Tower", "enabled": True}
    n = _FakeNotifier()
    sc = LocationScanner(db, cfg, loc, "test", notifier=n)
    sc.scan_id = db.start_scan(loc["id"], "test")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    c = {"product_key": "pk1", "qc_path": "/p/singara-flour-500-g-1", "name": "Singara Flour", "brand": "bb Royal",
         "pack_raw": "500 g", "platform": "bigbasket", "mrp": 180.0, "price": 40.0, "in_stock": True,
         "url": "https://quickcompare.in/p/singara-flour-500-g-1", "source": "product_page", "offer_text": "",
         "observed_at": now, "listing_name": "bb Royal Singara Flour", "listing_brand": "bb Royal",
         "name_verified": True, "verified_product_page": True, "card_pack_raw": "500 g", "peers": []}
    c["observation_id"] = sc.record({k: v for k, v in c.items() if k in
                                     {"product_key", "qc_path", "name", "brand", "pack_raw", "platform", "mrp", "price",
                                      "in_stock", "url", "source", "offer_text", "observed_at"}})
    sc.product_obs.append(c)
    sc._alert_now(None, [c])
    assert n.sent == [("Singara Flour", "new deal")] and sc.alerts_sent == 1
    out = ScanOutcome(sc.scan_id, loc["id"], "ok")
    sc.detect_and_alert(out, None)
    assert n.sent == [("Singara Flour", "new deal")]   # end of scan: no duplicate
    assert out.alerts_sent == 1 and out.confirmed


def test_no_immediate_alert_in_baseline_mode(tmp_path):
    import copy
    from scanner.scan import LocationScanner
    db = Database(tmp_path / "t.sqlite3")
    cfg = copy.deepcopy(config.load_static_config())
    cfg["alerts"]["require_history"] = False   # alert mechanics, not deal proof
    n = _FakeNotifier()
    sc = LocationScanner(db, cfg, {"id": "l", "label": "L", "enabled": True}, "test", notifier=n, baseline=True)
    sc._alert_now(None, [{"platform": "bigbasket", "observation_id": 1}])
    assert n.sent == []


def test_next_ci_run_follows_the_workflow_cron():
    import re
    from datetime import datetime, timezone
    from pathlib import Path
    from scheduler.runner import CI_CRON_MINUTES_UTC, next_ci_run
    wf = Path(__file__).parents[2].joinpath(".github/workflows/hourly.yml").read_text(encoding="utf-8")
    minutes = re.search(r'cron: "([\d,]+) \* \* \* \*"', wf).group(1)
    assert tuple(int(m) for m in minutes.split(",")) == CI_CRON_MINUTES_UTC == (23, 53)
    t = lambda h, m: datetime(2026, 12, 7, h, m, tzinfo=timezone.utc)
    assert next_ci_run(t(8, 15)) == t(8, 23)
    assert next_ci_run(t(8, 30)) == t(8, 53)
    assert next_ci_run(t(8, 53)) == t(9, 23)


def test_one_alert_per_product_family(tmp_path):
    import copy
    from scanner.scan import LocationScanner, ScanOutcome
    db = Database(tmp_path / "t.sqlite3")
    cfg = copy.deepcopy(config.load_static_config())
    cfg["alerts"]["require_history"] = False   # alert mechanics, not deal proof
    cfg["paused"] = False
    loc = {"id": "test_loc", "label": "Sample Tower", "enabled": True}
    n = _FakeNotifier()
    sc = LocationScanner(db, cfg, loc, "test", notifier=n)
    sc.scan_id = db.start_scan(loc["id"], "test")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    group = []
    for pk, pack, price in (("pk1", "100 g", 19.0), ("pk2", "2 x 100 g", 36.0)):
        c = {"product_key": pk, "qc_path": f"/p/murukku-{pk}", "name": "Millet Murukku Snacks & Namkeen", "brand": "NOICE",
             "pack_raw": pack, "platform": "instamart", "mrp": 65.0 * (2 if pk == "pk2" else 1), "price": price,
             "in_stock": True, "url": f"https://quickcompare.in/p/murukku-{pk}", "source": "product_page",
             "offer_text": "", "observed_at": now, "listing_name": "NOICE Millet Murukku", "listing_brand": "NOICE",
             "name_verified": True, "verified_product_page": True, "card_pack_raw": pack, "peers": []}
        c["observation_id"] = sc.record({k: v for k, v in c.items() if k in
                                         {"product_key", "qc_path", "name", "brand", "pack_raw", "platform", "mrp",
                                          "price", "in_stock", "url", "source", "offer_text", "observed_at"}})
        group.append(c)
    sc.product_obs.extend(group)
    sc._alert_now(None, group)
    assert n.sent == [("Millet Murukku Snacks & Namkeen", "new deal")]
    sc.detect_and_alert(ScanOutcome(sc.scan_id, loc["id"], "ok"), None)
    assert len(n.sent) == 1                       # the other pack size is not sent at the end either


def test_next_chained_scan_starts_30_min_after_this_one_started():
    from datetime import datetime, timedelta, timezone
    from scheduler.runner import chain_wait_seconds
    start = datetime(2026, 12, 8, 10, 53, 26, tzinfo=timezone.utc)
    assert chain_wait_seconds(start, start + timedelta(minutes=20)) == 600       # short scan: keep 30-min spacing
    assert chain_wait_seconds(start, start + timedelta(minutes=30, seconds=23)) == 0   # ran past: start now
    assert chain_wait_seconds(start, start + timedelta(minutes=45)) == 0
