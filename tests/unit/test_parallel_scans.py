"""Locations of one scan round are scanned at the same time, one browser each,
sharing the database and the Telegram client."""
import copy
import threading
import time

import config


def _app(monkeypatch, tmp_path, locs):
    from scheduler import runner
    monkeypatch.setattr(runner, "DB_PATH", tmp_path / "t.sqlite3")
    monkeypatch.setattr(runner, "load_secrets", lambda: config.Secrets(None, None, frozenset()))
    app = runner.App(mode="ci")
    cfg = copy.deepcopy(config.load_static_config())
    cfg["paused"] = False
    cfg["source"] = "quickcompare"   # these tests replace the QuickCompare scanner
    cfg["locations"] = locs
    app.cfg = lambda: cfg
    return runner, app


LOCS = [{"id": "a", "label": "A", "enabled": True}, {"id": "b", "label": "B", "enabled": True},
        {"id": "c", "label": "C", "enabled": False}]


def test_enabled_locations_scan_concurrently(monkeypatch, tmp_path):
    runner, app = _app(monkeypatch, tmp_path, LOCS)
    barrier = threading.Barrier(2, timeout=5)   # breaks unless both scans run at the same time
    from scanner.scan import ScanOutcome

    class Fake:
        def __init__(self, db, cfg, loc, trigger, notifier, progress, baseline=False):
            self.loc = loc

        def run(self):
            barrier.wait()
            if self.loc["id"] == "a":
                time.sleep(0.2)           # finishes last, still reported first
            return ScanOutcome(1, self.loc["id"], "ok")

    monkeypatch.setattr(runner, "LocationScanner", Fake)
    outs = app.run_scans("schedule")
    assert [o.location_id for o in outs] == ["a", "b"]
    assert all(o.status == "ok" for o in outs)
    assert not app.scan_lock.locked()


def test_one_location_crashing_does_not_stop_the_other(monkeypatch, tmp_path):
    runner, app = _app(monkeypatch, tmp_path, LOCS)
    from scanner.scan import ScanOutcome

    class Fake:
        def __init__(self, db, cfg, loc, trigger, notifier, progress, baseline=False):
            self.loc = loc

        def run(self):
            if self.loc["id"] == "a":
                raise RuntimeError("boom")
            return ScanOutcome(1, self.loc["id"], "ok")

    monkeypatch.setattr(runner, "LocationScanner", Fake)
    outs = app.run_scans("schedule")
    assert [(o.location_id, o.status) for o in outs] == [("a", "failed"), ("b", "ok")]
    assert "boom" in outs[0].error


def test_telegram_calls_are_serialised():
    import httpx

    from notifications.telegram import TelegramClient
    t = TelegramClient("123:abc", "1")
    state = {"now": 0, "max": 0}
    guard = threading.Lock()

    def post(url, json=None):
        with guard:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.05)
        with guard:
            state["now"] -= 1
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    t._client.post = post
    threads = [threading.Thread(target=t.send_message, args=(f"m{i}",)) for i in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert state["max"] == 1
