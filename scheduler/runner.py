"""Long-running service: APScheduler for scans + daily summary, Telegram
long-polling for commands in the main thread. Single instance enforced with
an OS file lock; scans never overlap."""
from __future__ import annotations

import html
import logging
import os
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from config import DATA_DIR, DB_PATH, IST, LOG_DIR, ensure_dirs, load_secrets, merged_config, running_in_ci
from database.db import Database, iso
from notifications.commands import COMMANDS, CommandHandler, daily_summary
from notifications.notifier import Notifier
from notifications.telegram import TelegramClient
from scanner.cap_scan import CatchaScanner
from scanner.scan import LocationScanner, ScanOutcome
from sites import CATCHAPRICE, QUICKCOMPARE, Site, site_for

log = logging.getLogger("runner")
STOP_FLAG = DATA_DIR / "stop.flag"
LOCK_FILE = DATA_DIR / "run.lock"


def setup_logging(verbose: bool = False, console: bool = True) -> None:
    ensure_dirs()
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = RotatingFileHandler(LOG_DIR / "deal_hunter.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if console and sys.stderr is not None:  # pythonw.exe has no console; CI logs are public
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


class SingleInstance:
    """OS file lock (Windows: msvcrt, elsewhere: fcntl); released when the process exits."""

    def __init__(self):
        self.fh = None

    def acquire(self) -> bool:
        ensure_dirs()
        self.fh = open(LOCK_FILE, "a+")
        try:
            self.fh.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.fh.close()
            self.fh = None
            return False
        self.fh.seek(0)
        self.fh.truncate()
        self.fh.write(str(os.getpid()))
        self.fh.flush()
        return True


# Minutes of each hour at which .github/workflows/hourly.yml is scheduled (cron, UTC).
CI_CRON_MINUTES_UTC = (23, 53)


def next_ci_run(now_utc: datetime) -> datetime:
    """Next scheduled GitHub run after `now_utc` (GitHub may start it later)."""
    base = now_utc.replace(second=0, microsecond=0)
    times = [base.replace(minute=m) + timedelta(hours=h) for h in (0, 1) for m in CI_CRON_MINUTES_UTC]
    return min(t for t in times if t > now_utc)


BLOCK_ROUNDS, BLOCK_UNTIL = "blocked_rounds", "blocked_until"


def block_keys(site: Site) -> tuple[str, str]:
    """Settings holding a site's block state: one site's refusals must not pause the other."""
    suffix = "" if site is QUICKCOMPARE else f":{site.id}"
    return BLOCK_ROUNDS + suffix, BLOCK_UNTIL + suffix


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def block_pause_minutes(rounds: int) -> int:
    """Pause after `rounds` consecutive refused rounds: 1 h, 2 h, then 4 h."""
    return 60 * 2 ** (min(max(rounds, 1), 3) - 1)


def chain_wait_seconds(started_utc: datetime, now_utc: datetime, interval_minutes: int = 30) -> int:
    """Seconds a finished GitHub run waits before starting the next one: runs start
    `interval_minutes` apart, or at once when this run took longer than that (waiting
    for the next fixed :23/:53 slot would leave locations unscanned for up to 30 min)."""
    return max(0, int((started_utc + timedelta(minutes=interval_minutes) - now_utc).total_seconds()))


LAST_ROUND = "last_round_started"
GAP_SLACK = timedelta(minutes=5)   # GitHub starts chained runs a little early or late


def scan_gap_minutes() -> int:
    """Minimum time between GitHub scan rounds (QCDH_SCAN_GAP_MINUTES; 0 = every run).
    Runs in between still answer Telegram commands and send the daily summary."""
    try:
        return max(0, int(os.environ.get("QCDH_SCAN_GAP_MINUTES", "0") or 0))
    except ValueError:
        return 0


class App:
    def __init__(self, mode: str = "service"):
        ensure_dirs()
        self.mode = mode            # "service" (long-running on the PC) | "ci" (one round per GitHub run)
        self.db = Database(DB_PATH)
        self.secrets = load_secrets()
        self.client = TelegramClient(self.secrets.bot_token, self.secrets.chat_id) if self.secrets.telegram_ready else None
        self.notifier = Notifier(self.client) if self.client else None
        self.scan_lock = threading.Lock()
        self.progress: dict = {"active": False}
        self.scheduler: BackgroundScheduler | None = None
        self.commands = CommandHandler(self)

    def cfg(self) -> dict:
        return merged_config(self.db.overrides())

    # ------------------------------------------------------------ scanning
    def _progress(self, loc_label: str):
        def f(step: str):
            self.progress.update(active=True, location=loc_label, step=step)
        return f

    def run_scans(self, trigger: str = "schedule", baseline: bool = False) -> list:
        cfg = self.cfg()
        if cfg["paused"] and trigger == "schedule":
            log.info("paused; skipping scheduled scan")
            return []
        if not self.scan_lock.acquire(blocking=False):
            log.info("scan already running; %s trigger skipped", trigger)
            return []
        try:
            site = site_for(cfg)
            until = self.db.get_setting(block_keys(site)[1])
            if trigger == "schedule" and until and utcnow() < datetime.fromisoformat(until):
                log.info("%s refused recent scans; scheduled scans paused until %s", site.name, until)
                return []
            locs = [loc for loc in cfg["locations"] if loc["enabled"]]
            self.progress = {"active": True, "location": ", ".join(l["label"] for l in locs), "step": "starting",
                             "since": iso()}
            if cfg["scanner"].get("parallel_locations", True):
                # One browser per location, all at the same time: a round takes as long as
                # its slowest location instead of the sum. Each browser keeps its own
                # throttle; the database and the (serialised) Telegram client are shared.
                with ThreadPoolExecutor(max_workers=max(1, len(locs)), thread_name_prefix="scan") as pool:
                    futures = [pool.submit(self._scan_location, cfg, loc, trigger, baseline) for loc in locs]
                    outs = [f.result() for f in futures]
            else:
                # One browser at a time; a refused connection ends the round (the next
                # location would be refused too, from the same network).
                outs = []
                for loc in locs:
                    outs.append(self._scan_location(cfg, loc, trigger, baseline))
                    if outs[-1].status == "blocked":
                        break
            self._record_block(outs, site)
            return outs
        finally:
            self.progress = {"active": False}
            self.scan_lock.release()

    def _record_block(self, outs: list, site: Site = QUICKCOMPARE) -> None:
        """Consecutive refused rounds pause scheduled scans (1 h, 2 h, then 4 h), so a
        blocked network is not asked again every 30 minutes. One notice when blocking
        starts and one when the site answers again."""
        rounds_key, until_key = block_keys(site)
        rounds = int(self.db.get_setting(rounds_key) or 0)
        if any(o.status == "blocked" for o in outs):
            rounds += 1
            pause = block_pause_minutes(rounds)
            until = utcnow() + timedelta(minutes=pause)
            self.db.set_setting(rounds_key, rounds)
            self.db.set_setting(until_key, until.isoformat(timespec="seconds"))
            log.warning("%s refused the scan (blocked round %d); pausing scheduled scans for %d min",
                        site.name, rounds, pause)
            if rounds == 1 and self.notifier:
                self.notifier.send_text(
                    f"⛔ <b>{site.name} is refusing this scanner's connection</b> (HTTP 403/429 — its network is blocked "
                    f"for now). Scans pause for {pause // 60} h, then for longer while it lasts; commands still work. "
                    "These are refused scans, not '0 deals'.")
        elif rounds and any(o.status in ("ok", "partial") for o in outs):
            self.db.set_setting(rounds_key, 0)
            self.db.set_setting(until_key, None)
            if self.notifier:
                self.notifier.send_text(f"✅ {site.name} is reachable again after {rounds} blocked round(s); "
                                        "scanning resumed.")

    def block_status_text(self) -> str:
        site = site_for(self.cfg())
        until = self.db.get_setting(block_keys(site)[1])
        if not until or utcnow() >= datetime.fromisoformat(until):
            return ""
        return (f"⛔ {site.name} refused recent scans; scheduled scans paused until "
                + datetime.fromisoformat(until).astimezone(IST).strftime("%I:%M %p IST"))

    def _scan_location(self, cfg: dict, loc: dict, trigger: str, baseline: bool) -> ScanOutcome:
        prev = self.db.last_scans(1, loc["id"])
        log.info("scan start: %s (%s)", loc["id"], trigger)
        try:
            scanner = CatchaScanner if site_for(cfg) is CATCHAPRICE else LocationScanner
            out = scanner(self.db, cfg, loc, trigger, self.notifier, self._progress(loc["label"]),
                                  baseline=baseline).run()
        except Exception as e:  # noqa: BLE001 - run() records its own failures; this is a last resort
            log.error("scan of %s crashed: %s", loc["id"], traceback.format_exc())
            out = ScanOutcome(0, loc["id"], "failed", error=f"{type(e).__name__}: {e}"[:300])
        log.info("scan end: %s -> %s, confirmed %d, promising %d, alerts %d, error=%s", loc["id"], out.status,
                 len(out.confirmed), len(out.promising), out.alerts_sent, out.error)
        self._health_notice(loc, out, prev[0] if prev else None, trigger)
        return out

    def _health_notice(self, loc, out, prev, trigger):
        if not self.notifier or out.status == "blocked":   # refused rounds: see _record_block
            return
        bad = out.status in ("failed", "location_failed")
        was_bad = prev is not None and prev["status"] in ("failed", "location_failed")
        if bad and (not was_bad or trigger == "telegram"):
            why = "location could not be verified — no alerts were sent" if out.status == "location_failed" else "scan failed"
            self.notifier.send_text(f"⚠️ <b>{loc['label']}</b>: {why}.\n{html.escape((out.error or '')[:300])}\n"
                                    "This is a failed scan, not '0 deals'.")
        elif not bad and was_bad:
            self.notifier.send_text(f"✅ <b>{loc['label']}</b>: scanning recovered ({out.status}).")
        elif trigger == "telegram" and not bad:
            self.notifier.send_text(f"✔️ Scan finished for <b>{loc['label']}</b>: {out.status}, "
                                    f"{len(out.confirmed)} confirmed, {len(out.promising)} promising, {out.alerts_sent} alerts.")

    def request_scan(self, trigger: str) -> str:
        if self.mode == "ci":
            return f"On GitHub a scan runs every 30 minutes by itself. {self.next_scan_text()}."
        if self.scan_lock.locked():
            p = self.progress
            return f"A scan is already running ({p.get('location')}: {p.get('step')})."
        threading.Thread(target=self.run_scans, args=(trigger,), name="manual-scan", daemon=True).start()
        return "🔄 Scan started. I'll report when it finishes."

    # ------------------------------------------------------------ schedule
    def start_scheduler(self, first_scan_now: bool = True):
        cfg = self.cfg()
        self.scheduler = BackgroundScheduler(timezone=IST)
        first = datetime.now(IST) + timedelta(seconds=10 if first_scan_now else cfg["scan_interval_minutes"] * 60)
        self.scheduler.add_job(self.run_scans, IntervalTrigger(minutes=cfg["scan_interval_minutes"], timezone=IST),
                               id="scan", next_run_time=first, max_instances=1, coalesce=True, misfire_grace_time=1800)
        hh, mm = (int(x) for x in cfg["daily_summary_time_ist"].split(":"))
        self.scheduler.add_job(self.send_summary, CronTrigger(hour=hh, minute=mm, timezone=IST), id="summary",
                               max_instances=1, coalesce=True, misfire_grace_time=3600)
        self.scheduler.start()

    def reschedule(self):
        if self.mode == "service" and self.scheduler:
            mins = self.cfg()["scan_interval_minutes"]
            self.scheduler.reschedule_job("scan", trigger=IntervalTrigger(minutes=mins, timezone=IST))

    def next_scan_text(self) -> str:
        if self.mode == "ci":
            nxt = next_ci_run(datetime.now(timezone.utc)).astimezone(IST)
            return "next GitHub run around " + nxt.strftime("%I:%M %p IST") + " (GitHub may start it late)"
        if not self.scheduler:
            return "scheduler not running"
        job = self.scheduler.get_job("scan")
        if not job or not job.next_run_time:
            return "not scheduled"
        return job.next_run_time.astimezone(IST).strftime("%d %b %I:%M %p IST")

    def send_summary(self):
        if self.notifier:
            self.notifier.send_text(daily_summary(self))

    def summary_due(self, now: datetime | None = None) -> bool:
        """For one-shot runs: the first run at/after the summary time each IST day."""
        now = (now or datetime.now(IST)).astimezone(IST)
        hh, mm = (int(x) for x in self.cfg()["daily_summary_time_ist"].split(":"))
        return (now.hour, now.minute) >= (hh, mm) and self.db.get_setting("last_summary_date") != now.date().isoformat()

    def handle_updates_once(self) -> int:
        """Answer every command waiting in Telegram (no long-polling)."""
        if not self.client:
            return 0
        offset = self.db.get_setting("tg_offset")
        try:
            updates = self.client.get_updates(offset, timeout=0)
        except Exception as e:  # noqa: BLE001
            log.warning("getUpdates failed: %s", self.client.redact(str(e)))
            return 0
        for u in updates:
            self.db.set_setting("tg_offset", u["update_id"] + 1)  # persist first: never answer an update twice
            reply = self.commands.handle(u)
            if reply:
                chat = str(u["message"]["chat"]["id"])
                for chunk in _chunks(reply):
                    self.client.send_message(chunk, chat_id=chat)
        return len(updates)

    def run_once(self, baseline: bool = False) -> list:
        """One GitHub Actions run: commands, one scan round, daily summary, commands, prune."""
        stale = self.db.mark_stale_running_scans()
        if stale:
            log.warning("%d scan(s) from a previous run were left running; marked failed", stale)
        if self.client:
            self.client.set_commands(COMMANDS)
        self.handle_updates_once()
        outcomes = []
        gap = scan_gap_minutes()
        last = self.db.get_setting(LAST_ROUND)
        due = datetime.fromisoformat(last) + timedelta(minutes=gap) - GAP_SLACK if gap and last else None
        started = utcnow()
        if due and started < due:
            log.info("no scan this run: scans are %d min apart; next one due after %s",
                     gap, (due + GAP_SLACK).astimezone(IST).strftime("%H:%M IST"))
        else:
            outcomes = self.run_scans("schedule", baseline=baseline)
            if outcomes:
                self.db.set_setting(LAST_ROUND, iso(started))
        if self.summary_due():
            self.send_summary()
            self.db.set_setting("last_summary_date", datetime.now(IST).date().isoformat())
        self.handle_updates_once()
        self.db.prune(self.cfg().get("storage", {}))
        return outcomes

    # ------------------------------------------------------------ polling
    def poll_forever(self):
        if not self.client:
            log.warning("Telegram not configured; commands disabled. Waiting for stop flag.")
            while not STOP_FLAG.exists():
                time.sleep(5)
            return
        self.client.set_commands(COMMANDS)
        offset = self.db.get_setting("tg_offset")
        backoff = 5
        while not STOP_FLAG.exists():
            try:
                updates = self.client.get_updates(offset, timeout=25)
                backoff = 5
            except Exception as e:  # noqa: BLE001
                log.warning("getUpdates failed: %s", self.client.redact(str(e)))
                time.sleep(backoff)
                backoff = min(backoff * 2, 300)
                continue
            for u in updates:
                offset = u["update_id"] + 1
                self.db.set_setting("tg_offset", offset)  # persist first: never answer an update twice
                reply = self.commands.handle(u)
                if reply:
                    chat = str(u["message"]["chat"]["id"])
                    for chunk in _chunks(reply):
                        self.client.send_message(chunk, chat_id=chat)

    def serve(self, first_scan_now: bool = True):
        STOP_FLAG.unlink(missing_ok=True)
        stale = self.db.mark_stale_running_scans()
        if stale:
            log.warning("%d scan(s) from a previous run were left running; marked failed", stale)
        self.start_scheduler(first_scan_now)
        log.info("service started; next scan %s", self.next_scan_text())
        try:
            self.poll_forever()
        finally:
            log.info("stopping")
            if self.scheduler:
                self.scheduler.shutdown(wait=False)
            STOP_FLAG.unlink(missing_ok=True)


def _chunks(text: str, size: int = 3900):
    lines, cur = text.split("\n"), ""
    for ln in lines:
        if len(cur) + len(ln) + 1 > size:
            yield cur
            cur = ""
        cur += ln + "\n"
    if cur.strip():
        yield cur
