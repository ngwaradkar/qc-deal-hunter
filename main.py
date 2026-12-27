"""QuickCompare Autonomous Telegram Deal Hunter - entry point.

  python main.py serve            run the service (scheduler + Telegram commands)
  python main.py scan-once        run one scan of all enabled locations now
  python main.py run-once         one GitHub Actions round: commands, scans, alerts, daily summary
  python main.py find-chat-id     show your Telegram chat id (after sending /start to the bot)
  python main.py test-telegram    verify the bot token/chat id and send a test message
  python main.py check            environment self-check (no secrets printed)
  python main.py locate "query"   list QuickCompare location suggestions and their place ids
  python main.py status           print the /status text
  python main.py summary [--send] print (or send) today's summary
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import BASE_DIR, DATA_DIR, DB_PATH, load_secrets, running_in_ci  # noqa: E402
from database.old_prices import import_old_prices  # noqa: E402
from scheduler.runner import App, SingleInstance, setup_logging  # noqa: E402


def cmd_serve(args):
    lock = SingleInstance()
    if not lock.acquire():
        print("Another instance is already running.")
        return 0
    App().serve(first_scan_now=not args.no_initial_scan)
    return 0


def cmd_scan_once(args):
    lock = SingleInstance()
    if not lock.acquire():
        print("The service is running; use /scan in Telegram instead.")
        return 1
    app = App()
    app.db.mark_stale_running_scans()
    if args.location:
        cfg = app.cfg()
        for loc in cfg["locations"]:
            loc["enabled"] = loc["id"] == args.location
        app.cfg = lambda: cfg  # type: ignore[method-assign]
    if args.no_alerts:
        app.notifier = None
    outs = app.run_scans("manual")
    for o in outs:
        print(f"scan #{o.scan_id} {o.location_id}: {o.status} confirmed={len(o.confirmed)} "
              f"promising={len(o.promising)} alerts={o.alerts_sent} error={o.error}")
    return 0 if outs and all(o.status in ("ok", "partial") for o in outs) else 2


def cmd_test_telegram(args):
    s = load_secrets()
    if not s.telegram_ready:
        print("TELEGRAM_BOT_TOKEN and/or TELEGRAM_CHAT_ID missing in .env")
        return 1
    from notifications.telegram import TelegramClient
    c = TelegramClient(s.bot_token, s.chat_id)
    me = c.get_me()
    if not me.get("ok"):
        print("Bot token rejected by Telegram:", me.get("description"))
        return 1
    print("Bot OK:", "@" + me["result"].get("username", "?"))
    r = c.send_message("✅ <b>QuickCompare Deal Hunter</b> is connected.\nSend /help to see commands.")
    print("Test message:", r.status, r.error or "")
    return 0 if r.status == "sent" else 1


def cmd_find_chat_id(args):
    """Print the chat ids of people who recently messaged the bot (send it /start first)."""
    s = load_secrets()
    if not s.bot_token:
        print("Put TELEGRAM_BOT_TOKEN in .env first.")
        return 1
    from notifications.telegram import TelegramClient
    c = TelegramClient(s.bot_token, s.chat_id or "")
    seen = {}
    for u in c.get_updates(None, timeout=0):
        m = u.get("message") or {}
        ch, fr = m.get("chat") or {}, m.get("from") or {}
        if ch.get("id"):
            seen[ch["id"]] = (ch.get("type"), fr.get("first_name"), fr.get("id"))
    if not seen:
        print("No messages yet. Open your bot in Telegram, send /start, then run this again.")
        return 1
    for cid, (typ, name, uid) in seen.items():
        print(f"chat id {cid} ({typ}) from {name} (user id {uid})")
    print("Copy your chat id into TELEGRAM_CHAT_ID in .env")
    return 0


def cmd_check(args):
    ok = True
    edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    edge2 = Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")
    print("Microsoft Edge:", "found" if edge.exists() or edge2.exists() else "MISSING")
    ok &= edge.exists() or edge2.exists()
    from scanner import robots
    try:
        allowed = all(robots.check(p) for p in ("/", "/deals", "/c/milk?sort=discount_high_low", "/p/x",
                                                    "/search-results?q=curd&sort=discount_high_low"))
        from config import load_static_config
        from scanner.catchaprice import HOME, list_path
        from sites import CATCHAPRICE
        paths = [HOME, HOME + "/product/1", *(list_path(e) for e in load_static_config()["catchaprice"]["lists"])]
        allowed = allowed and all(robots.check(p, CATCHAPRICE.base) for p in paths)
        print("robots.txt allows scanned paths:", allowed)
        ok &= allowed
    except Exception as e:  # noqa: BLE001
        print("robots.txt check failed:", e)
        ok = False
    s = load_secrets()
    print(".env:", "present" if (BASE_DIR / ".env").exists() else "missing",
          "| bot token set:", bool(s.bot_token), "| chat id set:", bool(s.chat_id))
    print("Database:", DB_PATH)
    return 0 if ok else 1


def cmd_locate(args):
    from playwright.sync_api import sync_playwright
    from scanner import location
    tmp = Path(tempfile.mkdtemp(prefix="qcdh_locate_"))
    try:
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(str(tmp), headless=False, channel="msedge",
                                                       args=["--start-minimized"], viewport={"width": 1280, "height": 900})
            page = ctx.pages[0]
            page.goto("https://quickcompare.in/", wait_until="domcontentloaded")
            page.wait_for_timeout(4000)
            sugg = location.list_suggestions(page, args.query)
            page.keyboard.press("Escape")
            for i, (t, sub) in enumerate(sugg):
                page.goto("https://quickcompare.in/", wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                location.choose(page, args.query, i)
                geo, title = location.read_state(page)
                print(f"[{i}] {t} | {sub}\n     -> {geo}")
            ctx.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


def cmd_status(args):
    print(App().commands.cmd_status([]))
    return 0


def cmd_summary(args):
    from notifications.commands import daily_summary
    app = App()
    text = daily_summary(app)
    print(text)
    if args.send and app.notifier:
        print(app.notifier.send_text(text))
    return 0


def cmd_run_once(args):
    """One round for a scheduled CI job. Console output is deliberately minimal and
    free of personal details (CI logs can be public); details go to Telegram."""
    lock = SingleInstance()
    if not lock.acquire():
        print("Another instance is already running.")
        return 0
    app = App(mode="ci")
    try:
        added = import_old_prices(app.db, DATA_DIR / "old_prices.json", [loc["id"] for loc in app.cfg()["locations"]])
        if added:
            print(f"{added} old prices added to the history")
    except Exception as e:  # noqa: BLE001 - scans work without them
        print(f"old prices not added: {type(e).__name__}")
    try:
        outcomes = app.run_once(baseline=args.baseline)
    except Exception as e:  # noqa: BLE001
        print(f"run failed: {type(e).__name__}")
        return 1
    finally:
        app.db.vacuum()
    for i, o in enumerate(outcomes, 1):
        print(f"location {i}: {o.status}, {len(o.confirmed)} qualifying deals, {o.alerts_sent} alerts sent ({o.alerts_with_photo} with photo)")
    if not outcomes:
        print("no scan this run (waiting for the 2-hour gap, paused, or no enabled locations)")
    return 0 if all(o.status in ("ok", "partial") for o in outcomes) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("serve"); p.add_argument("--no-initial-scan", action="store_true")
    p = sub.add_parser("scan-once"); p.add_argument("--location"); p.add_argument("--no-alerts", action="store_true")
    sub.add_parser("test-telegram")
    sub.add_parser("find-chat-id")
    sub.add_parser("check")
    p = sub.add_parser("locate"); p.add_argument("query")
    sub.add_parser("status")
    p = sub.add_parser("summary"); p.add_argument("--send", action="store_true")
    p = sub.add_parser("run-once"); p.add_argument("--baseline", action="store_true",
                                                   help="record current deals as already alerted (first run on a new host)")
    args = ap.parse_args(argv)
    setup_logging(args.verbose, console=not running_in_ci())
    fn = {"serve": cmd_serve, "scan-once": cmd_scan_once, "test-telegram": cmd_test_telegram, "find-chat-id": cmd_find_chat_id, "check": cmd_check,
          "locate": cmd_locate, "status": cmd_status, "summary": cmd_summary,
          "run-once": cmd_run_once}.get(args.cmd or "serve")
    if args.cmd is None:
        args.no_initial_scan = False
    return fn(args)


if __name__ == "__main__":
    sys.exit(main())
