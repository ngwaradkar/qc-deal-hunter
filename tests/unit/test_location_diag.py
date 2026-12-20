"""When location setup fails, the scan error says what page the site served
(status, title, header, warning words) without any location details."""
import pytest

from scanner import location
from scanner.browser import BrowserSession


class _Page:
    def __init__(self, info):
        self.info = info

    def evaluate(self, js, arg=None):
        if isinstance(self.info, Exception):
            raise self.info
        return self.info


def _session(info, status=200):
    s = BrowserSession.__new__(BrowserSession)
    s.page = _Page(info)
    s.last_status = status
    return s


def test_describe_page_reports_challenge_markers():
    s = _session({"title": "Just a moment...", "path": "/", "headers": 0, "buttons": 0,
                  "text": "checking your browser. verify you are human", "len": 44}, status=403)
    d = s.describe_page()
    assert "HTTP 403" in d and "header 0" in d and "verify you are human" in d and "Just a moment" in d


def test_describe_page_never_raises():
    assert "unreadable" in _session(RuntimeError("closed")).describe_page()


def test_location_setup_failure_carries_page_description(monkeypatch):
    s = _session({"title": "QuickCompare", "path": "/", "headers": 1, "buttons": 0, "text": "", "len": 0})
    s.goto = lambda path, settle_ms=0: s.page
    monkeypatch.setattr(location, "verify", lambda page, loc: location.LocationCheck(False, problems=["x"]))

    def boom(session, loc):
        raise TimeoutError("Locator.click: Timeout 35000ms exceeded.\nCall log:\n  - waiting for header button")
    monkeypatch.setattr(location, "set_location", boom)
    with pytest.raises(RuntimeError) as e:
        location.ensure(s, {"id": "l"})
    msg = str(e.value)
    assert msg.startswith("location setup failed: TimeoutError: Locator.click: Timeout 35000ms exceeded.")
    assert "Call log" not in msg and "header 1 (0 buttons)" in msg


def test_failure_notice_escapes_error_text(monkeypatch, tmp_path):
    import config
    from scanner.scan import ScanOutcome
    from scheduler import runner
    monkeypatch.setattr(runner, "DB_PATH", tmp_path / "t.sqlite3")
    monkeypatch.setattr(runner, "load_secrets", lambda: config.Secrets(None, None, frozenset()))
    app = runner.App(mode="ci")
    sent = []
    app.notifier = type("N", (), {"send_text": lambda self, t: sent.append(t)})()
    app._health_notice({"label": "L"}, ScanOutcome(1, "l", "failed", error="title 'A & B <x>'"), None, "schedule")
    assert "A &amp; B &lt;x&gt;" in sent[0]


def _set_location_env(monkeypatch, applied_seq, ok_seq):
    """set_location with the site dialog replaced: one matching suggestion,
    `applied_seq` says whether each click changed the stored location,
    `ok_seq` whether verification then passed."""
    loc = {"search_query": "q", "suggestion_title": "T", "suggestion_subtitle_contains": "S"}
    s = type("S", (), {"goto": lambda self, path, settle_ms=0: object()})()
    monkeypatch.setattr(location, "list_suggestions", lambda page, q: [("Other", "x"), ("T", "S city")])
    page_kb = type("K", (), {"press": lambda self, k: None})()
    monkeypatch.setattr(type(s), "goto", lambda self, path, settle_ms=0: type("P", (), {"keyboard": page_kb})())
    clicks = []
    monkeypatch.setattr(location, "choose", lambda page, q, i: clicks.append(i) or applied_seq[len(clicks) - 1])
    checks = iter(ok_seq)
    monkeypatch.setattr(location, "verify",
                        lambda page, l: location.LocationCheck(next(checks), problems=["header shows elsewhere"]))
    return s, loc, clicks


def test_location_click_that_does_not_apply_is_retried_once(monkeypatch):
    s, loc, clicks = _set_location_env(monkeypatch, [False, True], [False, True])
    assert location.set_location(s, loc).ok and clicks == [1, 1]


def test_location_failure_says_the_click_did_not_apply(monkeypatch):
    s, loc, clicks = _set_location_env(monkeypatch, [False, False], [False, False])
    chk = location.set_location(s, loc)
    assert not chk.ok and clicks == [1, 1]
    text = "; ".join(chk.problems)
    assert "attempt 2: the site's location did not change within 20 s" in text
    assert "2 suggestions, 1 matching the configured place" in text
