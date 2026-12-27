"""When location setup fails, the scan error says what page the site served
(status, title, header, warning words) without any location details."""
import os

import pytest

from scanner import location
from scanner.browser import BrowserSession, SiteBlocked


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


LOC = {"search_query": "q", "suggestion_title": "T", "suggestion_subtitle_contains": "S", "expected_place_id": "right",
       "expected_pincode": "1", "expected_formatted_address": "Right place", "expected_lat": 1.0, "expected_lon": 2.0}
# Behaves like the site's location code: a late guess from the internet address on a
# first visit, then a place lookup after the click that stores source "manual".
SITE_HTML = """<header><button title="">loc</button></header>
<div role=dialog><input placeholder="Search area, street or landmark"><ul><li><button>T<br>S city</button></li></ul></div>
<script>
const store = (id, name, source) => {
  localStorage.setItem('geolocation', JSON.stringify({place_id: id, pincode: '1', formatted_address: name,
                                                      latitude: 1, longitude: 2, source}));
  document.querySelector('header button').title = name;
};
if (!localStorage.getItem('geolocation')) setTimeout(() => store('guess', 'Guess', 'ip'), %(guess_ms)d);
else document.querySelector('header button').title = JSON.parse(localStorage.getItem('geolocation')).formatted_address;
document.querySelector('li button').onclick = async () => {
  try {
    const r = await fetch('https://api.quickcompare.in/qc?type=placedetails');
    if (!r.ok) throw 0;
    store(await r.text(), 'Right place', 'manual');
  } catch (e) {
    const p = document.createElement('p'); p.setAttribute('role', 'alert'); p.textContent = "Couldn't set that place.";
    document.querySelector('[role=dialog]').append(p);
  }
};
</script>"""


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(channel=os.environ.get("QCDH_BROWSER_CHANNEL", "msedge") or None)
        except Exception as e:  # noqa: BLE001 - no browser on this machine
            pytest.skip(f"no browser: {type(e).__name__}")
        yield b
        b.close()


@pytest.fixture
def site(browser, monkeypatch):
    """A fake of the site served inside the browser; nothing reaches the network."""
    ctx = browser.new_context()
    page = ctx.new_page()
    monkeypatch.setattr(location, "APPLY_TIMEOUT_MS", 3000)
    lookups = []

    def start(guess_ms=0, status=200, place="right"):
        def api(route):
            lookups.append(1)
            route.fulfill(status=status, body=place, headers={"Access-Control-Allow-Origin": "*"})
        ctx.route("**/*", lambda r: r.fulfill(body=SITE_HTML % {"guess_ms": guess_ms}, content_type="text/html"))
        ctx.route("https://api.quickcompare.in/**", api)

        def goto(path, settle_ms=0):
            page.goto("https://quickcompare.in" + path)
            return page
        return type("S", (), {"goto": staticmethod(goto)})()
    yield start, lookups
    ctx.close()


def test_late_guess_is_not_taken_for_the_chosen_place(site):
    start, lookups = site
    assert location.set_location(start(guess_ms=5000), LOC).ok      # guess arrives after suggestions are listed
    assert len(lookups) == 1


def test_guess_alone_never_counts_as_applied(browser):
    ctx = browser.new_context()
    page = ctx.new_page()
    page.route("**/*", lambda r: r.fulfill(body="<p>x</p>", content_type="text/html"))
    page.goto("https://quickcompare.in/")
    page.evaluate("localStorage.setItem('geolocation', JSON.stringify({place_id: 'guess', source: 'ip'}))")
    assert page.evaluate(location.OUTCOME_JS, None) is False
    ctx.close()


def test_refused_place_lookup_is_reported_as_blocked(site):
    start, lookups = site
    with pytest.raises(SiteBlocked, match="location lookup"):
        location.set_location(start(status=403), LOC)
    assert len(lookups) == 1                                       # no second try at a service that refused us


def test_failed_place_lookup_is_retried_once_and_explained(site):
    start, lookups = site
    chk = location.set_location(start(status=500), LOC)
    assert not chk.ok and len(lookups) == 2
    assert "attempt 2: the site said it could not set that place (1 suggestions, 1 matching" in "; ".join(chk.problems)


def test_a_different_stored_place_is_not_clicked_again(site):
    start, lookups = site
    chk = location.set_location(start(place="wrong"), LOC)
    assert not chk.ok and len(lookups) == 1 and "site stored a different place" in "; ".join(chk.problems)
