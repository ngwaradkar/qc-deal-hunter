"""Telegram command handling, restricted to the configured chat and user ids."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone

from config import IST, PLATFORM_DISPLAY, canonical_platform, enabled_platforms
from intelligence.deal_types import load_types, required_drop
from intelligence.feedback import prefs_from_votes
from notifications.formatting import deal_line, esc, ist, plat, rs

log = logging.getLogger("notifications.commands")

COMMANDS = [
    ("start", "Intro and help"), ("deals", "Current confirmed deals"), ("top3", "Top 3 confirmed deals"),
    ("scan", "Run a scan now"), ("status", "Scanner health and last scans"), ("history", "Price history: /history amul ghee"),
    ("location", "Locations: /location, /location enable|disable <id>"), ("threshold", "Deal levels by product type; /threshold 75 sets electronics & other"),
    ("interval", "Show/set scan interval minutes: /interval 60"), ("platforms", "Show/toggle: /platforms disable zepto"),
    ("feedback", "Your 👍/👎 on alerts and muted products"), ("unmute", "Alert a muted product again: /unmute 1"),
    ("pause", "Pause scheduled scans"), ("resume", "Resume scheduled scans"), ("help", "List commands"),
]
FEEDBACK_TAP = re.compile(r"fb:([+-]):(\d+)")


def authorized(update: dict, chat_id: str | None, allowed_users: frozenset[str]) -> bool:
    """A command message, or a button tap on one of the bot's messages, from the configured chat."""
    tap = update.get("callback_query")
    msg = (tap.get("message") if tap else update.get("message")) or {}
    chat = str((msg.get("chat") or {}).get("id", ""))
    user = str(((tap or msg).get("from") or {}).get("id", ""))
    if not chat_id or chat != str(chat_id):
        return False
    return (not allowed_users) or user in allowed_users


def parse_command(text: str) -> tuple[str, list[str]]:
    parts = (text or "").strip().split()
    if not parts or not parts[0].startswith("/"):
        return "", []
    cmd = parts[0][1:].split("@", 1)[0].lower()
    return cmd, parts[1:]


class CommandHandler:
    def __init__(self, app):
        self.app = app

    def handle(self, update: dict) -> str | None:
        if not authorized(update, self.app.secrets.chat_id, self.app.secrets.allowed_user_ids):
            msg = update.get("message") or {}
            log.warning("ignored message from unauthorized chat=%s user=%s",
                        (msg.get("chat") or {}).get("id"), (msg.get("from") or {}).get("id"))
            return None
        if update.get("callback_query"):
            self._on_tap(update["callback_query"])
            return None
        cmd, args = parse_command((update.get("message") or {}).get("text", ""))
        if not cmd:
            return None
        fn = getattr(self, f"cmd_{cmd}", None)
        if fn is None:
            return "Unknown command. Send /help."
        try:
            return fn(args)
        except Exception as e:  # noqa: BLE001
            log.exception("command %s failed", cmd)
            return f"Command failed: {esc(e)}"

    # ------------------------------------------------------------------ 👍/👎
    def _on_tap(self, tap: dict) -> None:
        m = FEEDBACK_TAP.fullmatch(tap.get("data") or "")
        client = self.app.client
        if not m or client is None:
            return
        vote, alert_id = (1 if m[1] == "+" else -1), int(m[2])
        a = self.app.db.record_feedback(alert_id, vote)
        if a is None:
            client.answer_callback(tap["id"], "That alert is no longer on record.")
            return
        name = a["name"] or "this product"
        client.answer_callback(tap["id"], (f"👍 Noted: deals like {name} will come first."[:200] if vote > 0 else
                                           f"👎 Noted: I won't alert {name} again unless it drops below "
                                           f"{rs(a['price'])}."[:200]))
        msg = tap.get("message") or {}
        if msg.get("chat") and msg.get("message_id"):
            rows = [row for row in (msg.get("reply_markup") or {}).get("inline_keyboard", [])
                    if not any(str(b.get("callback_data", "")).startswith("fb:") for b in row)]
            rows.append([{"text": "👍 Liked ✓" if vote > 0 else "👍", "callback_data": f"fb:+:{alert_id}"},
                         {"text": "👎 Not for me ✓" if vote < 0 else "👎", "callback_data": f"fb:-:{alert_id}"}])
            client.set_buttons(msg["chat"]["id"], msg["message_id"], {"inline_keyboard": rows})

    def cmd_feedback(self, args):
        muted = self.app.db.muted_products()
        prefs = prefs_from_votes(self.app.db.latest_votes())
        lines = ["<b>👍/👎 feedback</b> (discount levels are never changed by it)"]
        liked = [f"{esc(v)} ({k})" for (k, v), n in sorted(prefs.items()) if n > 0]
        disliked = [f"{esc(v)} ({k})" for (k, v), n in sorted(prefs.items()) if n < 0]
        lines.append("Shown first: " + (", ".join(liked) or "nothing yet"))
        lines.append("Shown last: " + (", ".join(disliked) or "nothing yet"))
        lines.append("\n<b>Muted products</b> (alerted again only when cheaper):" if muted else "\nNo muted products.")
        lines += [f"{i}. {esc(r['brand'] + ' ' if r['brand'] else '')}{esc(r['name'])} — muted at {rs(r['price'])}"
                  for i, r in enumerate(muted, 1)]
        if muted:
            lines.append("Send /unmute &lt;number&gt; to alert one again.")
        return "\n".join(lines)

    def cmd_unmute(self, args):
        muted = self.app.db.muted_products()
        if not args or not args[0].isdigit() or not 1 <= int(args[0]) <= len(muted):
            return "Send /unmute &lt;number&gt; with a number from /feedback." if muted else "No muted products."
        r = muted[int(args[0]) - 1]
        self.app.db.unmute(r["product_key"])
        return f"🔔 Unmuted {esc(r['name'])}: it can be alerted again."

    # ------------------------------------------------------------------
    def cmd_start(self, args):
        return ("👋 <b>QuickCompare Deal Hunter</b>\nI watch QuickCompare for verified deals and alert you here. "
                "A deal's level depends on the product type:\n" + self._levels() + "\n\n"
                "Delivery fees and the final payable amount are not shown by QuickCompare.\n\n" + self.cmd_help(args))

    def _levels(self) -> str:
        cfg = self.app.cfg()
        return "\n".join(f"• {esc(t.label)}: {t.good:g}% off MRP (hot {t.hot:g}%, steal {t.steal:g}%)"
                         + (f", and ≥{drop:g}% below its usual price" if (drop := required_drop(t, cfg)) else "")
                         for t in load_types(cfg))

    def cmd_help(self, args):
        return "\n".join(f"/{c} — {esc(d)}" for c, d in COMMANDS)

    def _latest(self, status: str, limit: int):
        cfg = self.app.cfg()
        out = []
        for loc in cfg["locations"]:
            scan = self.app.db.latest_ok_scan(loc["id"])
            if not scan:
                continue
            for r in self.app.db.deals_for_scan(scan["id"], status):
                out.append((r["score"] or 0, r, loc["label"], scan))
        out.sort(key=lambda x: -x[0])
        return out[:limit]

    def cmd_deals(self, args):
        rows = self._latest("confirmed", 10)
        prom = self._latest("promising", 5)
        lines = ["<b>✅ Confirmed deals (latest successful scan per location)</b>"]
        lines += [deal_line(i, r, lbl) for i, (_, r, lbl, _) in enumerate(rows, 1)] or ["None right now."]
        lines += ["", "<b>⏳ Promising — awaiting history (not confirmed)</b>"]
        lines += [deal_line(i, r, lbl) for i, (_, r, lbl, _) in enumerate(prom, 1)] or ["None."]
        lines.append("\n" + self._freshness_note())
        return "\n".join(lines)

    def cmd_top3(self, args):
        rows = self._latest("confirmed", 3)
        if not rows:
            return "No confirmed deals in the latest successful scans.\n" + self._freshness_note()
        return "<b>🏆 Top 3</b>\n" + "\n".join(deal_line(i, r, lbl) for i, (_, r, lbl, _) in enumerate(rows, 1))

    def _freshness_note(self):
        parts = []
        for loc in self.app.cfg()["locations"]:
            if not loc["enabled"]:
                continue
            last = self.app.db.last_scans(1, loc["id"])
            if last:
                parts.append(f"{esc(loc['label'])}: last scan {last[0]['status'].upper()} at {ist(last[0]['started_at'])}")
            else:
                parts.append(f"{esc(loc['label'])}: no scans yet")
        return "\n".join(parts)

    def cmd_scan(self, args):
        return self.app.request_scan("telegram")

    def cmd_status(self, args):
        cfg = self.app.cfg()
        lines = [f"<b>📊 Status</b> — {'⏸ PAUSED' if cfg['paused'] else '▶️ running'}",
                 f"Deal levels: " + ", ".join(f"{esc(t.label)} {t.good:g}%" for t in load_types(cfg))
                 + f" · Interval: {cfg['scan_interval_minutes']} min",
                 f"Platforms: {', '.join(plat(p) for p in sorted(enabled_platforms(cfg)))}",
                 f"Next scan: {self.app.next_scan_text()}"]
        if blocked := self.app.block_status_text():
            lines.append(blocked)
        prog = self.app.progress
        if prog.get("active"):
            lines.append(f"🔄 Scanning {esc(prog.get('location'))}: {esc(prog.get('step'))} (since {ist(prog.get('since'))})")
        for loc in cfg["locations"]:
            lines.append(f"\n📍 <b>{esc(loc['label'])}</b> ({'enabled' if loc['enabled'] else 'disabled'})")
            for s in self.app.db.last_scans(3, loc["id"]):
                lines.append(f"• #{s['id']} {s['status'].upper()} {ist(s['started_at'])} · obs {s['observations']} · "
                             f"cats {s['categories_ok']}✓/{s['categories_failed']}✗ · confirmed {s['deals_confirmed']} · "
                             f"promising {s['deals_promising']} · alerts {s['alerts_sent']}"
                             + (f"\n   ⚠️ {esc(s['error'][:160])}" if s["error"] else ""))
            last = self.app.db.last_scans(1, loc["id"])
            if last and last[0]["candidates"] is not None:
                s = last[0]
                lines.append(f"   Candidates {s['candidates']}: verified {s['candidates_verified']} · unchanged "
                             f"{s['skipped_unchanged']} · no genuine drop {s['prescreened']} · deferred {s['deferred']}"
                             + (f" · not found in list {s['not_found']}" if s["not_found"] else ""))
            if last:
                ps = self.app.db.platform_status_for_scan(last[0]["id"])
                if ps:
                    lines.append("   Apps: " + ", ".join(f"{plat(p['platform'])} {'✓' if p['available'] else '✗'}"
                                                         f" ({esc(p['delivery_text'])})" for p in ps))
        return "\n".join(lines)

    def cmd_history(self, args):
        if not args:
            return "Usage: /history <product words>, e.g. /history amul ghee"
        rows = self.app.db.search_products(" ".join(args))
        if not rows:
            return "No stored observations match that."
        cfg = self.app.cfg()
        labels = {l["id"]: l["label"] for l in cfg["locations"]}
        out = []
        from intelligence import history
        now = datetime.now(timezone.utc)
        for r in rows[:5]:
            prior = [dict(x) for x in self.app.db.history(r["location_id"], r["platform"], r["product_key"], 10 ** 12)]
            h = history.compute(prior, None, now, cfg["history"]["min_observations"], cfg["history"]["min_span_hours"])
            out.append(f"<b>{esc(r['name'])}</b> ({esc(r['pack_raw'])}) — {plat(r['platform'])}, {esc(labels.get(r['location_id']))}\n"
                       f"  last {rs(h.previous)} · low {rs(h.lowest)} · high {rs(h.highest)} · 7d med {rs(h.median_7d)} · "
                       f"30d med {rs(h.median_30d)} · {h.count} scans · {esc(h.note)}")
        return "\n".join(out)

    def cmd_location(self, args):
        cfg = self.app.cfg()
        if len(args) >= 2 and args[0] in ("enable", "disable"):
            ids = {l["id"]: l for l in cfg["locations"]}
            if args[1] not in ids:
                return f"Unknown location id. Known: {', '.join(ids)}"
            if args[0] == "enable" and ids[args[1]].get("pending_confirmation"):
                return f"⚠️ {esc(ids[args[1]]['pending_confirmation'])}"
            self.app.db.update_overrides(location_enabled={args[1]: args[0] == "enable"})
            return f"Location {args[1]} {args[0]}d."
        lines = ["<b>📍 Locations</b>"]
        for loc in cfg["locations"]:
            last = self.app.db.last_scans(1, loc["id"])
            v = ("verified ✅" if last and last[0]["location_verified"] else "not verified ❌") if last else "never scanned"
            lines.append(f"• <code>{loc['id']}</code> — {esc(loc['label'])} — {'enabled' if loc['enabled'] else 'disabled'} — {v}"
                         f"\n  QuickCompare place: {esc(loc['expected_formatted_address'])}")
        return "\n".join(lines)

    def cmd_threshold(self, args):
        if not args:
            return ("<b>Deal levels</b> (Good, % off MRP)\n" + self._levels()
                    + "\nSet electronics &amp; other with /threshold 75")
        try:
            v = float(args[0])
        except ValueError:
            return "Please give a number, e.g. /threshold 75"
        if not 1 <= v <= 99:
            return "Threshold must be between 1 and 99."
        self.app.db.update_overrides(threshold_percent=v)
        return f"Electronics &amp; other level set to {v:g}%. Other product types keep their own levels."

    def cmd_interval(self, args):
        if getattr(self.app, "mode", "service") == "ci":
            return ("On GitHub the schedule is fixed: every hour (.github/workflows/hourly.yml). "
                    f"{self.app.next_scan_text()}.")
        if not args:
            return f"Scan interval: {self.app.cfg()['scan_interval_minutes']} minutes. Set with /interval 60"
        try:
            v = int(args[0])
        except ValueError:
            return "Please give minutes, e.g. /interval 60"
        if not 20 <= v <= 1440:
            return "Interval must be 20–1440 minutes (be gentle with QuickCompare)."
        self.app.db.update_overrides(scan_interval_minutes=v)
        self.app.reschedule()
        return f"Scan interval set to {v} minutes. Next scan: {self.app.next_scan_text()}"

    def cmd_platforms(self, args):
        cfg = self.app.cfg()
        if len(args) >= 2 and args[0] in ("enable", "disable"):
            pid = canonical_platform(" ".join(args[1:])) or " ".join(args[1:]).lower()
            if pid not in cfg["platforms"]:
                return f"Unknown platform. Known: {', '.join(cfg['platforms'])}"
            if pid in cfg.get("hard_excluded_platforms", []):
                return f"{plat(pid)} is excluded by configuration."
            self.app.db.update_overrides(platforms={pid: args[0] == "enable"})
            return f"{plat(pid)} {args[0]}d."
        on = enabled_platforms(cfg)
        return "<b>Platforms</b>\n" + "\n".join(
            f"{'✅' if p in on else '⛔'} {PLATFORM_DISPLAY.get(p, p)} (<code>{p}</code>)" for p in cfg["platforms"])

    def cmd_pause(self, args):
        self.app.db.update_overrides(paused=True)
        return "⏸ Scheduled scans paused. /resume to continue."

    def cmd_resume(self, args):
        self.app.db.update_overrides(paused=False)
        return "▶️ Scheduled scans resumed."


def daily_summary(app) -> str:
    now_ist = datetime.now(IST)
    start = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)
    s_utc, e_utc = start.astimezone(timezone.utc).isoformat(timespec="seconds"), datetime.now(timezone.utc).isoformat(timespec="seconds")
    scans = app.db.scans_between(s_utc, e_utc)
    obs = app.db.count_observations_between(s_utc, e_utc)
    confirmed = app.db.deals_between(s_utc, e_utc, "confirmed")
    promising = app.db.deals_between(s_utc, e_utc, "promising")
    alerts = [a for a in app.db.alerts_between(s_utc, e_utc) if a["status"] in ("sent", "uncertain")]
    labels = {l["id"]: l["label"] for l in app.cfg()["locations"]}
    by_status: dict[str, int] = {}
    for s in scans:
        by_status[s["status"]] = by_status.get(s["status"], 0) + 1
    failed = sum(v for k, v in by_status.items() if k in ("failed", "location_failed", "blocked"))
    lines = [f"<b>🌙 Daily summary — {now_ist.strftime('%d %b %Y')}</b>",
             f"Scans: {len(scans)} (" + ", ".join(f"{k} {v}" for k, v in sorted(by_status.items())) + ")" if scans else "Scans: none today ⚠️",
             f"Observations: {obs['n']} · products: {obs['p']} · categories: {obs['cats']}"]
    if failed:
        lines.append(f"⚠️ Failed scans: {failed} — results from those scans are unknown, not '0 deals'.")
    uniq = {}
    for r in confirmed:
        k = (r["product_key"], r["platform"], r["location_id"])
        if k not in uniq or (r["score"] or 0) > (uniq[k]["score"] or 0):
            uniq[k] = r
    best = sorted(uniq.values(), key=lambda r: -(r["score"] or 0))
    lines.append(f"Confirmed deals: {len(best)} · promising (awaiting history): {len({(r['product_key'], r['platform']) for r in promising})} · alerts sent: {len(alerts)}")
    if best:
        mx = max(best, key=lambda r: r["discount_pct"] or 0)
        sv = max(best, key=lambda r: (r["mrp"] or 0) - (r["price"] or 0))
        lines.append(f"Max discount: {mx['discount_pct']:.0f}% ({esc(mx['name'])}) · max savings: {rs(sv['mrp'] - sv['price'])} ({esc(sv['name'])})")
        lines.append("<b>Top 3</b>")
        lines += [deal_line(i, r, labels.get(r["location_id"], r["location_id"])) for i, r in enumerate(best[:3], 1)]
        pc: dict[str, int] = {}
        lc: dict[str, int] = {}
        for r in best:
            pc[plat(r["platform"])] = pc.get(plat(r["platform"]), 0) + 1
            lc[labels.get(r["location_id"], r["location_id"])] = lc.get(labels.get(r["location_id"], r["location_id"]), 0) + 1
        lines.append("Per platform: " + ", ".join(f"{k} {v}" for k, v in pc.items()))
        lines.append("Per location: " + ", ".join(f"{esc(k)} {v}" for k, v in lc.items()))
    health = "✅ healthy" if scans and not failed else ("⚠️ degraded" if scans else "❌ no scans")
    lines.append(f"Health: {health}")
    return "\n".join(lines)
