"""When QuickCompare refuses the connection (HTTP 403), the scan stops at once
with status "blocked", the round stops, and scheduled scans pause for a while
(1 h, 2 h, then 4 h) with one Telegram notice when blocking starts and one when
scanning recovers. Commands keep working during the pause."""
import copy
from datetime import datetime, timedelta, timezone

import pytest

import config
from scanner import browser, location
from scanner.browser import BrowserSession, ScanAborted, SiteBlocked
from scanner.scan import ScanOutcome


# ------------------------------------------------------------------ detection
class _Resp:
    def __init__(self, status):
        self.status = status


class _Page:
    def __init__(self, status):
        self.status = status
        self.calls = 0

    def goto(self, url, wait_until=None):
        self.calls += 1
        return _Resp(self.status)

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, js, arg=None):
        return {"title": "ERROR: The request could not be satisfied", "path": "/", "headers": 0, "buttons": 0,
                "text": "Request blocked. try again later", "len": 40}


def _session(status, monkeypatch):
    monkeypatch.setattr(browser.robots, "check", lambda path, base: True)
    monkeypatch.setattr(browser.time, "sleep", lambda s: None)
    s = BrowserSession("l", {"retries": 3, "min_navigation_interval_seconds": 0})
    s.page = _Page(status)
    return s


def test_http_403_stops_at_once_without_retries(monkeypatch):
    s = _session(403, monkeypatch)
    with pytest.raises(SiteBlocked) as e:
        s.goto("/")
    assert s.page.calls == 1
    assert isinstance(e.value, ScanAborted)          # every "abort the scan" path passes it through
    assert "HTTP 403" in str(e.value) and "blocked" in str(e.value)


def test_normal_page_is_not_blocked(monkeypatch):
    s = _session(200, monkeypatch)
    assert s.goto("/") is s.page


def test_location_setup_passes_the_block_through(monkeypatch):
    s = BrowserSession.__new__(BrowserSession)
    s.goto = lambda path, settle_ms=0: None
    monkeypatch.setattr(location, "verify", lambda page, loc: location.LocationCheck(False, problems=["x"]))

    def blocked(session, loc):
        raise SiteBlocked("HTTP 403")
    monkeypatch.setattr(location, "set_location", blocked)
    with pytest.raises(SiteBlocked):
        location.ensure(s, {"id": "l"})


def test_scan_records_blocked_status(monkeypatch, tmp_path):
    from database.db import Database
    from scanner import scan

    class FakeSession:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def ensure(session, loc):
        raise SiteBlocked("QuickCompare refused the connection (HTTP 403)")
    monkeypatch.setattr(scan, "BrowserSession", FakeSession)
    monkeypatch.setattr(scan.location, "ensure", ensure)
    db = Database(tmp_path / "t.sqlite3")
    cfg = copy.deepcopy(config.load_static_config())
    out = scan.LocationScanner(db, cfg, {"id": "a", "label": "A"}, "schedule").run()
    assert out.status == "blocked" and "HTTP 403" in out.error
    assert db.last_scans(1, "a")[0]["status"] == "blocked"


# ------------------------------------------------------------------ round + back-off
LOCS = [{"id": "a", "label": "A", "enabled": True}, {"id": "b", "label": "B", "enabled": True}]


def _app(monkeypatch, tmp_path, parallel=False):
    from scheduler import runner
    monkeypatch.setattr(runner, "DB_PATH", tmp_path / "t.sqlite3")
    monkeypatch.setattr(runner, "load_secrets", lambda: config.Secrets(None, None, frozenset()))
    app = runner.App(mode="ci")
    cfg = copy.deepcopy(config.load_static_config())
    cfg["paused"] = False
    cfg["source"] = "quickcompare"   # these tests replace the QuickCompare scanner
    cfg["locations"] = copy.deepcopy(LOCS)
    cfg["scanner"]["parallel_locations"] = parallel
    app.cfg = lambda: cfg
    sent: list[str] = []
    app.notifier = type("N", (), {"send_text": lambda self, t: sent.append(t)})()
    return runner, app, sent


def _scanner(runner, monkeypatch, statuses: dict, seen: list):
    class Fake:
        def __init__(self, db, cfg, loc, trigger, notifier, progress, baseline=False):
            self.loc = loc

        def run(self):
            seen.append(self.loc["id"])
            st = statuses[self.loc["id"]]
            return ScanOutcome(1, self.loc["id"], st, error="HTTP 403" if st == "blocked" else None)
    monkeypatch.setattr(runner, "LocationScanner", Fake)


def test_sequential_round_stops_after_a_blocked_location(monkeypatch, tmp_path):
    runner, app, _ = _app(monkeypatch, tmp_path)
    seen: list[str] = []
    _scanner(runner, monkeypatch, {"a": "blocked", "b": "ok"}, seen)
    outs = app.run_scans("schedule")
    assert seen == ["a"] and [o.status for o in outs] == ["blocked"]
    assert not app.scan_lock.locked()


def test_sequential_round_scans_every_location_when_not_blocked(monkeypatch, tmp_path):
    runner, app, _ = _app(monkeypatch, tmp_path)
    seen: list[str] = []
    _scanner(runner, monkeypatch, {"a": "ok", "b": "failed"}, seen)
    assert [o.location_id for o in app.run_scans("schedule")] == ["a", "b"] and seen == ["a", "b"]


def test_parallel_locations_env_override(monkeypatch):
    monkeypatch.setenv("QCDH_PARALLEL_LOCATIONS", "0")
    assert config.load_static_config()["scanner"]["parallel_locations"] is False
    monkeypatch.setenv("QCDH_PARALLEL_LOCATIONS", "1")
    assert config.load_static_config()["scanner"]["parallel_locations"] is True


def test_backoff_window_grows_with_consecutive_blocked_rounds():
    from scheduler.runner import block_pause_minutes
    assert [block_pause_minutes(n) for n in (1, 2, 3, 4, 9)] == [60, 120, 240, 240, 240]


def test_blocked_rounds_pause_scans_and_notify_once(monkeypatch, tmp_path):
    runner, app, sent = _app(monkeypatch, tmp_path)
    seen: list[str] = []
    statuses = {"a": "blocked", "b": "ok"}
    _scanner(runner, monkeypatch, statuses, seen)
    t0 = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
    clock = {"now": t0}
    monkeypatch.setattr(runner, "utcnow", lambda: clock["now"])

    app.run_scans("schedule")                                   # blocked round 1 -> pause 60 min
    assert seen == ["a"] and len(sent) == 1 and "403" in sent[0] and "1 h" in sent[0]
    clock["now"] = t0 + timedelta(minutes=30)
    assert app.run_scans("schedule") == [] and seen == ["a"]    # paused: QuickCompare not contacted
    assert "paused" in app.block_status_text()

    clock["now"] = t0 + timedelta(minutes=61)
    app.run_scans("schedule")                                   # blocked round 2 -> pause 120 min
    assert seen == ["a", "a"] and len(sent) == 1               # no repeat notice while still blocked
    clock["now"] = t0 + timedelta(minutes=61 + 119)
    assert app.run_scans("schedule") == []

    statuses["a"] = "ok"
    clock["now"] = t0 + timedelta(minutes=61 + 121)
    outs = app.run_scans("schedule")                            # reachable again
    assert [o.status for o in outs] == ["ok", "ok"]
    assert len(sent) == 2 and "reachable again" in sent[1]
    assert app.block_status_text() == ""
    statuses["a"] = "blocked"
    clock["now"] += timedelta(minutes=30)
    app.run_scans("schedule")                                   # a new block starts again at 1 h
    assert len(sent) == 3 and "1 h" in sent[2]


def test_failed_round_does_not_count_as_blocked(monkeypatch, tmp_path):
    runner, app, _ = _app(monkeypatch, tmp_path)
    seen: list[str] = []
    _scanner(runner, monkeypatch, {"a": "failed", "b": "failed"}, seen)
    app.run_scans("schedule")
    assert app.block_status_text() == "" and app.run_scans("schedule") != []


def test_commands_still_answered_during_the_pause(monkeypatch, tmp_path):
    runner, app, _ = _app(monkeypatch, tmp_path)
    seen: list[str] = []
    _scanner(runner, monkeypatch, {"a": "blocked", "b": "ok"}, seen)
    app.run_scans("schedule")
    handled = []
    monkeypatch.setattr(app, "handle_updates_once", lambda: handled.append(1) or 0)
    assert app.run_once() == [] and len(handled) == 2 and seen == ["a"]


def test_blocked_scans_are_flagged_in_the_daily_summary(monkeypatch, tmp_path):
    from notifications.commands import daily_summary
    _, app, _ = _app(monkeypatch, tmp_path)
    sid = app.db.start_scan("a", "schedule")
    earlier = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
    app.db.finish_scan(sid, status="blocked", location_verified=0, error="HTTP 403", started_at=earlier)
    text = daily_summary(app)
    assert "blocked 1" in text and "not '0 deals'" in text


def test_github_scans_wait_for_the_two_hour_gap(monkeypatch, tmp_path):
    runner, app, _ = _app(monkeypatch, tmp_path)
    seen: list[str] = []
    _scanner(runner, monkeypatch, {"a": "ok", "b": "ok"}, seen)
    monkeypatch.setenv("QCDH_SCAN_GAP_MINUTES", "120")
    handled = []
    monkeypatch.setattr(app, "handle_updates_once", lambda: handled.append(1) or 0)
    clock = {"now": datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(runner, "utcnow", lambda: clock["now"])
    assert len(app.run_once()) == 2                                # first run scans
    for minutes in (30, 60, 90):                                   # runs in between only answer Telegram
        clock["now"] += timedelta(minutes=30)
        assert app.run_once() == [], minutes
    assert len(handled) == 8 and len(seen) == 2
    clock["now"] += timedelta(minutes=29)                          # 1 h 59 min: close enough to 2 h
    assert len(app.run_once()) == 2 and len(seen) == 4


def test_no_gap_scans_every_run(monkeypatch, tmp_path):
    runner, app, _ = _app(monkeypatch, tmp_path)
    seen: list[str] = []
    _scanner(runner, monkeypatch, {"a": "ok", "b": "ok"}, seen)
    monkeypatch.delenv("QCDH_SCAN_GAP_MINUTES", raising=False)
    monkeypatch.setattr(app, "handle_updates_once", lambda: 0)
    app.run_once()
    app.run_once()
    assert len(seen) == 4
