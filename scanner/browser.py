"""One real browser (Microsoft Edge via Playwright), one persistent profile per
location. No stealth tricks: the user agent and navigator.webdriver are left
untouched. Outbound navigations to shopping apps are recorded and aborted so
platform sites are never loaded."""
from __future__ import annotations

import logging
import random
import re
import time
from urllib.parse import urlsplit

from playwright.sync_api import Error as PWError
from playwright.sync_api import Page, sync_playwright

from config import PROFILE_DIR
from scanner import robots
from sites import QUICKCOMPARE, Site

log = logging.getLogger("scanner.browser")

# Ad/analytics hosts are not needed to read prices; skipping them saves RAM and
# bandwidth on a low-memory PC. Site functionality (incl. reCAPTCHA) is untouched.
BLOCK_HOSTS = ("doubleclick.net", "googlesyndication.com", "google-analytics.com", "analytics.google.com",
               "googletagmanager.com", "clarity.ms", "mixpanel.com", "adtrafficquality.google", "criteo.",
               "pubmatic.com", "id5-sync.com", "crwdcntrl.net", "openx.net", "rtbhouse.com", "amazon-adsystem.com",
               "facebook.net", "adservice.google")

# Failure diagnostics: words that identify a page that is not the normal site
# (challenge, denial, outage). Only their presence is recorded, never page text.
PAGE_MARKERS = ("captcha", "verify you are human", "are you a robot", "access denied", "forbidden", "blocked",
                "too many requests", "rate limit", "maintenance", "just a moment", "cloudflare",
                "something went wrong", "temporarily unavailable", "service unavailable", "try again later")
PAGE_INFO_JS = """() => { const t = (document.body && document.body.innerText) || '';
  return {title: document.title, path: location.pathname, headers: document.querySelectorAll('header').length,
          buttons: document.querySelectorAll('header button').length, len: t.length,
          text: t.slice(0, 20000).toLowerCase()}; }"""


# Injected into every page of our own browser: an external (non-QuickCompare)
# http(s) URL passed to window.open is recorded instead of opening a new tab.
OUTBOUND_JS = r"""
(() => {
  const orig = window.open;
  window.open = function (u, ...rest) {
    try {
      const url = new URL(String(u), location.href);
      if (/^https?:$/.test(url.protocol) && !/(^|\.)quickcompare\.in$/.test(url.hostname)) {
        window.__qcdhOut = url.href;
        return null;
      }
    } catch (e) { /* not a URL: let the page handle it */ }
    return orig.call(this, u, ...rest);
  };
})();
"""


class ScanAborted(RuntimeError):
    pass


class SiteBlocked(ScanAborted):
    """The site refused the connection (HTTP 403, e.g. a CDN block of this
    network). Retrying would only add requests, so the scan stops at once."""


class BrowserSession:
    def __init__(self, location_id: str, scfg: dict, deadline: float | None = None,
                 site: Site = QUICKCOMPARE):
        self.location_id = location_id
        self.site = site
        self.scfg = scfg
        self.deadline = deadline
        self.outbound: list[str] = []
        self._pw = None
        self.ctx = None
        self.page: Page | None = None
        self._last_nav = 0.0
        self.navigations = 0
        self.last_status: int | None = None   # HTTP status of the last page navigation

    # ----- lifecycle -----
    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.close()

    def start(self):
        profile = PROFILE_DIR / (self.location_id + self.site.profile_suffix)
        profile.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        args = ["--start-minimized"] if self.scfg.get("start_minimized", True) else []
        if self.scfg.get("off_screen", True):
            # Keep the (real, visible-mode) browser window out of the user's way.
            args += ["--window-position=-10000,-10000", "--window-size=1280,900"]
        self.ctx = self._pw.chromium.launch_persistent_context(
            str(profile), headless=False, channel=self.scfg.get("browser_channel", "msedge"), args=args,
            viewport={"width": 1280, "height": 900}, locale="en-IN", timezone_id="Asia/Kolkata")
        self.ctx.set_default_timeout(self.scfg["page_timeout_seconds"] * 1000)
        self.ctx.route("**/*", self._guard)
        self.ctx.add_init_script(OUTBOUND_JS)
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.on("dialog", lambda d: d.dismiss())

    def close(self):
        for fn in (lambda: self.ctx and self.ctx.close(), lambda: self._pw and self._pw.stop()):
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - best effort cleanup
                log.warning("browser cleanup: %s", e)
        self.ctx = self._pw = self.page = None

    def restart(self):
        log.warning("restarting browser for %s", self.location_id)
        self.close()
        time.sleep(3)
        self.start()

    # ----- routing -----
    def _guard(self, route):
        req = route.request
        host = urlsplit(req.url).hostname or ""
        if any(h in host for h in BLOCK_HOSTS):
            return route.abort()
        # Pictures, video and fonts are not read (image URLs come from the page's HTML),
        # so skipping their download makes pages load faster and uses less CPU and data.
        if self.scfg.get("block_images_fonts", True) and req.resource_type in ("image", "media", "font"):
            return route.abort()
        if req.is_navigation_request() and not self.site.owns(host):
            try:
                top = req.frame.parent_frame is None
            except PWError:
                top = True  # popup created for this navigation
            if top:
                self.outbound.append(req.url)
                return route.abort()
        return route.continue_()

    # ----- navigation -----
    def check_deadline(self):
        if self.deadline and time.time() > self.deadline:
            raise ScanAborted("scan time limit reached")

    def throttle(self):
        gap = self.scfg["min_navigation_interval_seconds"]
        wait = self._last_nav + gap + random.uniform(0, 1.0) - time.time()
        if wait > 0:
            time.sleep(wait)
        self._last_nav = time.time()

    def goto(self, path: str, settle_ms: int = 2500) -> Page:
        if not robots.check(path, self.site.base):
            raise PermissionError(f"robots.txt disallows {path}")
        url = self.site.base + path
        last: Exception | None = None
        for attempt in range(self.scfg["retries"]):
            self.check_deadline()
            self.throttle()
            try:
                self.navigations += 1
                resp = self.page.goto(url, wait_until="domcontentloaded")
                self.last_status = resp.status if resp is not None else None
                if resp is not None and resp.status in self.site.refused:
                    raise SiteBlocked(f"{self.site.name} refused the connection: {self.describe_page()}")
                if resp is not None and resp.status in (429, 503):
                    raise RuntimeError(f"HTTP {resp.status} (rate limited/unavailable)")
                self.page.wait_for_timeout(settle_ms)
                return self.page
            except SiteBlocked:
                raise
            except Exception as e:  # noqa: BLE001
                last = e
                backoff = (2 ** attempt) * 5
                log.warning("goto %s failed (attempt %d): %s; backing off %ss", path, attempt + 1, e, backoff)
                if "Target page, context or browser has been closed" in str(e) or "crash" in str(e).lower():
                    self.restart()
                time.sleep(backoff)
        raise RuntimeError(f"navigation to {path} failed: {last}")

    def describe_page(self) -> str:
        """Short, location-free description of the current page for failure records:
        HTTP status, title, path, header presence and warning words (challenge,
        denial, maintenance) in its text. Never raises."""
        try:
            info = self.page.evaluate(PAGE_INFO_JS)
            text = info.get("text") or ""
            marks = [m for m in PAGE_MARKERS if m in text]
            return (f"HTTP {self.last_status}, title {str(info.get('title') or '')[:60]!r}, path {info.get('path')}, "
                    f"header {info.get('headers')} ({info.get('buttons')} buttons), text {info.get('len')} chars, "
                    f"markers {', '.join(marks) or 'none'}")
        except Exception as e:  # noqa: BLE001
            return f"page unreadable ({type(e).__name__})"

    def capture_outbound(self, click, timeout_s: float = 6.0) -> str | None:
        """Run `click` (QuickCompare's "Open in <app>" button) and return the shop
        URL it asks to open. OUTBOUND_JS records the URL instead of opening a
        tab, so nothing pops up on the user's screen and the shop is never loaded."""
        self.outbound.clear()
        before = set(self.ctx.pages)
        try:
            self.page.evaluate("() => { window.__qcdhOut = null; }")
            click()
        except Exception as e:  # noqa: BLE001
            log.info("outbound click failed: %s", e)
            return None
        end = time.time() + timeout_s
        url = None
        while time.time() < end:
            try:
                url = self.page.evaluate("() => window.__qcdhOut")
            except PWError:
                url = None
            if url or self.outbound:
                break
            self.page.wait_for_timeout(200)
        for p in list(self.ctx.pages):  # fallback: a tab opened some other way
            if p not in before:
                try:
                    p.close()
                except Exception:  # noqa: BLE001
                    pass
        urls = [u for u in ([url] if url else []) + self.outbound if u and re.match(r"^https://", u)]
        return urls[0] if urls else None

    def screenshot(self, path) -> None:
        try:
            self.page.screenshot(path=str(path))
        except Exception as e:  # noqa: BLE001
            log.info("screenshot failed: %s", e)
