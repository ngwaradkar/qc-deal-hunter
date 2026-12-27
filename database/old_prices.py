"""One-time import of old QuickCompare prices as history of the same shop listings on
Catch-A-Price. The matching was done once, offline (same shop, place, MRP and pack, one
unambiguous name match); this only stores its result.

File: {place number: {product key: {platform, name, pack, mrp, prices: [[time, price], ...]}}},
places numbered in the order of their sorted ids."""
from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger("database.old_prices")
SOURCE = "old_quickcompare"        # not "category": those rows are pruned after a few days
DONE = "old_prices_imported"


def import_old_prices(db, path: Path, location_ids: list[str]) -> int:
    """Add the file's prices once; returns how many were added. The rows get negative ids and
    scan ids, so they always count as earlier than any real scan and never as the latest price."""
    if not path.exists() or db.get_setting(DONE):
        return 0
    data = json.loads(path.read_text(encoding="utf-8"))
    places = sorted(location_ids)
    if set(data) != {str(i) for i in range(1, len(places) + 1)}:
        raise ValueError("old prices are for a different set of places")
    rows = [(-i, place, key, p["name"], p["pack"], p["platform"], p["mrp"], price, SOURCE, at)
            for n, place in enumerate(places, 1) for key, p in data[str(n)].items()
            for i, (at, price) in enumerate(p["prices"], 1)]
    with db.conn() as c:
        first = min(0, c.execute("SELECT MIN(id) FROM observations").fetchone()[0] or 0)
        c.executemany("INSERT INTO observations(id,scan_id,location_id,product_key,name,pack_raw,platform,mrp,price,"
                      "source,observed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      [(first - i, *r) for i, r in enumerate(rows, 1)])
    db.set_setting(DONE, len(rows))
    log.info("%d old prices of %d listings added", len(rows), sum(len(v) for v in data.values()))
    return len(rows)
