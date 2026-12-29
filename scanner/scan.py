"""Full scan of one location: verify location -> price-drop (deals) section ->
discovered categories -> product-page verification -> detection -> alerts.

A scan that fails is recorded as failed (never as '0 deals'). Alerts are only
produced when the location verified both before and after collection."""
from __future__ import annotations

import logging
import re
import time
import traceback
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import quote_plus, urlsplit
from datetime import datetime, timedelta, timezone

from config import EVIDENCE_DIR, enabled_platforms, running_in_ci
from database.db import Database, iso
from intelligence import dedup, detector, history
from intelligence.deal_types import classify, load_types, min_good, required_drop
from intelligence.feedback import preference_bonus, prefs_from_votes
from intelligence.matching import full_name, match, name_similarity, product_key
from intelligence.units import mrp_discount, packs_equal, parse_pack, reference_mrp
from scanner import discovery, extract, location
from scanner.browser import BrowserSession, ScanAborted, SiteBlocked

log = logging.getLogger("scanner.scan")
ROWS = 'div[role=button][aria-label*="₹"]'
CAP_PREFIX = "cap:"      # product keys of the Catch-A-Price scanner (scanner/cap_scan.py)
OPEN_IN = 'button[aria-label^="Open in "]'
# QuickCompare's own message when a product link no longer resolves at this location.
GONE_TEXT = re.compile(r"couldn.t find this product", re.I)


class ProductUnavailable(RuntimeError):
    """The product page says the product is not available here (stale link or out of stock)."""


def wait_product_page(page, timeout_ms: int = 20000) -> None:
    """Wait for the product page's app buttons, or stop at once when QuickCompare says
    the product is not available here (a stale link would otherwise cost the full wait)."""
    buttons = page.locator(OPEN_IN)
    buttons.or_(page.get_by_text(GONE_TEXT)).first.wait_for(timeout=timeout_ms)
    if buttons.count() == 0:
        raise ProductUnavailable("QuickCompare: product not available at this location")


@dataclass
class ScanOutcome:
    scan_id: int
    location_id: str
    status: str
    error: str | None = None
    confirmed: list = field(default_factory=list)
    promising: list = field(default_factory=list)
    alerts_sent: int = 0
    alerts_with_photo: int = 0


class LocationScanner:
    def __init__(self, db: Database, cfg: dict, loc: dict, trigger: str, notifier=None, progress=None,
                 baseline: bool = False):
        self.db, self.cfg, self.loc, self.trigger = db, cfg, loc, trigger
        # baseline: record current qualifying deals as already alerted, without sending
        # (first run on a new host whose history is empty, to avoid repeating alerts).
        self.baseline = baseline
        # On public CI the database lives in a cache: keep addresses out of it.
        self.redact = running_in_ci()
        self.notifier = notifier
        self.progress = progress or (lambda msg: None)
        self.enabled = enabled_platforms(cfg)
        self.types = load_types(cfg)
        # Listings are read down to the lowest type level minus a margin (lists are sorted by discount).
        self.cutoff = min_good(self.types) - float(cfg["scanner"].get("early_stop_margin_percent", 10))
        self.scfg = cfg["scanner"]
        self.scan_id = 0
        self.n_obs = 0
        self.product_pages = 0
        self.alerts_sent = 0
        self.alerts_with_photo = 0
        self.verified_paths: set[str] = set()
        self.product_obs: list[dict] = []     # product-page observations (candidates + peers)
        self.keys_seen: set[str] = set()
        self.cat_ok = self.cat_failed = 0
        # Verification coverage of candidates (listings at/above their type's level), stored per scan.
        self.cov = {"candidates": 0, "candidates_verified": 0, "skipped_unchanged": 0, "prescreened": 0, "deferred": 0,
                    "not_found": 0}
        # Alert-state keys of deals not re-opened because their listing was unchanged since a recent check.
        self.unchanged_states: set[str] = set()

    # ------------------------------------------------------------ helpers
    def record(self, o: dict) -> int:
        pack = parse_pack(o.get("pack_raw"))
        o = dict(o)
        o["pack_qty"] = pack.qty if pack else None
        o["pack_unit"] = pack.unit if pack else None
        o["pack_count"] = pack.count if pack else None
        o["discount_pct"] = mrp_discount(o.get("mrp"), o.get("price"))
        o["in_stock"] = None if o.get("in_stock") is None else int(bool(o["in_stock"]))
        o.setdefault("observed_at", iso())
        oid = self.db.add_observation(self.scan_id, self.loc["id"], o)
        self.n_obs += 1
        self.keys_seen.add(f"{o['product_key']}|{o['platform']}")
        return oid

    def _check_location(self, s) -> None:
        chk = self._verify_location(s)
        if not chk.ok:
            raise LocationDrift("; ".join(chk.problems))

    # ------------------------------------------------------------ product page
    def read_product_page(self, s, origin: dict, category: str | None) -> None:
        """Parse the product page currently open; store one observation per
        enabled platform card and keep them as detection inputs."""
        wait_product_page(s.page)
        s.page.wait_for_timeout(1200)
        pp = extract.product_page(s.page)
        self._check_location(s)
        self.product_pages += 1
        if not pp["qc_path"].startswith("/p/"):
            return
        self.verified_paths.add(pp["qc_path"])
        canon = pp["h1"] or origin.get("name") or ""
        brands = Counter(c["brand"] for c in pp["cards"] if c.get("brand"))
        canon_brand = brands.most_common(1)[0][0] if brands else origin.get("brand")
        now = iso()
        group: list[dict] = []
        for c in pp["cards"]:
            if not c["platform"]:
                continue
            listing_name = full_name(c.get("brand"), c.get("name"))
            sim_canon = name_similarity(listing_name, full_name(canon_brand, canon))
            sim_origin = name_similarity(listing_name, full_name(origin.get("brand"), origin.get("name") or canon))
            name_ok = max(sim_canon, sim_origin) >= self.cfg["verification"]["min_name_similarity"]
            pack = parse_pack(c.get("pack_raw"))
            o = {
                "product_key": product_key(canon_brand, canon, pack, c.get("pack_raw")),
                "qc_path": pp["qc_path"], "name": canon, "brand": canon_brand, "category": category,
                "pack_raw": c.get("pack_raw"), "platform": c["platform"], "mrp": c.get("mrp"),
                "price": c.get("price"), "in_stock": c.get("in_stock"), "delivery_info": c.get("delivery_info"),
                "unit_price_text": c.get("unit_price_text"), "url": pp["url"],
                "image_url": pp.get("image_url") or origin.get("image_url"), "source": "product_page",
                "offer_text": c.get("offer_text"), "site_badge": pp.get("site_low_7d"), "observed_at": now,
            }
            entry = {**o, "listing_name": listing_name, "listing_brand": c.get("brand"), "name_verified": name_ok,
                     "verified_product_page": True, "open_idx": c["open_idx"],
                     "card_pack_raw": origin.get("pack_raw") if origin.get("platform") == c["platform"] else None,
                     "origin_price": origin.get("price") if origin.get("platform") == c["platform"] else None}
            group.append(entry)
        # When one platform lists several packs, only the listing matching the
        # origin (same pack, else same price) is compared against the origin pack.
        same_plat = [e for e in group if e["card_pack_raw"] is not None]
        if len(same_plat) > 1:
            opack = parse_pack(origin.get("pack_raw"))
            hit = next((e for e in same_plat if packs_equal(parse_pack(e["pack_raw"]), opack)), None)                 or next((e for e in same_plat if e.get("price") == origin.get("price")), None)
            if hit is not None:
                for e in same_plat:
                    if e is not hit:
                        e["card_pack_raw"] = e["origin_price"] = None
        # The origin listing (category row / deals card) and its product-page listing are one identity:
        # same platform, verified name, same pack (or no pack on either). Ambiguous pages link nothing.
        if origin.get("listing_key") and pp["qc_path"].startswith("/p/"):
            opack = parse_pack(origin.get("pack_raw"))
            same = [e for e in group if e["platform"] == origin.get("platform") and e["name_verified"]
                    and (packs_equal(parse_pack(e.get("pack_raw")), opack)
                         or (not e.get("pack_raw") and not origin.get("pack_raw")))]
            if len(same) == 1:
                self.db.link_listing(self.loc["id"], same[0]["platform"], origin["listing_key"],
                                     same[0]["product_key"], pp["qc_path"])
        # Deals that need a genuine drop are judged with QuickCompare's own per-app
        # price history when ours is still short.
        if self._needs_drop_evidence(full_name(canon_brand, canon), category) \
                and any(e["platform"] in self.enabled for e in group):
            try:
                site = extract.price_history(s.page)
            except Exception as ex:  # noqa: BLE001 - optional evidence; the deal stays undecided without it
                log.info("price history not read for %r: %s", canon[:60], str(ex).splitlines()[0][:120])
                site = {}
            for e in group:
                e["site_history"] = site.get(e["platform"])
        # Capture real "View deal" links only for enabled platforms that look like candidates.
        for e in group:
            if e["platform"] in self.enabled:
                e["observation_id"] = self.record({k: e[k] for k in e if k in OBS_FIELDS})
            disc = mrp_discount(e.get("mrp"), e.get("price"))
            if (e["platform"] in self.enabled and e.get("in_stock") and disc is not None
                    and disc >= self._good_level(canon, canon_brand, category)):
                url = s.capture_outbound(lambda i=e["open_idx"]: s.page.locator(f'[data-qcdh-open="{i}"]').click())
                e["outbound_url"] = url
                if url:
                    with self.db.conn() as cx:
                        cx.execute("UPDATE observations SET outbound_url=? WHERE id=?", (url, e["observation_id"]))
        for e in group:
            e["peers"] = [p for p in group if p is not e]
        self.product_obs.extend(group)
        self._alert_now(s, group)

    # ------------------------------------------------------------ deals page
    def scan_deals(self, s) -> None:
        self.progress("price-drop section")
        page = s.goto("/deals", settle_ms=3000)
        page.wait_for_selector("button:has(s) [role=link][aria-label^='Open on ']", timeout=25000)
        self._check_location(s)
        cards = extract.deal_cards(page)
        log.info("[%s] deals page: %d cards", self.loc["id"], len(cards))
        self.db.add_scan_category(self.scan_id, category="Price drops (/deals)", source="deals", url="/deals",
                                  status="ok" if cards else "empty", groups_seen=len(cards), rows_seen=len(cards))
        wanted = []
        for c in cards:
            if c["platform"] in self.enabled and c["price"]:
                pack = parse_pack(c.get("pack_raw"))
                c["listing_key"] = product_key(None, c["name"], pack, c.get("pack_raw"))
                self.record({"product_key": c["listing_key"], "name": c["name"],
                             "category": "Price drops", "pack_raw": c.get("pack_raw"), "platform": c["platform"],
                             "mrp": c["mrp"], "price": c["price"], "in_stock": None, "image_url": c.get("image_url"),
                             "source": "deals_card", "site_badge": c.get("site_badge")})
                d = mrp_discount(c.get("mrp"), c.get("price"))
                # Only cards that reach their product type's level are worth a product-page visit.
                if d is not None and d >= self._good_level(c["name"], None, None):
                    wanted.append(c)
        queue = self._plan([(DEALS_SOURCE, c) for c in wanted])
        for i, (_, c) in enumerate(queue):
            if self.product_pages >= self.scfg["max_product_pages_per_scan"]:
                log.info("product page cap reached")
                self.cov["deferred"] += len(queue) - i
                break
            s.check_deadline()
            try:
                if "/deals" not in s.page.url:
                    s.page.go_back()
                    s.page.wait_for_selector("button:has(s) [role=link][aria-label^='Open on ']", timeout=20000)
                current = extract.deal_cards(s.page)
                hit = next((x for x in current if x["name"] == c["name"] and x["platform"] == c["platform"]), None)
                if not hit:
                    log.info("deal card %r no longer listed", c["name"])
                    self.cov["not_found"] += 1
                    continue
                s.throttle()
                s.page.locator(f'[data-qcdh-card="{hit["card_idx"]}"]').click()
                s.page.wait_for_url("**/p/**", timeout=20000)
                self.read_product_page(s, {**c, "price": hit["price"]}, "Price drops")
                self.cov["candidates_verified"] += 1
            except (ScanAborted, LocationDrift):
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("deal product page failed for %r: %s", c["name"], e)
                s.goto("/deals", settle_ms=3000)

    # ------------------------------------------------------------ categories
    def collect_category(self, s, cat: dict) -> list[dict]:
        page = s.goto(cat["path"], settle_ms=2000)
        try:
            page.wait_for_selector(ROWS, timeout=20000)
        except Exception:  # noqa: BLE001
            summary = extract.site_summary(page)
            status = "empty" if summary and " 0 products" in summary else "failed"
            # An empty list was measured (nothing to find: 0); a failed read stays unknown (NULL).
            self.db.add_scan_category(self.scan_id, category=cat["name"], source=cat["source"], url=cat["path"],
                                      status=status, site_summary=summary, error="no product rows rendered",
                                      best_discount=0.0 if status == "empty" else None)
            if status == "failed":
                self.cat_failed += 1
            else:
                self.cat_ok += 1
            return []
        self._check_location(s)
        seen: dict[tuple, dict] = {}
        groups: set[tuple] = set()
        stale_rounds = low_rounds = 0
        # Lists are sorted by discount (high to low); once two scroll rounds bring
        # only listings far below every type's level, the rest of the list is skipped.
        cutoff = self.cutoff
        while stale_rounds < 2 and low_rounds < 2 and len(groups) < self.scfg["max_groups_per_category"]:
            before = len(seen)
            best_new = None
            for r in extract.category_rows(page):
                k = (r.get("brand"), r["name"], r.get("platform_text"), r.get("pack_raw"))
                if k not in seen:
                    seen[k] = r
                    dd = mrp_discount(r.get("mrp"), r.get("price"))
                    if dd is not None and r.get("platform") in self.enabled:
                        best_new = dd if best_new is None else max(best_new, dd)
                groups.add((r.get("brand"), r["name"]))
            stale_rounds = stale_rounds + 1 if len(seen) == before else 0
            if len(seen) > before:
                low_rounds = low_rounds + 1 if (best_new is None or best_new < cutoff) else 0
            page.mouse.wheel(0, 2200)
            page.wait_for_timeout(1300)
        if not self._platforms_recorded:
            apps = extract.apps_status(page)
            if apps:
                self.db.add_platform_status(self.scan_id, self.loc["id"], apps)
                self._platforms_recorded = True
        summary = extract.site_summary(page)
        discs = [mrp_discount(r.get("mrp"), r.get("price")) for r in seen.values() if r.get("platform") in self.enabled]
        discs = [x for x in discs if x is not None]
        self.db.add_scan_category(self.scan_id, category=cat["name"], source=cat["source"], url=cat["path"],
                                  status="ok", groups_seen=len(groups), rows_seen=len(seen), site_summary=summary,
                                  best_discount=max(discs) if discs else 0.0)
        self.cat_ok += 1
        correct_row_mrps(list(seen.values()), float(self.cfg["verification"]["mrp_max_ratio_vs_other_platforms"]))
        cands = []
        for r in seen.values():
            if r["platform"] not in self.enabled or not r.get("price"):
                continue
            pack = parse_pack(r.get("pack_raw"))
            r["listing_key"] = product_key(r.get("brand"), r["name"], pack, r.get("pack_raw"))
            self.record({"product_key": r["listing_key"],
                         "name": r["name"], "brand": r.get("brand"), "category": cat["name"],
                         "pack_raw": r.get("pack_raw"), "platform": r["platform"], "mrp": r.get("mrp"),
                         "price": r["price"], "in_stock": r.get("in_stock"), "delivery_info": r.get("delivery_info"),
                         "unit_price_text": r.get("unit_price_text"), "image_url": r.get("image_url"),
                         "source": "category", "offer_text": r.get("row_text")})
            d = mrp_discount(r.get("mrp_ref") or r.get("mrp"), r.get("price"))
            if r.get("in_stock") and d is not None and d >= self._good_level(r["name"], r.get("brand"), cat["name"]):
                cands.append(r)
        return cands

    def open_group(self, s, cat: dict, r: dict) -> bool:
        """Reopen the category list and click the listing's group. QuickCompare lists
        differ between loads, so a listing read earlier can be absent: the search stops
        once two scroll rounds show no new listings (the list has ended), the same rule
        the list reader uses, and the miss is counted and logged."""
        found, heads, rounds = self._find_and_click(s, cat["path"], r, 25)
        if found:
            return True
        self.cov["not_found"] += 1
        log.info("[%s] %r not in the reloaded %s list (%d listings over %d rounds)",
                 self.loc["id"], r["name"][:60], cat.get("name"), len(heads), rounds)
        return False

    def open_by_search(self, s, r: dict) -> bool:
        """Search QuickCompare for the listing's exact name (the same search page the
        category terms use) and click it: a short list, so the product is near the top
        when it is still sold here. A miss is not counted; the category list is next."""
        q = " ".join(x for x in (r.get("brand"), r["name"]) if x)
        found, heads, _ = self._find_and_click(s, f"/search-results?q={quote_plus(q)}&{discovery.SORT}", r, 4)
        if not found:
            log.info("[%s] %r not found by name search (%d listings)", self.loc["id"], r["name"][:60], len(heads))
        return found

    def _find_and_click(self, s, path: str, r: dict, max_rounds: int) -> tuple[bool, set[str], int]:
        page = s.goto(path, settle_ms=2000)
        page.wait_for_selector(ROWS, timeout=20000)
        heads: set[str] = set()
        stale = rounds = 0
        while stale < 2 and rounds < max_rounds:
            rounds += 1
            res = page.evaluate(
                """([brand, name]) => { const rows=[...document.querySelectorAll('div[role=button][aria-label*="₹"]')];
                  const heads=[];
                  for (const r of rows) { const g=r.parentElement.parentElement; const h=g.firstElementChild;
                    const t=[...h.children].map(x=>x.textContent.trim());
                    const n = t.length>1 ? t[1] : t[0]; const b = t.length>1 ? t[0] : null;
                    heads.push((b||'')+'|'+n);
                    if (n===name && (brand===null || b===brand)) { h.setAttribute('data-qcdh-open-group','1');
                      return {found: true, heads}; } }
                  return {found: false, heads}; }""", [r.get("brand"), r["name"]])
            if res["found"]:
                s.throttle()
                # JS click: the virtualised list can re-render between locate and click.
                page.evaluate("() => document.querySelector('[data-qcdh-open-group]').click()")
                page.wait_for_url("**/p/**", timeout=20000)
                return True, heads, rounds
            before = len(heads)
            heads.update(res["heads"])
            stale = stale + 1 if len(heads) == before else 0
            page.mouse.wheel(0, 2200)
            page.wait_for_timeout(1200)
        return False, heads, rounds

    def scan_categories(self, s, home_page) -> None:
        cats = discovery.build(self.db, home_page, self.scfg.get("extra_categories", []), self.scfg["max_categories"])
        log.info("[%s] %d categories discovered", self.loc["id"], len(cats))
        pending: list[tuple[dict, dict]] = []
        skipped = 0
        for i, cat in enumerate(cats, 1):
            s.check_deadline()
            why = self._cold_skip(cat)
            if why:
                skipped += 1
                self.db.add_scan_category(self.scan_id, category=cat["name"], source=cat["source"], url=cat["path"],
                                          status="skipped", error=why)
                continue
            self.progress(f"category {i}/{len(cats)}: {cat['name']}")
            try:
                for r in self.collect_category(s, cat):
                    pending.append((cat, r))
            except (ScanAborted, LocationDrift):
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("category %s failed: %s", cat["name"], e)
                self.cat_failed += 1
                self.db.add_scan_category(self.scan_id, category=cat["name"], source=cat["source"], url=cat["path"],
                                          status="failed", error=str(e)[:300])
        if skipped:
            log.info("[%s] %d cold categories skipped this round", self.loc["id"], skipped)
        seen_groups, unique = set(), []
        for cat, r in pending:
            g = (r.get("brand"), r["name"])
            if g not in seen_groups:
                seen_groups.add(g)
                unique.append((cat, r))
        queue = self._plan(unique)  # best margin first, while the page budget lasts
        for i, (cat, r) in enumerate(queue):
            if self.product_pages >= self.scfg["max_product_pages_per_scan"] or self._out_of_time(s):
                self.cov["deferred"] += len(queue) - i
                break
            try:
                if self.verify_listing(s, cat, r):
                    self.cov["candidates_verified"] += 1
            except (ScanAborted, LocationDrift):
                self.cov["deferred"] += len(queue) - i
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("verification of %r failed: %s", r["name"], e)

    def _good_level(self, name: str | None, brand: str | None, category: str | None) -> float:
        """MRP-discount level at which this listing becomes a candidate (its product type's Good level)."""
        return classify(" ".join(x for x in (brand, name) if x), category, self.types).good

    def _margin(self, cat: dict, r: dict) -> float:
        """How far a listing's MRP discount exceeds its product type's Good level."""
        d = mrp_discount(r.get("mrp_ref") or r.get("mrp"), r.get("price"))
        return (d if d is not None else 0.0) - self._good_level(r["name"], r.get("brand"), cat.get("name"))

    def _needs_drop_evidence(self, name: str, category: str | None) -> bool:
        """Whether this listing's type needs a genuine price drop (`required_drop`) that
        QuickCompare's price table can prove (not for types judged on our own history)."""
        t = classify(name, category, self.types)
        return required_drop(t, self.cfg) is not None and not t.own_history_only

    def _plan(self, cands: list[tuple[dict, dict]]) -> list[tuple[dict, dict]]:
        """Decide which candidate listings get a product-page visit, best margin first
        (👍/👎 feedback moves similar listings up or down).

        Skipped: listings whose price, MRP and stock are unchanged since a product-page
        check within `reverify_unchanged_hours` that settled them (below level, rejected,
        promising, or alerted). Pre-screened out: types that need a genuine drop whose own
        listing history already shows the price is not far enough below usual. Listings
        without enough history of their own are kept: the product page's QuickCompare
        price table can prove the drop."""
        now = datetime.now(timezone.utc)
        hcfg = self.cfg["history"]
        hours = float(self.scfg.get("reverify_unchanged_hours", 6))
        queue = []
        for cat, r in cands:
            self.cov["candidates"] += 1
            plat, key = r["platform"], r["listing_key"]
            link = self.db.get_link(self.loc["id"], plat, key)
            if link and _unchanged(link, r) and link["decision"] in SETTLED \
                    and now - datetime.fromisoformat(link["verified_at"]) < timedelta(hours=hours):
                self.cov["skipped_unchanged"] += 1
                self.unchanged_states.add(dedup.state_key(link["page_key"], plat, self.loc["id"]))
                continue
            t = classify(" ".join(x for x in (r.get("brand"), r["name"]) if x), cat.get("name"), self.types)
            need = required_drop(t, self.cfg)
            if need is not None:
                prior = [dict(x) for x in self.db.history(self.loc["id"], plat,
                                                          self.db.identity_keys(self.loc["id"], plat, key),
                                                          self.scan_id, since=iso(now - timedelta(days=30)))]
                h = history.compute(prior, r.get("price"), now, hcfg["min_observations"], hcfg["min_span_hours"])
                if h.sufficient and -(h.change_vs_usual_pct or 0.0) < need:
                    self.cov["prescreened"] += 1
                    continue
            queue.append((cat, r))
        prefs = prefs_from_votes(self.db.latest_votes())  # 👍/👎: liked kinds are checked first
        queue.sort(key=lambda cr: self._margin(*cr) + preference_bonus(prefs, cr[1].get("brand"), cr[0].get("name")),
                   reverse=True)
        return queue

    def _out_of_time(self, s) -> bool:
        try:
            s.check_deadline()
        except ScanAborted:
            return True
        return False

    def _cold_skip(self, cat: dict) -> str | None:
        """A category whose last two reads showed nothing near the lowest type level is
        re-read only every `cold_category_rescan_hours` (coverage is recorded as skipped)."""
        hours = float(self.scfg.get("cold_category_rescan_hours", 0) or 0)
        if hours <= 0:
            return None
        cutoff = self.cutoff
        recent = self.db.category_recent(self.loc["id"], cat["path"])
        # Only measured reads count: NULL (failed, or recorded before this field existed) is unknown, not cold.
        if len(recent) < 2 or any(r["best_discount"] is None or r["best_discount"] >= cutoff for r in recent):
            return None
        age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(recent[0]["started_at"])).total_seconds() / 3600
        if age_h >= hours:
            return None
        return f"cold: best discount < {cutoff:g}% in last 2 reads; re-read after {hours:g} h"

    def verify_listing(self, s, cat: dict, r: dict) -> bool:
        """Open the listing's QuickCompare product page: directly when its path is
        known from an earlier scan, else by a search for its name, else by clicking it
        in the category list. Returns whether a product page was read."""
        key = r.get("listing_key") or product_key(r.get("brand"), r["name"], parse_pack(r.get("pack_raw")),
                                                  r.get("pack_raw"))
        path = self.db.get_product_path(key)
        if path:
            try:
                s.goto(path, settle_ms=1500)
                self.read_product_page(s, r, cat["name"])
                return True
            except (ScanAborted, LocationDrift):
                raise
            except Exception as e:  # noqa: BLE001
                log.info("direct product page for %r failed (%s); searching by name", r["name"],
                         str(e).splitlines()[0][:120])
        opened = False
        try:
            opened = self.open_by_search(s, r)
        except (ScanAborted, LocationDrift):
            raise
        except Exception as e:  # noqa: BLE001
            log.info("name search for %r failed (%s)", r["name"], str(e).splitlines()[0][:120])
        if opened or self.open_group(s, cat, r):
            self.read_product_page(s, r, cat["name"])
            got = urlsplit(s.page.url).path
            if got.startswith("/p/"):
                self.db.set_product_path(key, got)
            return True
        return False

    # ------------------------------------------------------------ site-specific steps
    # (another site's scanner overrides these, `recheck`, `_owns_key` and `_muted`)
    def _session(self, deadline: float):
        return BrowserSession(self.loc["id"], self.scfg, deadline)

    def _ensure_location(self, s):
        return location.ensure(s, self.loc)

    def _verify_location(self, s):
        return location.verify(s.page, self.loc)

    def _collect(self, s) -> bool:
        """Read every listing of this scan and leave the home page open; returns whether
        the price-drop section was read."""
        trending_home = s.page.evaluate(discovery.TRENDING_JS)
        if trending_home:
            self.db.set_setting("last_trending", trending_home)
        try:
            self.scan_deals(s)
            deals_ok = True
        except (ScanAborted, LocationDrift):
            raise
        except Exception as e:  # noqa: BLE001
            deals_ok = False
            log.warning("deals section failed: %s", e)
            self.db.add_scan_category(self.scan_id, category="Price drops (/deals)", source="deals",
                                      url="/deals", status="failed", error=str(e)[:300])
        s.goto("/", settle_ms=3000)
        self.scan_categories(s, s.page)
        s.goto("/", settle_ms=2500)
        return deals_ok

    def _owns_key(self, key: str) -> bool:
        """Whether an alert-state key belongs to this scanner's site: a scan of one site
        says nothing about deals seen on the other."""
        return not key.startswith(CAP_PREFIX)

    def _muted(self, c: dict) -> bool:
        return self.db.is_muted(c["product_key"], c["price"])

    # ------------------------------------------------------------ main
    def run(self) -> ScanOutcome:
        self.scan_id = self.db.start_scan(self.loc["id"], self.trigger)
        self._platforms_recorded = False
        out = ScanOutcome(self.scan_id, self.loc["id"], "failed")
        deadline = time.time() + self.scfg["scan_timeout_minutes"] * 60
        verified_start = verified_end = False
        address = None
        error = None
        status = "failed"
        detected = False
        try:
            with self._session(deadline) as s:
                self.progress("verifying location")
                chk = self._ensure_location(s)
                address = chk.address
                if not chk.ok:
                    s.screenshot(EVIDENCE_DIR / f"scan{self.scan_id}_location_failed.png")
                    self.db.finish_scan(self.scan_id, status="location_failed", location_verified=0,
                                        verified_address=None if self.redact else address,
                                        error=("location check failed (details sent to Telegram)" if self.redact
                                               else "; ".join(chk.problems)[:500]))
                    out.status, out.error = "location_failed", "; ".join(chk.problems)
                    return out
                verified_start = True
                deals_ok = self._collect(s)
                end = self._verify_location(s)
                verified_end = end.ok
                if not end.ok:
                    raise LocationDrift("; ".join(end.problems))
                total = self.cat_ok + self.cat_failed
                status = "ok" if deals_ok and (total == 0 or self.cat_failed <= 0.2 * total) else "partial"
                s.screenshot(EVIDENCE_DIR / f"latest_{self.loc['id']}.png")
                self.progress("detecting deals")
                s.deadline = None  # final re-checks of qualifying deals must not be cut off
                self.detect_and_alert(out, s)
                detected = True
        except LocationDrift as e:
            status, error = "location_failed", f"location changed during scan: {e}"
        except SiteBlocked as e:
            status, error = "blocked", str(e)
            log.warning("scan of %s stopped: %s", self.loc["id"], e)
        except ScanAborted as e:
            status, error = ("partial" if self.n_obs else "failed"), str(e)
        except Exception as e:  # noqa: BLE001
            status, error = "failed", f"{type(e).__name__}: {e}"
            log.error("scan failed: %s", traceback.format_exc())

        location_ok = verified_start and (verified_end or status == "partial" and error and "time limit" in error)
        if status in ("ok", "partial") and location_ok and not detected:
            self.detect_and_alert(out, None)  # no live browser: deals are stored, alerts are not sent
        out.status, out.error = status, error
        out.alerts_sent, out.alerts_with_photo = self.alerts_sent, self.alerts_with_photo
        self.db.finish_scan(self.scan_id, status=status, location_verified=int(bool(location_ok)),
                            verified_address=None if self.redact else address,
                            error=(error or None) and (("location changed during scan (details sent to Telegram)"
                                                        if self.redact and status == "location_failed" else error)[:500]),
                            observations=self.n_obs,
                            products_seen=len(self.keys_seen), categories_ok=self.cat_ok,
                            categories_failed=self.cat_failed, product_pages=self.product_pages,
                            deals_confirmed=len(out.confirmed), deals_promising=len(out.promising),
                            alerts_sent=out.alerts_sent, **self.cov)
        return out

    # ------------------------------------------------------------ detection
    def recheck(self, s, c: dict) -> dict | None:
        """Re-open the product page right before alerting and return the
        current listing for the same platform and pack (None if not found)."""
        s.goto(c["qc_path"], settle_ms=1500)
        try:
            wait_product_page(s.page)
        except ProductUnavailable:
            return None
        s.page.wait_for_timeout(1200)
        self._check_location(s)
        pp = extract.product_page(s.page)
        want = parse_pack(c.get("pack_raw"))
        for card in pp["cards"]:
            if card["platform"] == c["platform"] and packs_equal(parse_pack(card.get("pack_raw")), want):
                return card
        return None

    def _was_looked_for(self, pk_plat: str) -> bool:
        """Whether this scan could have seen the listing, so that not seeing it means something."""
        return True

    def _evaluate(self, c: dict, now: datetime) -> tuple:
        """Qualify one product-page observation: (state key, decision, history, peers)."""
        hcfg = self.cfg["history"]
        k = dedup.state_key(c["product_key"], c["platform"], self.loc["id"])
        keys = self.db.identity_keys(self.loc["id"], c["platform"], c["product_key"])
        prior = [dict(r) for r in self.db.history(self.loc["id"], c["platform"], keys, self.scan_id,
                                                  since=iso(now - timedelta(days=30)))]
        t = classify(" ".join(x for x in (c.get("brand"), c.get("name")) if x), c.get("category"), load_types(self.cfg))
        if t.id != "fresh":     # the MRP of loose produce changes from day to day
            prior = history.same_mrp(prior, c.get("mrp"))
        h = history.compute(prior, c.get("price"), now, hcfg["min_observations"], hcfg["min_span_hours"])
        peers = [p for p in c["peers"] if match(c.get("listing_brand"), c["listing_name"], c.get("pack_raw"),
                                                p.get("listing_brand"), p["listing_name"], p.get("pack_raw"),
                                                self.cfg["verification"]["min_name_similarity"]).same
                 or (p.get("qc_path") == c.get("qc_path")
                     and (packs_equal(parse_pack(p.get("pack_raw")), parse_pack(c.get("pack_raw")))
                          # one QuickCompare product with no pack shown anywhere: the same single item
                          or (not p.get("pack_raw") and not c.get("pack_raw"))))]
        d = detector.evaluate(c, h, peers, self.cfg, self.enabled, now, True)
        if d.score:
            # 👍/👎 on similar deals (brand, search category) reorder qualifying deals; levels are unchanged.
            bonus = preference_bonus(prefs_from_votes(self.db.latest_votes()), c.get("brand"), c.get("category"))
            if bonus:
                d.metrics["feedback_bonus"] = bonus
                d.score = d.metrics["score"] = round(d.score + bonus, 1)
        return k, d, h, peers

    def _send(self, s, k: str, c: dict, d, h, peers, now: datetime, fresh: bool) -> str:
        """Send one qualifying deal unless dedup/cooldown says no. `fresh` means the
        product page was read moments ago (location verified on it), so no re-check
        is needed; otherwise the product page is opened again first.
        Returns sent | uncertain | failed | skipped | held | cap."""
        if self.alerts_sent >= self.cfg["alerts"]["max_alerts_per_scan"]:
            return "cap"
        if self._muted(c):
            log.info("alert for %s skipped: muted with 👎", c["name"])
            return "skipped"
        state = self.db.get_alert_state(k)
        ok, reason = dedup.should_alert(dict(state) if state else None, c["price"], now, self.cfg)
        pack = parse_pack(c.get("pack_raw"))
        fp = dedup.fingerprint(c["product_key"], c["platform"], self.loc["id"], c["price"],
                               pack.key if pack else (c.get("pack_raw") or ""))
        if ok and reason == "new deal" and self.db.alert_already_sent(fp):
            ok = False
        fam = dedup.family(c.get("brand"), c.get("name"))
        if ok and reason == "new deal":
            hours = float(self.cfg["alerts"].get("family_window_hours", 24))
            if any(dedup.same_family(fam, f)
                   for f in self.db.recent_alert_families(self.loc["id"], iso(now - timedelta(hours=hours)))):
                # Another colour / pack size of this product was just alerted: count this one as alerted too.
                self.db.upsert_alert_state(k, last_fingerprint=fp, last_alert_price=c["price"], last_alert_at=iso(),
                                           state="active", unseen_count=0)
                return "skipped"
        if not ok:
            if state and state["state"] != "active":
                self.db.upsert_alert_state(k, state="active", unseen_count=0)
            return "skipped"
        if not fresh:
            if s is None:
                log.info("alert for %s held: no live browser for the final re-check", c["name"])
                return "held"
            try:
                again = self.recheck(s, c)
            except LocationDrift:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("final re-check failed for %s: %s; alert held", c["name"], e)
                return "held"
            if not again or not again.get("in_stock") or again.get("price") != c["price"] or again.get("mrp") != c["mrp"]:
                log.info("alert for %s held: listing changed on re-check (%s)", c["name"],
                         None if not again else (again.get("price"), again.get("mrp"), again.get("in_stock")))
                return "held"
            c = {**c, "observed_at": iso()}  # verified-at = the re-check time
        alert_id = self.db.create_alert(fp, k, reason, self.scan_id, fam, product_key=c["product_key"],
                                        brand=c.get("brand"), category=c.get("category"), price=c["price"],
                                        name=c.get("name"))
        result = self.notifier.send_deal(c, d, h, peers, self.loc, reason, alert_id=alert_id)
        self.db.update_alert(alert_id, status=result.status, message_id=result.message_id,
                             sent_at=iso() if result.status == "sent" else None, error=result.error)
        if result.status in ("sent", "uncertain"):
            self.alerts_sent += 1
            self.alerts_with_photo += result.kind == "photo"
            self.db.upsert_alert_state(k, last_fingerprint=fp, last_alert_price=c["price"], last_alert_at=iso(),
                                       state="active", unseen_count=0)
        return result.status

    def _alert_now(self, s, group: list[dict]) -> None:
        """Alert as soon as a deal is verified on its product page (location was
        verified on that same page), instead of waiting for the end of the scan."""
        if self.baseline or not self.notifier or not self.cfg["alerts"].get("send_immediately", True):
            return
        now = datetime.now(timezone.utc)
        for c in group:
            if c["platform"] not in self.enabled or "observation_id" not in c:
                continue
            k, d, h, peers = self._evaluate(c, now)
            if d.status == "confirmed":
                try:
                    self._send(s, k, c, d, h, peers, now, fresh=True)
                except Exception as e:  # noqa: BLE001 - a failed send must not stop the scan
                    log.warning("immediate alert for %s failed: %s", c.get("name"), e)

    def detect_and_alert(self, out: ScanOutcome, s=None) -> None:
        """End of scan: store every decision, update alert states, and send any
        qualifying deal that was not already alerted during the scan."""
        now = datetime.now(timezone.utc)
        decided: dict[str, tuple] = {}
        for c in self.product_obs:
            if c["platform"] not in self.enabled or "observation_id" not in c:
                continue
            k, d, h, peers = self._evaluate(c, now)
            if d.status == "below_threshold":
                decided.setdefault(k, ("below", c, d, h, peers))
                continue
            prev = decided.get(k)
            if prev and prev[0] != "below" and prev[2].score >= d.score:
                continue
            decided[k] = (d.status, c, d, h, peers)

        confirmed = []
        for k, (st, c, d, h, peers) in decided.items():
            if st == "below":
                continue
            metrics = {**d.metrics, "discount_pct": d.discount_pct,
                       "other_platforms": [{"platform": p["platform"], "price": p.get("price"), "mrp": p.get("mrp"),
                                            "in_stock": p.get("in_stock")} for p in peers]}
            self.db.add_deal(self.scan_id, self.loc["id"], c["product_key"], c["platform"], c["observation_id"],
                             d.status, d.score, d.reasons, metrics)
            if d.status == "confirmed":
                confirmed.append((d.score, k, c, d, h, peers))
                out.confirmed.append(k)
            elif d.status == "promising":
                out.promising.append(k)

        # Alert state transitions (only from a successful, location-verified scan).
        confirmed_keys = {k for _, k, *_ in confirmed}
        for row in self.db.all_alert_states(self.loc["id"]):
            key = row["key"]
            if not self._owns_key(key):
                continue
            if key in confirmed_keys or row["state"] in ("ended",) or key in self.unchanged_states:
                continue
            entry = decided.get(key)
            if entry is None:
                pk_plat = key.rsplit("|", 1)[0]
                if not self._was_looked_for(pk_plat):
                    continue
                if pk_plat in self.keys_seen:
                    self.db.upsert_alert_state(key, state="ended", unseen_count=0)
                else:
                    n = (row["unseen_count"] or 0) + 1
                    new = "ended" if n >= self.cfg["alerts"]["unseen_scans_before_ended"] else row["state"]
                    self.db.upsert_alert_state(key, unseen_count=n, state=new)
            else:
                c = entry[1]
                self.db.upsert_alert_state(key, state="out_of_stock" if not c.get("in_stock") else "ended",
                                           unseen_count=0)

        try:
            self._alert_confirmed(confirmed, s)
        finally:
            self._record_decisions(decided)
        out.alerts_sent, out.alerts_with_photo = self.alerts_sent, self.alerts_with_photo

    def _alert_confirmed(self, confirmed: list, s) -> None:
        now = datetime.now(timezone.utc)
        if self.baseline:
            for score, k, c, d, h, peers in confirmed:
                pack = parse_pack(c.get("pack_raw"))
                fp = dedup.fingerprint(c["product_key"], c["platform"], self.loc["id"], c["price"],
                                       pack.key if pack else (c.get("pack_raw") or ""))
                self.db.upsert_alert_state(k, last_fingerprint=fp, last_alert_price=c["price"], last_alert_at=iso(),
                                           state="active", unseen_count=0)
            log.info("baseline: %d current deals recorded as already alerted", len(confirmed))
            return
        if not self.notifier:
            return
        for score, k, c, d, h, peers in sorted(confirmed, key=lambda x: -x[0]):
            try:
                if self._send(s, k, c, d, h, peers, now, fresh=False) == "cap":
                    break
            except LocationDrift:
                log.warning("location changed during final re-check; no further alerts sent")
                break

    def _record_decisions(self, decided: dict) -> None:
        """Store each verified listing's outcome on its links, so an unchanged listing
        need not be re-opened next scan (see `_plan`)."""
        for k, (st, c, d, h, peers) in decided.items():
            if st == "confirmed":
                state = self.db.get_alert_state(k)
                done = bool(state and state["state"] == "active" and state["last_alert_price"] == c.get("price"))
                decision = "handled" if done else "pending"
            else:
                decision = st  # below | rejected | promising
            self.db.record_verification(self.loc["id"], c["platform"], c["product_key"], price=c.get("price"),
                                        mrp=c.get("mrp"), in_stock=c.get("in_stock"), decision=decision,
                                        at=c.get("observed_at"))


def correct_row_mrps(rows: list[dict], max_ratio: float) -> None:
    """Set `mrp_ref` on list rows whose MRP is wrong or missing while at least two other
    apps agree on the same product's (same name and pack) MRP (`units.reference_mrp`)."""
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        pack = parse_pack(r.get("pack_raw"))
        key = ((r.get("brand") or "").lower(), (r.get("name") or "").lower(), pack.key if pack else r.get("pack_raw"))
        groups.setdefault(key, []).append(r)
    for same in groups.values():
        for r in same:
            others = [o.get("mrp") for o in same if o is not r and o.get("platform") != r.get("platform")]
            ref, note = reference_mrp(r.get("mrp"), others, max_ratio)
            if note:
                r["mrp_ref"] = ref


class LocationDrift(RuntimeError):
    pass


DEALS_SOURCE = {"name": None, "path": "/deals", "source": "deals"}
# Outcomes after which an unchanged listing need not be opened again for a while.
SETTLED = {"below", "rejected", "promising", "handled"}


def _unchanged(link, r: dict) -> bool:
    """The listing shows the same price, MRP and stock as at its last product-page check."""
    if link["verified_at"] is None or link["verified_price"] != r.get("price") or link["verified_mrp"] != r.get("mrp"):
        return False
    return r.get("in_stock") is None or bool(link["verified_in_stock"]) == bool(r.get("in_stock"))


OBS_FIELDS = {"product_key", "qc_path", "name", "brand", "category", "pack_raw", "platform", "mrp", "price",
              "in_stock", "delivery_info", "unit_price_text", "url", "outbound_url", "image_url", "source",
              "offer_text", "site_badge", "observed_at"}
