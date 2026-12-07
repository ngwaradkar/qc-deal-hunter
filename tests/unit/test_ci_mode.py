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
