"""Scan of one location on Catch-A-Price: fixed category lists -> our own price
history and deal rules -> product-page check -> alerts.

The main lists are read in every scan and the others take turns, so that history builds up for all. Unlike QuickCompare this site
shows no usable per-shop price history, so only our own observations can prove a drop."""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timezone

from database.db import iso
from intelligence import dedup
from scanner import catchaprice as cap
from scanner.browser import BrowserSession, ScanAborted
from scanner.scan import CAP_PREFIX, OBS_FIELDS, LocationDrift, LocationScanner
from sites import CATCHAPRICE

log = logging.getLogger("scanner.cap_scan")
EMPTY_LISTS_LIMIT = 3


class PageChanged(RuntimeError):
    """Several lists in a row showed no products: the site or its layout changed."""


class CatchaScanner(LocationScanner):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.ccfg = self.cfg["catchaprice"]
        self.lists_read: set[str] = set()
        self.loads = 0                      # list loads: a page or a scroll for more counts as one

    # ------------------------------------------------------------ site-specific steps
    def _session(self, deadline: float):
        scfg = {**self.scfg, "min_navigation_interval_seconds": self.ccfg["min_interval_seconds"]}
        return BrowserSession(self.loc["id"], scfg, deadline, site=CATCHAPRICE)

    def _ensure_location(self, s):
        return cap.ensure_place(s, self.loc)

    def _verify_location(self, s):
        return cap.verify_place(s.page, self.loc)

    def _owns_key(self, key: str) -> bool:
        return key.startswith(CAP_PREFIX)

    def _muted(self, c: dict) -> bool:
        """👎 covers the product at every shop: the same product page here (and not
        another model on it), or the same name."""
        if super()._muted(c):
            return True
        fam = dedup.family(c.get("brand"), c.get("name"))
        return any(cap.same_model(m["name"], c["name"])
                   and (dedup.same_family(fam, dedup.family(m["brand"], m["name"]))
                        or (c.get("qc_path") and self.db.get_product_path(m["product_key"]) == c["qc_path"]))
                   for m in self.db.muted_products())

    def _was_looked_for(self, pk_plat: str) -> bool:
        if pk_plat in self.keys_seen:
            return True
        key, platform = pk_plat.rsplit("|", 1)
        last = self.db.latest_observation(self.loc["id"], platform, key)
        unread = {e["name"] for e in self.ccfg["lists"]} - self.lists_read
        return last is None or last["category"] not in unread

    # ------------------------------------------------------------ lists
    def _todays_lists(self) -> list[dict]:
        """The lists of this scan, in configured order: every fixed one, and of those that take turns
        (`"turns": true`) the ones not read for longest, as many as the remaining loads allow."""
        lists = self.ccfg["lists"]
        last = self.db.last_list_reads(self.loc["id"])
        room = self.ccfg["max_list_loads"] - sum(e["loads"] for e in lists if not e.get("turns"))
        chosen = set()
        for e in sorted((e for e in lists if e.get("turns")), key=lambda e: last.get(e["name"], 0)):
            if e["loads"] <= room:
                room -= e["loads"]
                chosen.add(e["name"])
        return [e for e in lists if not e.get("turns") or e["name"] in chosen]

    def _collect(self, s) -> bool:
        empty = 0
        seen: set[str] = set()
        shops: Counter = Counter()
        for entry in self._todays_lists():
            if self.loads >= self.ccfg["max_list_loads"]:
                break
            self.progress(f"category: {entry['name']}")
            path = cap.list_path(entry)
            try:
                rows = self._read_list(s, path, entry["loads"])
            except ScanAborted:
                raise
            except Exception as e:  # noqa: BLE001 - one unreadable list must not end the scan
                log.warning("list %s failed: %s", entry["name"], str(e).splitlines()[0][:150])
                rows = []
                self.cat_failed += 1
                self.db.add_scan_category(self.scan_id, category=entry["name"], source="category", url=path,
                                          status="failed", error=str(e).splitlines()[0][:300])
            else:
                self.cat_ok += bool(rows)
                self.cat_failed += not rows
                self.db.add_scan_category(self.scan_id, category=entry["name"], source="category", url=path,
                                          status="ok" if rows else "empty", rows_seen=len(rows),
                                          groups_seen=len({r["title"] for r in rows}))
            empty = 0 if rows else empty + 1
            if empty >= EMPTY_LISTS_LIMIT:
                raise PageChanged(f"{empty} lists in a row showed no products; the site or the connection "
                                  "may have changed")
            if not rows:
                continue        # possibly left on a browser error page: the next list opens a new one
            self._check_location(s)
            self.lists_read.add(entry["name"])
            self._judge(s, entry, path, [r for r in rows if r["product_key"] not in seen])
            shops.update(r["platform"] for r in rows if r["product_key"] not in seen)
            seen |= {r["product_key"] for r in rows}
        # Only shops that showed prices are listed: one that did not may just be missing for the moment.
        self.db.add_platform_status(self.scan_id, self.loc["id"], [
            {"platform": p, "available": True, "delivery_text": f"{n} offers", "results_count": n}
            for p, n in shops.most_common()])
        cap.open_page(s, cap.HOME)
        return True

    def _read_list(self, s, path: str, loads: int) -> list[dict]:
        page = cap.open_page(s, path, settle_ms=1500)
        self.loads += 1
        self._wait_cards(s, 0)
        for _ in range(loads - 1):
            if self.loads >= self.ccfg["max_list_loads"]:
                break
            before = page.locator(cap.CARD).count()
            if not before:
                break
            s.check_deadline()
            s.throttle()
            self.loads += 1
            page.locator(cap.CARD).last.scroll_into_view_if_needed()
            page.mouse.wheel(0, 1500)
            if not self._wait_cards(s, before):
                break                       # the end of the list
        raws = page.evaluate(cap.CARDS_JS)
        return [r for raw in raws for r in cap.parse_card(raw, self.cfg["verification"]["min_name_similarity"])]

    def _wait_cards(self, s, more_than: int) -> bool:
        """Wait for more cards than before, then for late prices to settle."""
        for _ in range(12):
            s.page.wait_for_timeout(1000)
            cap.stop_if_refused(s.page, s.refused)
            if s.page.locator(cap.CARD).count() > more_than:
                s.page.wait_for_timeout(1500)
                return True
        return False

    # ------------------------------------------------------------ judging
    def _judge(self, s, entry: dict, path: str, rows: list[dict]) -> None:
        """Store each offer once, then open the product page of those that qualify."""
        now = datetime.now(timezone.utc)
        ready = []
        for r in rows:
            if r["platform"] not in self.enabled or not r["name_verified"]:
                continue
            c = {**r, "category": entry["name"], "source": "category", "observed_at": iso(), "qc_path": None,
                 "url": None, "card_pack_raw": None}
            c["observation_id"] = self.record({k: c[k] for k in c if k in OBS_FIELDS})
            # Judged as if its product page had been read, so that "no history yet" is told apart
            # from "qualifies"; only the latter needs (and gets) the page check before any alert.
            c.update(verified_product_page=True, url=CATCHAPRICE.product_prefix)
            k, d, _, _ = self._evaluate(c, now)
            if d.status in ("confirmed", "promising"):
                self.cov["candidates"] += 1
            # A deal that would not be sent again (already alerted, or disliked) needs no page check.
            state = self.db.get_alert_state(k)
            if d.status == "confirmed" and not self._muted(c) and dedup.should_alert(
                    dict(state) if state else None, c["price"], now, self.cfg)[0]:
                c.update(verified_product_page=False, url=None)
                ready.append((d.score, c))
            self.product_obs.append(c)
        for _, c in sorted(ready, key=lambda x: -x[0]):
            if self.product_pages >= self.ccfg["max_product_checks"]:
                self.cov["deferred"] += 1
                continue
            try:
                offer = self._open_offer(s, c, path, entry["loads"])
            except (ScanAborted, LocationDrift):
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("product page of %r not read: %s", c["name"][:60], str(e).splitlines()[0][:150])
                offer = None
            if offer is None:
                self.cov["not_found"] += 1
            elif offer["price"] == c["price"] and self._same_mrp(c, offer):
                self.cov["candidates_verified"] += 1
                c.update(verified_product_page=True, observed_at=iso())
                self._alert_now(s, [c])
            else:
                log.info("%r changed on its product page; not alerted", c["name"][:60])

    @staticmethod
    def _same_mrp(c: dict, offer: dict) -> bool:
        """Some product pages show the shop's price without its MRP. That is missing, not different:
        the list's MRP is kept and the alert says it was not on the product page."""
        c["mrp_not_on_page"] = offer["mrp"] is None
        return offer["mrp"] in (None, c["mrp"])

    def _open_offer(self, s, c: dict, path: str, loads: int) -> dict | None:
        """The same shop offer on its product page, or None. The page's address is only
        known after clicking the card once; later scans open it directly."""
        self.product_pages += 1
        known = self.db.get_product_path(c["product_key"])
        if known:
            cap.open_page(s, known)
        else:
            card = self._find_card(s, c, path, loads)
            if card is None:
                return None
            s.throttle()
            card.locator("img").first.click()
            s.page.wait_for_url("**" + cap.HOME + "/product/*")
        offer = self._read_offer(s, c)
        if offer:
            c["qc_path"] = s.page.url.removeprefix(CATCHAPRICE.base).split("?")[0]
            c["url"] = CATCHAPRICE.base + c["qc_path"]
            for p in c["peers"]:
                p["qc_path"] = c["qc_path"]
            self.db.set_product_path(c["product_key"], c["qc_path"])
            with self.db.conn() as cx:
                cx.execute("UPDATE observations SET qc_path=?, url=? WHERE id=?",
                           (c["qc_path"], c["url"], c["observation_id"]))
        return offer

    def _find_card(self, s, c: dict, path: str, loads: int):
        page = s.page
        card = page.locator(cap.CARD).filter(has=page.locator(f'a[href="{c["outbound_url"]}"]'))
        if not page.url.endswith(path):
            cap.open_page(s, path, settle_ms=1500)
            self._wait_cards(s, 0)
        for _ in range(loads):
            if card.count():
                return card.first
            before = page.locator(cap.CARD).count()
            s.throttle()
            page.locator(cap.CARD).last.scroll_into_view_if_needed()
            page.mouse.wheel(0, 1500)
            if not self._wait_cards(s, before):
                break
        return card.first if card.count() else None

    def _read_offer(self, s, c: dict) -> dict | None:
        s.page.locator("main h1").first.wait_for()
        s.page.locator('main a[href^="http"]').first.wait_for()
        s.page.wait_for_timeout(1500)
        cap.stop_if_refused(s.page, s.refused)
        self._check_location(s)
        raw = s.page.evaluate(cap.PRODUCT_JS)
        offers = cap.parse_card(raw, self.cfg["verification"]["min_name_similarity"]) if raw else []
        return next((o for o in offers if o["product_key"] == c["product_key"]), None)

    def recheck(self, s, c: dict) -> dict | None:
        if not c.get("qc_path"):
            return None
        cap.open_page(s, c["qc_path"])
        offer = self._read_offer(s, c)
        return {**offer, "mrp": c["mrp"]} if offer and self._same_mrp(c, offer) else offer
