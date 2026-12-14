"""👍/👎 buttons under each alert. A 👎 mutes that product for good (any price,
every app and location) until /unmute or a later 👍; votes on a brand or search category move similar deals
up or down. Feedback never changes discount levels."""
import copy
from datetime import datetime, timezone

import config
from database.db import Database
from intelligence.feedback import kind_of, preference_bonus, prefs_from_votes
from notifications.telegram import SendResult, TelegramClient


# ------------------------------------------------------------------ pure rules
def test_preference_bonus_from_brand_and_category_votes():
    prefs = {("brand", "noise"): 2, ("category", "hair oil"): -3}
    assert preference_bonus(prefs, "Noise", "earphones") == 10
    assert preference_bonus(prefs, "Dabur", "hair oil") == -10        # capped at two votes' worth
    assert preference_bonus(prefs, "Noise", "hair oil") == 0
    assert preference_bonus({}, "x", "y") == 0


def test_deals_page_is_not_a_kind_of_product():
    assert kind_of("Price drops") is None and kind_of("Price drops (/deals)") is None
    assert kind_of(" Hair Oil ") == "hair oil" and kind_of(None) is None


# ------------------------------------------------------------------ storage
def _db(tmp_path):
    return Database(tmp_path / "t.sqlite3")


def _alert(db, pk="pk1", price=100.0, brand="Dabur", category="hair oil"):
    return db.create_alert("fp-" + pk + str(price), f"{pk}|zepto|l", "new deal", 1, "fam",
                           product_key=pk, brand=brand, category=category, price=price, name="Coconut Oil")


def test_dislike_mutes_at_any_price(tmp_path):
    db = _db(tmp_path)
    a = _alert(db)
    assert db.record_feedback(a, -1)["name"] == "Coconut Oil"
    assert db.is_muted("pk1", 100.0) and db.is_muted("pk1", 120.0)
    assert db.is_muted("pk1", 10.0)              # even much cheaper: you said not for me
    assert not db.is_muted("other", 50.0)


def test_latest_vote_wins_and_unmute(tmp_path):
    db = _db(tmp_path)
    a = _alert(db)
    db.record_feedback(a, -1)
    db.record_feedback(a, +1)                    # changed your mind on the same alert
    assert not db.is_muted("pk1", 100.0)
    assert prefs_from_votes(db.latest_votes()) == {("brand", "dabur"): 1, ("category", "hair oil"): 1}
    b = _alert(db, pk="pk2", brand="Parachute")
    db.record_feedback(b, -1)
    assert [m["product_key"] for m in db.muted_products()] == ["pk2"]
    assert db.unmute("pk2") and not db.is_muted("pk2", 100.0)


def test_unknown_alert_is_ignored(tmp_path):
    assert _db(tmp_path).record_feedback(999, -1) is None


# ------------------------------------------------------------------ telegram buttons
def test_alert_keyboard_has_url_rows_and_a_feedback_row():
    kb = TelegramClient.keyboard([("🛍 View", "https://x.example/a"), ("bad", "javascript:x")], feedback_id=42)
    rows = kb["inline_keyboard"]
    assert rows[0] == [{"text": "🛍 View", "url": "https://x.example/a"}]
    assert [b["callback_data"] for b in rows[-1]] == ["fb:+:42", "fb:-:42"]
    assert all(len(b["callback_data"].encode()) <= 64 for b in rows[-1])
    assert TelegramClient.keyboard([], feedback_id=None) is None


class _Client(TelegramClient):
    """The real client with the Bot API call recorded instead of sent."""
    def __init__(self):  # no network client
        self.calls = []

    def call(self, method, payload, max_attempts=4):
        self.calls.append((method, payload))
        return SendResult("sent")


def _app(tmp_path, chat="1"):
    from types import SimpleNamespace

    from notifications.commands import CommandHandler
    db = _db(tmp_path)
    app = SimpleNamespace(db=db, client=_Client(), secrets=config.Secrets("t", chat, frozenset()),
                          cfg=lambda: config.merged_config({}))
    return app, CommandHandler(app), db


def _tap(data, chat="1", markup=None):
    return {"update_id": 5, "callback_query": {
        "id": "q1", "data": data, "from": {"id": 7},
        "message": {"message_id": 9, "chat": {"id": int(chat)},
                    "reply_markup": markup or {"inline_keyboard": [
                        [{"text": "🛍 View", "url": "https://x.example/a"}],
                        [{"text": "👍", "callback_data": "fb:+:1"}, {"text": "👎", "callback_data": "fb:-:1"}]]}}}}


def test_tap_records_vote_marks_choice_and_answers(tmp_path):
    app, h, db = _app(tmp_path)
    a = _alert(db)
    assert h.handle(_tap(f"fb:-:{a}")) is None
    assert db.is_muted("pk1", 100.0)
    methods = [m for m, _ in app.client.calls]
    assert methods == ["answerCallbackQuery", "editMessageReplyMarkup"]
    rows = app.client.calls[1][1]["reply_markup"]["inline_keyboard"]
    assert rows[0][0]["url"] == "https://x.example/a"               # shop links kept
    assert [b["text"] for b in rows[-1]] == ["👍", "👎 Not for me ✓"]
    assert "won't alert" in app.client.calls[0][1]["text"]


def test_tap_from_another_chat_is_ignored(tmp_path):
    app, h, db = _app(tmp_path)
    a = _alert(db)
    assert h.handle(_tap(f"fb:-:{a}", chat="2")) is None
    assert not db.is_muted("pk1", 100.0) and app.client.calls == []


def test_feedback_and_unmute_commands(tmp_path):
    _, h, db = _app(tmp_path)
    db.record_feedback(_alert(db), -1)
    db.record_feedback(_alert(db, pk="pk2", brand="Noise", category="earphones"), +1)
    msg = {"update_id": 1, "message": {"chat": {"id": 1}, "from": {"id": 7}, "text": "/feedback"}}
    text = h.handle(msg)
    assert "Coconut Oil" in text and "1." in text and "noise" in text.lower()
    msg["message"]["text"] = "/unmute 1"
    assert "Unmuted" in h.handle(msg) and not db.is_muted("pk1", 100.0)


# ------------------------------------------------------------------ scanner
class _Notifier:
    def __init__(self):
        self.sent = []

    def send_deal(self, c, d, h, peers, loc, reason, alert_id=None):
        self.sent.append((c["name"], alert_id))
        return SendResult("sent", 1, None)


def _candidate(sc, price=40.0, pk="pk1"):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    c = {"product_key": pk, "qc_path": "/p/singara-flour-500-g-1", "name": "Singara Flour", "brand": "bb Royal",
         "pack_raw": "500 g", "platform": "bigbasket", "mrp": 180.0, "price": price, "in_stock": True,
         "url": "https://quickcompare.in/p/singara-flour-500-g-1", "source": "product_page", "offer_text": "",
         "observed_at": now, "listing_name": "bb Royal Singara Flour", "listing_brand": "bb Royal",
         "name_verified": True, "verified_product_page": True, "card_pack_raw": "500 g", "peers": [],
         "category": "Atta"}
    c["observation_id"] = sc.record({k: v for k, v in c.items() if k in
                                     {"product_key", "qc_path", "name", "brand", "pack_raw", "platform", "mrp", "price",
                                      "in_stock", "url", "source", "offer_text", "observed_at"}})
    return c


def _scanner(db):
    from scanner.scan import LocationScanner
    cfg = copy.deepcopy(config.load_static_config())
    cfg["alerts"]["require_history"] = False   # alert mechanics, not deal proof
    n = _Notifier()
    sc = LocationScanner(db, cfg, {"id": "l", "label": "L", "enabled": True}, "test", notifier=n)
    sc.scan_id = db.start_scan("l", "test")
    return sc, n


def test_alert_carries_its_id_and_context(tmp_path):
    db = _db(tmp_path)
    sc, n = _scanner(db)
    sc._alert_now(None, [_candidate(sc)])
    (_, alert_id), = n.sent
    a = db.alert_by_id(alert_id)
    assert (a["product_key"], a["brand"], a["category"], a["price"]) == ("pk1", "bb Royal", "Atta", 40.0)


def test_muted_product_is_never_alerted_again(tmp_path):
    db = _db(tmp_path)
    a = _alert(db, pk="pk1", price=40.0, brand="bb Royal", category="Atta")
    db.record_feedback(a, -1)
    sc, n = _scanner(db)
    sc._alert_now(None, [_candidate(sc, price=40.0)])
    sc._alert_now(None, [_candidate(sc, price=35.0)])
    assert n.sent == []
    db.unmute("pk1")
    sc._alert_now(None, [_candidate(sc, price=35.0)])
    assert [s[0] for s in n.sent] == ["Singara Flour"]


def test_votes_move_similar_deals_in_the_score(tmp_path):
    db = _db(tmp_path)
    sc, _ = _scanner(db)
    base = sc._evaluate(_candidate(sc), datetime.now(timezone.utc))[1].score
    db.record_feedback(_alert(db, pk="other", brand="bb Royal", category="Atta"), +1)
    liked = sc._evaluate(_candidate(sc), datetime.now(timezone.utc))[1]
    assert liked.score == base + 10 and liked.metrics["feedback_bonus"] == 10
