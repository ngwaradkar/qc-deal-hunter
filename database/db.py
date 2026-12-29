"""SQLite persistence. One short-lived connection per operation (WAL mode) so
the scan thread and the Telegram polling thread never share a connection."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  location_id TEXT NOT NULL,
  trigger TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,                -- running|ok|partial|failed|location_failed|blocked
  location_verified INTEGER DEFAULT 0,
  verified_address TEXT,
  error TEXT,
  observations INTEGER DEFAULT 0,
  products_seen INTEGER DEFAULT 0,
  categories_ok INTEGER DEFAULT 0,
  categories_failed INTEGER DEFAULT 0,
  product_pages INTEGER DEFAULT 0,
  deals_confirmed INTEGER DEFAULT 0,
  deals_promising INTEGER DEFAULT 0,
  alerts_sent INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS scan_categories (
  scan_id INTEGER NOT NULL,
  category TEXT NOT NULL,
  source TEXT,
  url TEXT,
  status TEXT NOT NULL,                -- ok|empty|failed|skipped
  groups_seen INTEGER DEFAULT 0,
  rows_seen INTEGER DEFAULT 0,
  site_summary TEXT,
  error TEXT,
  best_discount REAL                   -- best MRP discount of enabled platforms' rows; 0 = none; NULL = unknown
);
CREATE TABLE IF NOT EXISTS product_paths (
  product_key TEXT PRIMARY KEY,        -- key of a category listing that led to this product page
  qc_path TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS platform_status (
  scan_id INTEGER NOT NULL,
  location_id TEXT NOT NULL,
  platform TEXT NOT NULL,
  available INTEGER NOT NULL,
  delivery_text TEXT,
  results_count INTEGER,
  observed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS observations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scan_id INTEGER NOT NULL,
  location_id TEXT NOT NULL,
  product_key TEXT NOT NULL,
  qc_path TEXT,
  name TEXT NOT NULL,
  brand TEXT,
  category TEXT,
  pack_raw TEXT,
  pack_qty REAL,
  pack_unit TEXT,
  pack_count INTEGER,
  platform TEXT NOT NULL,
  mrp REAL,
  price REAL,
  discount_pct REAL,
  in_stock INTEGER,
  delivery_info TEXT,
  unit_price_text TEXT,
  url TEXT,
  outbound_url TEXT,
  image_url TEXT,
  source TEXT NOT NULL,                -- deals_card|category|product_page
  offer_text TEXT,
  site_badge TEXT,
  observed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_obs_key ON observations(location_id, platform, product_key, observed_at);
CREATE INDEX IF NOT EXISTS ix_obs_scan ON observations(scan_id);
CREATE TABLE IF NOT EXISTS deals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scan_id INTEGER NOT NULL,
  location_id TEXT NOT NULL,
  product_key TEXT NOT NULL,
  platform TEXT NOT NULL,
  observation_id INTEGER,
  status TEXT NOT NULL,                -- confirmed|promising|rejected
  score REAL,
  reasons TEXT,
  metrics TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_deals_scan ON deals(scan_id, status);
CREATE TABLE IF NOT EXISTS alert_state (
  key TEXT PRIMARY KEY,                -- product_key|platform|location
  last_fingerprint TEXT,
  last_alert_price REAL,
  last_alert_at TEXT,
  state TEXT,                          -- active|ended|out_of_stock
  unseen_count INTEGER DEFAULT 0,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  fingerprint TEXT NOT NULL,
  key TEXT NOT NULL,
  reason TEXT NOT NULL,
  status TEXT NOT NULL,                -- pending|sent|uncertain|failed
  message_id INTEGER,
  scan_id INTEGER,
  created_at TEXT NOT NULL,
  sent_at TEXT,
  error TEXT
);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT, -- order of votes: the latest vote on a product wins
  alert_id INTEGER NOT NULL UNIQUE,    -- one vote per alert message (a new tap replaces it)
  vote INTEGER NOT NULL,               -- +1 👍 | -1 👎
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS listing_links (
  location_id TEXT NOT NULL,
  platform TEXT NOT NULL,
  listing_key TEXT NOT NULL,           -- key of a category row / deals card (its own name and pack)
  page_key TEXT NOT NULL,              -- key of the same listing on its QuickCompare product page
  qc_path TEXT,
  verified_price REAL,                 -- last product-page verification of this listing
  verified_mrp REAL,
  verified_in_stock INTEGER,
  verified_at TEXT,
  decision TEXT,                       -- below | rejected | promising | handled | pending
  PRIMARY KEY (location_id, platform, listing_key)
);
CREATE INDEX IF NOT EXISTS ix_links_page ON listing_links(location_id, platform, page_key);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


# Candidates at/above their type's level, and what happened to them (NULL = scan predates V3).
ALERT_CONTEXT_COLUMNS = (("product_key", "TEXT"), ("brand", "TEXT"), ("category", "TEXT"), ("price", "REAL"),
                         ("name", "TEXT"))
SCAN_COVERAGE_COLUMNS = ("candidates", "candidates_verified", "skipped_unchanged", "prescreened", "deferred", "not_found")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None = None) -> str:
    return (dt or utcnow()).astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s)


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        with self.conn() as c:
            c.executescript(SCHEMA)
            cols = {r[1] for r in c.execute("PRAGMA table_info(scan_categories)")}
            if "best_discount" not in cols:  # databases created before this column existed
                c.execute("ALTER TABLE scan_categories ADD COLUMN best_discount REAL")
            if "family" not in {r[1] for r in c.execute("PRAGMA table_info(alerts)")}:
                c.execute("ALTER TABLE alerts ADD COLUMN family TEXT")  # product name sans variant words
            acols = {r[1] for r in c.execute("PRAGMA table_info(alerts)")}
            for col, typ in ALERT_CONTEXT_COLUMNS:  # what was alerted, for 👍/👎 feedback
                if col not in acols:
                    c.execute(f"ALTER TABLE alerts ADD COLUMN {col} {typ}")
            scols = {r[1] for r in c.execute("PRAGMA table_info(scans)")}
            for col in SCAN_COVERAGE_COLUMNS:  # verification coverage, added in V3
                if col not in scols:
                    c.execute(f"ALTER TABLE scans ADD COLUMN {col} INTEGER")

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=30000")
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    # ---------- settings ----------
    def get_setting(self, key: str, default=None):
        with self.conn() as c:
            r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r["value"]) if r else default

    def set_setting(self, key: str, value) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, json.dumps(value)))

    def overrides(self) -> dict:
        return self.get_setting("overrides", {}) or {}

    def update_overrides(self, **changes) -> dict:
        o = self.overrides()
        for k, v in changes.items():
            if isinstance(v, dict):
                o.setdefault(k, {}).update(v)
            else:
                o[k] = v
        self.set_setting("overrides", o)
        return o

    # ---------- scans ----------
    def start_scan(self, location_id: str, trigger: str) -> int:
        with self.conn() as c:
            cur = c.execute("INSERT INTO scans(location_id,trigger,started_at,status) VALUES(?,?,?, 'running')",
                            (location_id, trigger, iso()))
            return cur.lastrowid

    def finish_scan(self, scan_id: int, **fields) -> None:
        fields.setdefault("finished_at", iso())
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE scans SET {cols} WHERE id=?", (*fields.values(), scan_id))

    def prune(self, storage: dict) -> dict:
        """Drop old observations (category listings sooner, product pages / deal cards
        later) and deals whose observation is gone. Keeps the database small enough
        to carry between GitHub runs."""
        cat_days = int(storage.get("category_observation_days", 7))
        other_days = int(storage.get("other_observation_days", 35))
        now = datetime.now(timezone.utc)
        cut_cat = (now - timedelta(days=cat_days)).isoformat(timespec="seconds")
        cut_other = (now - timedelta(days=other_days)).isoformat(timespec="seconds")
        with self.conn() as c:
            a = c.execute("DELETE FROM observations WHERE source='category' AND observed_at < ?", (cut_cat,)).rowcount
            b = c.execute("DELETE FROM observations WHERE source!='category' AND observed_at < ?", (cut_other,)).rowcount
            d = c.execute("DELETE FROM deals WHERE observation_id NOT IN (SELECT id FROM observations)").rowcount
        return {"category": a, "other": b, "deals": d}

    def vacuum(self) -> None:
        c = sqlite3.connect(self.path, timeout=30)
        try:
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            c.execute("VACUUM")
        finally:
            c.close()

    def mark_stale_running_scans(self) -> int:
        """A process crash leaves scans 'running'; they must show as failed,
        never as a clean scan with 0 deals."""
        with self.conn() as c:
            cur = c.execute("UPDATE scans SET status='failed', error=COALESCE(error,'process ended during scan'), "
                            "finished_at=? WHERE status='running'", (iso(),))
            return cur.rowcount

    def add_scan_category(self, scan_id: int, **f) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO scan_categories(scan_id,category,source,url,status,groups_seen,rows_seen,site_summary,error,"
                      "best_discount) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (scan_id, f["category"], f.get("source"), f.get("url"), f["status"], f.get("groups_seen", 0),
                       f.get("rows_seen", 0), f.get("site_summary"), f.get("error"), f.get("best_discount")))

    def category_recent(self, location_id: str, url: str, n: int = 2) -> list:
        """Last `n` completed (ok/empty) reads of a category page for a location, newest first."""
        with self.conn() as c:
            return c.execute(
                "SELECT s.started_at, sc.status, sc.best_discount FROM scan_categories sc JOIN scans s ON s.id=sc.scan_id"
                " WHERE s.location_id=? AND sc.url=? AND sc.status IN ('ok','empty') ORDER BY s.id DESC LIMIT ?",
                (location_id, url, n)).fetchall()

    def get_product_path(self, product_key: str) -> str | None:
        with self.conn() as c:
            r = c.execute("SELECT qc_path FROM product_paths WHERE product_key=?", (product_key,)).fetchone()
            return r["qc_path"] if r else None

    def set_product_path(self, product_key: str, qc_path: str) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO product_paths(product_key,qc_path,updated_at) VALUES(?,?,?) ON CONFLICT(product_key)"
                      " DO UPDATE SET qc_path=excluded.qc_path, updated_at=excluded.updated_at", (product_key, qc_path, iso()))

    def add_platform_status(self, scan_id: int, location_id: str, rows: list[dict]) -> None:
        with self.conn() as c:
            c.executemany("INSERT INTO platform_status(scan_id,location_id,platform,available,delivery_text,results_count,observed_at)"
                          " VALUES(?,?,?,?,?,?,?)",
                          [(scan_id, location_id, r["platform"], int(r["available"]), r.get("delivery_text"),
                            r.get("results_count"), iso()) for r in rows])

    def last_scans(self, limit: int = 10, location_id: str | None = None) -> list[sqlite3.Row]:
        q = "SELECT * FROM scans"
        args: tuple = ()
        if location_id:
            q += " WHERE location_id=?"
            args = (location_id,)
        q += " ORDER BY id DESC LIMIT ?"
        with self.conn() as c:
            return c.execute(q, (*args, limit)).fetchall()

    def scans_between(self, start: str, end: str) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT * FROM scans WHERE started_at>=? AND started_at<? ORDER BY id", (start, end)).fetchall()

    def last_list_reads(self, location_id: str) -> dict[str, int]:
        """The latest scan that tried each list at this location."""
        with self.conn() as c:
            return dict(c.execute("SELECT x.category, MAX(x.scan_id) FROM scan_categories x JOIN scans s ON s.id=x.scan_id "
                                  "WHERE s.location_id=? GROUP BY x.category", (location_id,)).fetchall())

    def scan_categories(self, scan_id: int) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT * FROM scan_categories WHERE scan_id=?", (scan_id,)).fetchall()

    def platform_status_for_scan(self, scan_id: int) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT * FROM platform_status WHERE scan_id=?", (scan_id,)).fetchall()

    # ---------- observations ----------
    def add_observation(self, scan_id: int, location_id: str, o: dict) -> int:
        cols = ["scan_id", "location_id", "product_key", "qc_path", "name", "brand", "category", "pack_raw", "pack_qty",
                "pack_unit", "pack_count", "platform", "mrp", "price", "discount_pct", "in_stock", "delivery_info",
                "unit_price_text", "url", "outbound_url", "image_url", "source", "offer_text", "site_badge", "observed_at"]
        vals = {**o, "scan_id": scan_id, "location_id": location_id}
        vals.setdefault("observed_at", iso())
        with self.conn() as c:
            cur = c.execute(f"INSERT INTO observations({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                            [vals.get(k) for k in cols])
            return cur.lastrowid

    # ---------- listing <-> product page identity ----------
    def link_listing(self, location_id: str, platform: str, listing_key: str, page_key: str, qc_path: str) -> None:
        """Record that a category row / deals card is this product page's listing (same platform and pack).
        A row whose key equals the page key is linked too: the link also carries its last verification."""
        with self.conn() as c:
            c.execute("INSERT INTO listing_links(location_id,platform,listing_key,page_key,qc_path) VALUES(?,?,?,?,?)"
                      " ON CONFLICT(location_id,platform,listing_key) DO UPDATE SET page_key=excluded.page_key,"
                      " qc_path=excluded.qc_path", (location_id, platform, listing_key, page_key, qc_path))

    def record_verification(self, location_id: str, platform: str, page_key: str, *, price, mrp, in_stock,
                            decision: str, at: str | None = None) -> None:
        """Snapshot of the latest product-page verification on every listing linked to `page_key`."""
        with self.conn() as c:
            c.execute("UPDATE listing_links SET verified_price=?, verified_mrp=?, verified_in_stock=?, verified_at=?,"
                      " decision=? WHERE location_id=? AND platform=? AND page_key=?",
                      (price, mrp, None if in_stock is None else int(bool(in_stock)), at or iso(), decision,
                       location_id, platform, page_key))

    def get_link(self, location_id: str, platform: str, listing_key: str):
        with self.conn() as c:
            return c.execute("SELECT * FROM listing_links WHERE location_id=? AND platform=? AND listing_key=?",
                             (location_id, platform, listing_key)).fetchone()

    def identity_keys(self, location_id: str, platform: str, key: str) -> list[str]:
        """`key` plus every key known to name the same listing (its product page and the rows linked to it)."""
        with self.conn() as c:
            pages = {r[0] for r in c.execute("SELECT page_key FROM listing_links WHERE location_id=? AND platform=?"
                                             " AND listing_key=?", (location_id, platform, key))} | {key}
            marks = ",".join("?" * len(pages))
            rows = c.execute(f"SELECT listing_key FROM listing_links WHERE location_id=? AND platform=?"
                             f" AND page_key IN ({marks})", (location_id, platform, *pages)).fetchall()
        return sorted(pages | {r[0] for r in rows})

    def history(self, location_id: str, platform: str, product_key: str | list[str], before_scan_id: int,
                since: str | None = None) -> list[sqlite3.Row]:
        """Prior observations (excluding the current scan) - one per scan, the
        most authoritative source wins (product page > category > card).
        `product_key` may be a list of keys naming the same listing (`identity_keys`)."""
        keys = [product_key] if isinstance(product_key, str) else list(product_key)
        q = (f"SELECT * FROM observations WHERE location_id=? AND platform=? AND product_key IN"
             f" ({','.join('?' * len(keys))}) AND scan_id<? AND price IS NOT NULL")
        args: list = [location_id, platform, *keys, before_scan_id]
        if since:
            q += " AND observed_at>=?"
            args.append(since)
        q += " ORDER BY observed_at"
        with self.conn() as c:
            rows = c.execute(q, args).fetchall()
        rank = {"product_page": 0, "category": 1, "deals_card": 2}
        best: dict[int, sqlite3.Row] = {}
        for r in rows:
            cur = best.get(r["scan_id"])
            if cur is None or rank.get(r["source"], 9) < rank.get(cur["source"], 9):
                best[r["scan_id"]] = r
        return sorted(best.values(), key=lambda r: r["observed_at"])

    def observations_for_scan(self, scan_id: int) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT * FROM observations WHERE scan_id=?", (scan_id,)).fetchall()

    def search_products(self, text: str, location_id: str | None = None, limit: int = 8) -> list[sqlite3.Row]:
        q = ("SELECT location_id, platform, product_key, MAX(name) name, MAX(brand) brand, MAX(pack_raw) pack_raw, "
             "COUNT(*) n, MAX(observed_at) last_seen FROM observations WHERE (name LIKE ? OR brand LIKE ?)")
        args: list = [f"%{text}%", f"%{text}%"]
        if location_id:
            q += " AND location_id=?"
            args.append(location_id)
        q += " GROUP BY location_id, platform, product_key ORDER BY last_seen DESC LIMIT ?"
        with self.conn() as c:
            return c.execute(q, (*args, limit)).fetchall()

    def latest_observation(self, location_id: str, platform: str, product_key: str):
        with self.conn() as c:
            return c.execute("SELECT * FROM observations WHERE location_id=? AND platform=? AND product_key=? "
                             "ORDER BY id DESC LIMIT 1", (location_id, platform, product_key)).fetchone()

    def count_observations_between(self, start: str, end: str) -> dict:
        with self.conn() as c:
            r = c.execute("SELECT COUNT(*) n, COUNT(DISTINCT location_id||platform||product_key) p, "
                          "COUNT(DISTINCT category) cats FROM observations WHERE observed_at>=? AND observed_at<?",
                          (start, end)).fetchone()
        return dict(r)

    # ---------- deals ----------
    def add_deal(self, scan_id: int, location_id: str, product_key: str, platform: str, observation_id: int,
                 status: str, score: float | None, reasons: list[str], metrics: dict) -> int:
        with self.conn() as c:
            cur = c.execute("INSERT INTO deals(scan_id,location_id,product_key,platform,observation_id,status,score,reasons,metrics,created_at)"
                            " VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (scan_id, location_id, product_key, platform, observation_id, status, score,
                             json.dumps(reasons, ensure_ascii=False), json.dumps(metrics, ensure_ascii=False), iso()))
            return cur.lastrowid

    def deals_for_scan(self, scan_id: int, status: str) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT d.*, o.* , d.id AS deal_id, d.status AS deal_status FROM deals d "
                             "JOIN observations o ON o.id=d.observation_id WHERE d.scan_id=? AND d.status=? "
                             "ORDER BY d.score DESC", (scan_id, status)).fetchall()

    def latest_ok_scan(self, location_id: str):
        with self.conn() as c:
            return c.execute("SELECT * FROM scans WHERE location_id=? AND status IN ('ok','partial') ORDER BY id DESC LIMIT 1",
                             (location_id,)).fetchone()

    def deals_between(self, start: str, end: str, status: str) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT d.*, o.*, d.id AS deal_id FROM deals d JOIN observations o ON o.id=d.observation_id "
                             "WHERE d.created_at>=? AND d.created_at<? AND d.status=? ORDER BY d.score DESC",
                             (start, end, status)).fetchall()

    # ---------- alert dedup ----------
    def get_alert_state(self, key: str):
        with self.conn() as c:
            return c.execute("SELECT * FROM alert_state WHERE key=?", (key,)).fetchone()

    def all_alert_states(self, location_id: str) -> list[sqlite3.Row]:
        with self.conn() as c:
            suffix = f"|{location_id}"  # exact suffix: '_' in an id must not act as a LIKE wildcard
            return c.execute("SELECT * FROM alert_state WHERE substr(key, -?) = ?",
                             (len(suffix), suffix)).fetchall()

    def upsert_alert_state(self, key: str, **f) -> None:
        f["updated_at"] = iso()
        with self.conn() as c:
            exists = c.execute("SELECT 1 FROM alert_state WHERE key=?", (key,)).fetchone()
            if exists:
                c.execute(f"UPDATE alert_state SET {', '.join(k + '=?' for k in f)} WHERE key=?", (*f.values(), key))
            else:
                f["key"] = key
                c.execute(f"INSERT INTO alert_state({','.join(f)}) VALUES({','.join('?' * len(f))})", tuple(f.values()))

    def alert_already_sent(self, fingerprint: str) -> bool:
        with self.conn() as c:
            return c.execute("SELECT 1 FROM alerts WHERE fingerprint=? AND status IN ('sent','uncertain','pending')",
                             (fingerprint,)).fetchone() is not None

    def create_alert(self, fingerprint: str, key: str, reason: str, scan_id: int | None,
                     family: str | None = None, *, product_key: str | None = None, brand: str | None = None,
                     category: str | None = None, price: float | None = None, name: str | None = None) -> int:
        with self.conn() as c:
            cur = c.execute("INSERT INTO alerts(fingerprint,key,reason,status,scan_id,created_at,family,"
                            "product_key,brand,category,price,name) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                            (fingerprint, key, reason, "pending", scan_id, iso(), family,
                             product_key, brand, category, price, name))
            return cur.lastrowid

    def alert_by_id(self, alert_id: int) -> sqlite3.Row | None:
        with self.conn() as c:
            return c.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()

    # ------------------------------------------------------------ 👍/👎 feedback
    def record_feedback(self, alert_id: int, vote: int) -> dict | None:
        """Store a vote on an alert (a later tap on the same alert replaces it).
        Returns the alert, or None for an alert this database does not know."""
        a = self.alert_by_id(alert_id)
        if a is None or not a["product_key"]:
            return None
        with self.conn() as c:
            c.execute("DELETE FROM feedback WHERE alert_id=?", (alert_id,))
            c.execute("INSERT INTO feedback(alert_id,vote,at) VALUES(?,?,?)", (alert_id, 1 if vote > 0 else -1, iso()))
        return dict(a)

    _LATEST_VOTES = ("SELECT f.id, f.vote, f.at, a.product_key, a.brand, a.category, a.price, a.name FROM feedback f"
                     " JOIN alerts a ON a.id=f.alert_id WHERE f.id IN (SELECT MAX(f2.id) FROM feedback f2"
                     " JOIN alerts a2 ON a2.id=f2.alert_id GROUP BY a2.product_key)")

    def latest_votes(self) -> list[sqlite3.Row]:
        """Each product's latest vote, oldest first."""
        with self.conn() as c:
            return c.execute(self._LATEST_VOTES + " ORDER BY f.id").fetchall()

    def is_muted(self, product_key: str, price: float | None) -> bool:
        """👎 mutes a product for good, at any price, on every app and location
        (`/unmute` or a later 👍 on it lifts it). `price` is kept for callers."""
        with self.conn() as c:
            r = c.execute(self._LATEST_VOTES + " AND a.product_key=?", (product_key,)).fetchone()
        return bool(r and r["vote"] < 0)

    def muted_products(self) -> list[sqlite3.Row]:
        return [r for r in self.latest_votes() if r["vote"] < 0]

    def unmute(self, product_key: str) -> bool:
        with self.conn() as c:
            return c.execute("DELETE FROM feedback WHERE vote < 0 AND alert_id IN"
                             " (SELECT id FROM alerts WHERE product_key=?)", (product_key,)).rowcount > 0

    def recent_alert_families(self, location_id: str, since: str) -> list[str]:
        """Product families alerted (or possibly alerted) for a location since `since`."""
        with self.conn() as c:
            return [r[0] for r in c.execute(
                "SELECT DISTINCT family FROM alerts WHERE family IS NOT NULL AND substr(key, -?) = ? AND created_at >= ?"
                " AND status IN ('sent','uncertain','pending')", (len(f"|{location_id}"), f"|{location_id}", since))]

    def update_alert(self, alert_id: int, **f) -> None:
        with self.conn() as c:
            c.execute(f"UPDATE alerts SET {', '.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), alert_id))

    def alerts_between(self, start: str, end: str) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT * FROM alerts WHERE created_at>=? AND created_at<?", (start, end)).fetchall()
