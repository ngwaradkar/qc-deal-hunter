import json
from datetime import datetime, timedelta, timezone

import pytest

from database.db import Database, iso
from database.old_prices import import_old_prices
from intelligence import history

NOW = datetime.now(timezone.utc)
KEY = "cap:blinkit:1"


def _file(tmp_path, places=("1", "2")):
    prices = [[iso(NOW - timedelta(days=d)), p] for d, p in ((14, 170.0), (13, 170.0), (12, 172.0))]
    item = {"platform": "blinkit", "name": "Ambrane cable", "pack": "1 pc", "mrp": 349.0, "prices": prices}
    f = tmp_path / "old.json"
    f.write_text(json.dumps({places[0]: {KEY: item}, **{p: {} for p in places[1:]}}), encoding="utf-8")
    return f


def test_old_prices_count_as_history_of_the_first_place_only(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    assert import_old_prices(db, _file(tmp_path), ["b", "a"]) == 3
    prior = [dict(r) for r in db.history("a", "blinkit", KEY, before_scan_id=1)]
    h = history.compute(prior, 119.0, NOW, 3, 12)
    assert h.sufficient and h.usual == 170.0 and h.change_vs_usual_pct == -30.0
    assert db.history("b", "blinkit", KEY, before_scan_id=1) == []


def test_import_runs_once(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    f = _file(tmp_path)
    assert import_old_prices(db, f, ["a", "b"]) == 3
    assert import_old_prices(db, f, ["a", "b"]) == 0
    assert len(db.history("a", "blinkit", KEY, before_scan_id=1)) == 3


def test_old_prices_survive_pruning_and_are_never_the_latest(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    real = db.add_observation(1, "a", {"product_key": KEY, "platform": "blinkit", "name": "x", "price": 139.0,
                                       "source": "category", "observed_at": iso(NOW)})
    import_old_prices(db, _file(tmp_path), ["a", "b"])
    db.prune({"category_observation_days": 3, "other_observation_days": 35})
    assert len(db.history("a", "blinkit", KEY, before_scan_id=2)) == 4
    assert db.latest_observation("a", "blinkit", KEY)["id"] == real


def test_no_file_is_fine_and_other_places_are_refused(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    assert import_old_prices(db, tmp_path / "none.json", ["a", "b"]) == 0
    with pytest.raises(ValueError):
        import_old_prices(db, _file(tmp_path), ["a"])
    assert db.history("a", "blinkit", KEY, before_scan_id=1) == []
