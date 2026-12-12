"""Mock-data unit tests: location validation, robots rules, page parsers,
Telegram formatting/auth and duplicate-safe retries. No network."""
import json
from datetime import datetime, timezone

import httpx
import pytest

from config import load_static_config
from intelligence import detector, history
from notifications.commands import authorized, parse_command
from notifications.formatting import deal_message
from notifications.telegram import TelegramClient
from scanner import extract, robots
from scanner.location import evaluate

# Fictional location: tests never depend on the user's real addresses.
LOC = {"id": "test_loc", "label": "Sample Tower", "enabled": True, "expected_place_id": "TEST_PLACE_ID_123",
       "expected_formatted_address": "Sample Tower, Sector 5, Sample City, Maharashtra 400001",
       "expected_pincode": "400001", "expected_lat": 19.0, "expected_lon": 72.8}
GOOD = json.dumps({"latitude": 19.00001, "longitude": 72.80002,
                   "formatted_address": "Sample Tower, Sector 5, Sample City, Maharashtra 400001",
                   "place_id": "TEST_PLACE_ID_123", "pincode": "400001"})
TITLE = "Sample Tower, Sector 5, Sample City, Maharashtra 400001"


def test_location_ok():
    assert evaluate(GOOD, TITLE, LOC).ok


@pytest.mark.parametrize("mut,title", [
    ({"place_id": "other"}, TITLE), ({"pincode": "411011"}, TITLE), ({"latitude": 18.52}, TITLE),
    ({"formatted_address": "Bengaluru, Karnataka, India"}, TITLE), ({}, "Bengaluru"), ({}, None)])
def test_location_mismatch(mut, title):
    g = json.loads(GOOD)
    g.update(mut)
    chk = evaluate(json.dumps(g), title, LOC)
    assert not chk.ok and chk.problems


@pytest.mark.parametrize("geo", [None, "", "not json"])
def test_location_missing(geo):
    assert not evaluate(geo, TITLE, LOC).ok


ROBOTS = """User-agent: *
Allow: /
Disallow: /login
Disallow: /cart-comparison
Disallow: /geolocation
Disallow: /search$
"""


@pytest.mark.parametrize("path,ok", [("/", True), ("/deals", True), ("/c/milk?sort=discount_high_low", True),
                                     ("/search-results?q=curd", True), ("/search", False), ("/login", False),
                                     ("/cart-comparison", False), ("/geolocation", False)])
def test_robots(path, ok):
    assert robots.allowed(path, robots.parse(ROBOTS)) is ok


def test_parse_aria():
    a = extract.parse_aria("Zepto, ₹28, 8 min, 1 pack (500 ml)")
    assert a["platform"] == "zepto" and a["price"] == 28 and a["in_stock"] and a["pack_raw"] == "1 pack (500 ml)"
    b = extract.parse_aria("Milkbasket, ₹33, out of stock, 500 ML")
    assert b["platform"] == "milkbasket" and not b["in_stock"] and b["delivery_info"] is None
    c = extract.parse_aria("Flipkart Minutes, ₹31, 15 min, 500 ml")
    assert c["platform"] == "flipkart_minutes"
    assert extract.parse_aria("garbage") == {}


def test_parse_apps():
    text = "APPS · 9/9\nZepto\n7 min\n17\nresults\nJioMart\nClosed\n24\nresults\nInstamart\n19 min\n67\nresults"
    apps = extract.parse_apps(text)
    assert [(a["platform"], a["available"], a["results_count"]) for a in apps] == [
        ("zepto", True, 17), ("jiomart", False, 24), ("instamart", True, 67)]


def test_parse_deal_card():
    c = extract.parse_deal_card({"idx": 3, "platform_text": "Open on Swiggy", "name": "Phulwaa Fresh Roses",
                                 "mrp_text": "MRP ₹84", "price_text": "₹29", "off_text": "66% OFF",
                                 "badge": "Lowest ever · 100 g", "image": "https://x/y.png"})
    assert c["platform"] == "instamart" and c["mrp"] == 84 and c["price"] == 29 and c["pack_raw"] == "100 g"


def test_parse_product_card_stock():
    raw = {"idx": 0, "open_label": "Open in BigBasket", "brand": "Amul", "name": "Taaza Milk", "logo_alt": "BigBasket",
           "spans": ["Out of stock"], "mrp_text": None, "price_text": "₹31", "leaf_divs": ["Amul", "Taaza Milk", "500 ml", "₹6.2/100 ml"],
           "text": "Amul\nTaaza Milk\nOut of stock\n₹31\n500 ml\n₹6.2/100 ml"}
    c = extract.parse_product_card(raw)
    assert c["platform"] == "bigbasket" and c["in_stock"] is False and c["mrp"] is None and c["pack_raw"] == "500 ml"


# ------------------------------------------------------------- telegram
def upd(chat, user, text="/status"):
    return {"update_id": 1, "message": {"chat": {"id": chat}, "from": {"id": user}, "text": text}}


def test_auth():
    assert authorized(upd(111, 111), "111", frozenset({"111"}))
    assert not authorized(upd(222, 222), "111", frozenset({"111"}))
    assert not authorized(upd(111, 999), "111", frozenset({"111"}))
    assert not authorized(upd(111, 111), None, frozenset())


def test_parse_command():
    assert parse_command("/threshold@MyBot 80") == ("threshold", ["80"])
    assert parse_command("hello") == ("", [])


def _deal():
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    c = {"platform": "zepto", "name": "Singara <Flour>", "brand": "bb Royal", "mrp": 180.0, "price": 40.0,
         "in_stock": True, "pack_raw": "500 g", "url": "https://quickcompare.in/p/x", "outbound_url": None,
         "observed_at": now.isoformat(), "offer_text": "", "verified_product_page": True, "name_verified": True,
         "card_pack_raw": "500 g", "delivery_info": "8 min", "image_url": "https://img/x.jpg"}
    prior = [{"price": 100, "observed_at": "2026-12-05T12:00:00+00:00"}, {"price": 100, "observed_at": "2026-12-05T18:00:00+00:00"},
             {"price": 100, "observed_at": "2026-12-06T00:00:00+00:00"}]
    h = history.compute(prior, 40.0, now, 3, 12)
    cfg = load_static_config()
    d = detector.evaluate(c, h, [], cfg, {"zepto"}, now, True)
    return c, d, h


def test_deal_message_format():
    c, d, h = _deal()
    text, buttons, photo = deal_message(c, d, h, [{"platform": "blinkit", "price": 55.0, "in_stock": True}],
                                        LOC, "new deal")
    assert d.status == "confirmed"
    assert "Singara &lt;Flour&gt;" in text  # HTML escaped
    assert "<b>₹40</b>  (MRP ₹180)" in text and "78% off" in text
    assert "₹15 cheaper than Blinkit" in text and "8 min" in text
    assert buttons == [("🔍 Compare on QuickCompare", "https://quickcompare.in/p/x")]  # no fake View-deal URL
    assert photo == "https://img/x.jpg"


class _Transport(httpx.BaseTransport):
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def handle_request(self, request):
        self.calls += 1
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _client(responses):
    c = TelegramClient("123:SECRET", "111")
    t = _Transport(responses)
    c._client = httpx.Client(transport=t)
    return c, t


def test_retry_only_when_not_delivered(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    c, t = _client([httpx.ConnectError("boom"), httpx.Response(200, json={"ok": True, "result": {"message_id": 7}})])
    r = c.send_message("hi")
    assert r.status == "sent" and r.message_id == 7 and t.calls == 2


def test_ambiguous_timeout_not_resent(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    c, t = _client([httpx.ReadTimeout("slow"), httpx.Response(200, json={"ok": True, "result": {"message_id": 8}})])
    r = c.send_message("hi")
    assert r.status == "uncertain" and t.calls == 1


def test_429_retry_after(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    c, t = _client([httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 1}}),
                    httpx.Response(200, json={"ok": True, "result": {"message_id": 9}})])
    assert c.send_message("hi").status == "sent" and t.calls == 2


def test_photo_rejected_falls_back_but_uncertain_does_not(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    c, t = _client([httpx.Response(400, json={"ok": False, "description": "wrong file"}),
                    httpx.Response(200, json={"ok": True, "result": {"message_id": 10}})])
    assert c.send_rich("x", [], "https://img").status == "sent" and t.calls == 2
    c, t = _client([httpx.Response(502, json={})])
    assert c.send_rich("x", [], "https://img").status == "uncertain" and t.calls == 1


def test_token_redacted():
    c = TelegramClient("123:SECRET", "111")
    assert "SECRET" not in c.redact("https://api.telegram.org/bot123:SECRET/sendMessage")


NOW_T = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


def _milk(name="Taaza Toned Milk", brand="Amul", mrp=32.0, price=16.0, pack="500 ml", prior=(), peers=(), **kw):
    c = {"platform": "zepto", "name": name, "brand": brand, "mrp": mrp, "price": price, "in_stock": True,
         "pack_raw": pack, "card_pack_raw": pack, "url": "https://quickcompare.in/p/y", "delivery_info": "8 mins",
         "observed_at": NOW_T.isoformat(), "offer_text": "", "verified_product_page": True, "name_verified": True,
         "image_url": "https://cdn.example/img.jpg", **kw}
    from datetime import timedelta
    rows = [{"price": p, "observed_at": (NOW_T - timedelta(hours=6.0 * (len(prior) - i))).isoformat()}
            for i, p in enumerate(prior)]
    h = history.compute(rows, price, NOW_T, 3, 12)
    peers = list(peers)
    cfg = load_static_config()
    cfg["alerts"]["require_history"] = False   # message format, not deal proof, is tested here
    d = detector.evaluate(c, h, peers, cfg, {"zepto", "blinkit"}, NOW_T, True)
    return c, d, h, peers


def test_alert_is_short():
    c, d, h, peers = _milk(peers=[{"platform": "blinkit", "mrp": 32.0, "price": 28.0, "in_stock": True}])
    assert d.status == "confirmed", d.reasons
    text, buttons, photo = deal_message(c, d, h, peers, LOC, "new deal")
    lines = text.splitlines()
    assert len(lines) <= 5
    assert "GOOD DEAL" in lines[0] and "50% off" in lines[0] and "score" in lines[0]
    assert "<b>Amul Taaza Toned Milk</b> · 500 ml" in lines[1]
    assert "₹16" in lines[2] and "MRP ₹32" in lines[2]
    assert "Zepto" in lines[3] and "8 mins" in lines[3] and "Sample Tower" in lines[3]
    assert "₹12 cheaper than Blinkit" in text
    for gone in ("Fees", "Offer conditions", "Verified", "unverified"):
        assert gone not in text
    assert photo == "https://cdn.example/img.jpg" and buttons


def test_alert_long_name_fits_photo():
    c, d, h, peers = _milk(name="Wireless Mouse " + "x" * 400, brand="Leopard", mrp=999.0, price=99.0, pack="1 pc")
    text, _, photo = deal_message(c, d, h, peers, LOC, "new deal")
    assert len(text) <= 1024 and photo


def test_alert_history_lines():
    c, d, h, p = _milk()
    assert "no price history yet" in deal_message(c, d, h, p, LOC, "new deal")[0]
    c, d, h, p = _milk(prior=[30, 31, 30, 32])
    t = deal_message(c, d, h, p, LOC, "new deal")[0]
    assert "usual ₹30" in t and "Lowest we've seen" in t
    c, d, h, p = _milk(price=16.0, prior=[16, 17, 16, 16])
    assert "About its usual price" in deal_message(c, d, h, p, LOC, "new deal")[0]


def test_alert_variable_weight_and_realert_heading():
    c, d, h, p = _milk(name="Malai Paneer", mrp=100.0, price=40.0, pack="190-210g")
    text = deal_message(c, d, h, p, LOC, "back in stock")[0]
    assert "190-210g (variable weight)" in text
    assert text.splitlines()[0].startswith("<b>🔁 BACK IN STOCK · 🔥🔥")


def test_send_rich_reports_photo_or_text(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    c, t = _client([httpx.Response(200, json={"ok": True, "result": {"message_id": 3}})])
    assert c.send_rich("x", [], "https://img").kind == "photo"
    c, t = _client([httpx.Response(400, json={"ok": False, "description": "wrong file"}),
                    httpx.Response(200, json={"ok": True, "result": {"message_id": 4}})])
    r = c.send_rich("x", [], "https://img")
    assert r.status == "sent" and r.kind == "text"


@pytest.mark.parametrize("brand,name,exp", [
    ("Coriander", "Leaves", "Coriander Leaves"), ("bb Royal", "Singara Flour", "bb Royal Singara Flour"),
    ("Society", "Society Tea", "Society Tea"), ("Unbranded", "Amaranth Red Leaves", "Amaranth Red Leaves"),
    (None, "Potato", "Potato"),
])
def test_display_name(brand, name, exp):
    from notifications.formatting import display_name
    assert display_name(brand, name) == exp
