"""Catch-A-Price reader, on trimmed samples of the real pages (2026-12-27)."""
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from scanner import catchaprice as cap

FIX = Path(__file__).parents[1] / "fixtures"


@pytest.fixture(scope="module")
def raw():
    """The page scripts run once, in a real browser, on each saved sample."""
    out = {}
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        page = b.new_page()
        for name, js in (("covers", cap.CARDS_JS), ("atta", cap.CARDS_JS), ("product", cap.PRODUCT_JS)):
            page.set_content((FIX / f"cap_{name}.html").read_text(encoding="utf-8"))
            out[name] = page.evaluate(js)
        b.close()
    return out


def _offers(raw, name):
    return {o["product_key"]: o for c in raw[name] for o in cap.parse_card(c)}


def test_cards_give_shop_price_mrp_pack_and_delivery(raw):
    o = _offers(raw, "atta")["cap:bigbasket:204629"]
    assert (o["price"], o["mrp"], o["pack_raw"], o["platform"]) == (328.0, 384.0, "5 kg", "bigbasket")
    assert o["name"] == "Aashirvaad select atta 5 kg pouch" and o["brand"] == "Aashirvaad"
    assert o["delivery_info"] and "₹" not in o["delivery_info"]
    assert o["name_verified"]


def test_samples_are_read_completely(raw):
    assert len(raw["covers"]) == len(raw["atta"]) == 20
    for name in ("covers", "atta"):
        assert all(c["name"] and c["pack"] and c["offers"] for c in raw[name])


def test_product_page_shows_the_same_offers_as_its_card(raw):
    page = {o["product_key"]: o for o in cap.parse_card(raw["product"])}
    card = _offers(raw, "atta")
    shared = page.keys() & card.keys()
    assert len(shared) >= 3
    assert all((page[k]["price"], page[k]["mrp"], page[k]["pack_raw"]) ==
               (card[k]["price"], card[k]["mrp"], card[k]["pack_raw"]) for k in shared)


# ------------------------------------------------------------------ shop links
@pytest.mark.parametrize("shop, url, pid, name", [
    ("blinkit", "https://blinkit.com/prn/striff-mobspin-(black)/prid/686686", "686686", "striff mobspin (black)"),
    ("blinkit", "https://blinkit.com/prn/case-(for-iphone-13/14,-clear)/prid/670411", "670411",
     "case (for iphone 13/14, clear)"),
    ("zepto", "https://www.zepto.com/pn/usb-a-cable/pvid/96d5625e-dfcb", "96d5625e-dfcb", "usb a cable"),
    ("bigbasket", "https://www.bigbasket.com/pd/204629/select-atta-5-kg/", "204629", "select atta 5 kg"),
    ("flipkart_minutes", "https://www.flipkart.com/act-ii/p/itm850ab?pid=POP1&lid=x", "POP1", "act ii"),
    ("instamart", "https://www.swiggy.com/instamart/item/3XGQ0FMQKO", "3XGQ0FMQKO", None),
    ("jiomart", "https://www.jiomart.com/p/groceries/ambrane-raap-m20-74442508", "74442508", "ambrane raap m20"),
    ("dmart", "https://www.dmart.in/product/select-atta?selectedProd=11159", "11159", "select atta"),
    ("blinkit", "https://blinkit.com/offers", None, None),
])
def test_shop_link(shop, url, pid, name):
    assert cap.parse_link(shop, url) == (pid, name)


def _card(*offers, name="boAt Rockerz 425 Bluetooth Headphones", brand="boAt", pack="1 pc"):
    return {"brand": brand, "name": name, "pack": pack, "image": None,
            "offers": [{"shop": s, "url": u, "amounts": a, "delivery": "10 mins"} for s, u, a in offers]}


Z425 = ("zepto", "https://www.zepto.com/pn/boat-rockerz-425-bluetooth-headphones/pvid/z1", ["₹ 1299", "₹ 2999"])
B650 = ("blinkit", "https://blinkit.com/prn/boat-rockerz-650-pro-bluetooth-headphones/prid/2", ["₹ 3099", "₹ 8990"])


def test_other_models_on_a_card_are_rejected_and_never_peers():
    z, b = cap.parse_card(_card(Z425, B650))
    assert z["name_verified"] and not b["name_verified"]
    assert z["peers"] == [] and z["product_key"] != b["product_key"]


def test_one_amount_means_the_mrp_is_not_shown():
    o, = cap.parse_card(_card((*Z425[:2], ["₹ 1299"])))
    assert (o["price"], o["mrp"]) == (1299.0, None)


def test_unavailable_offer_is_unknown_not_out_of_stock():
    assert cap.parse_card(_card((*Z425[:2], []))) == []


def test_other_pack_size_in_the_link_is_rejected():
    c = _card(("bigbasket", "https://www.bigbasket.com/pd/1/select-atta-10-kg/", ["₹ 500", "₹ 700"]),
              name="Select Atta", brand=None, pack="5 kg")
    assert not cap.parse_card(c)[0]["name_verified"]


def test_instamart_needs_a_matching_mrp_or_to_be_alone():
    def swiggy(mrp):
        return ("swiggy", "https://www.swiggy.com/instamart/item/S1", ["₹ 900", mrp])
    assert cap.parse_card(_card(Z425, swiggy("₹ 2999")))[1]["name_verified"]
    assert not cap.parse_card(_card(Z425, swiggy("₹ 8990")))[1]["name_verified"]
    assert not cap.parse_card(_card(B650, swiggy("₹ 8990")))[1]["name_verified"]   # vouched by a rejected shop
    assert cap.parse_card(_card(swiggy("₹ 8990")))[0]["name_verified"]
    unavailable = (*Z425[:2], [])
    assert not cap.parse_card(_card(unavailable, swiggy("₹ 8990")))[0]["name_verified"]


def test_capacity_and_units_are_not_model_numbers():
    assert cap.same_model("Ambrane cable 60W 480mbps", "Ambrane 65W cable")
    assert not cap.same_model("Power bank 10000 mah", "Power bank 20000 mah")


# ------------------------------------------------------------------ place
LOC = {"search_query": "Shop Area", "expected_formatted_address": "Shop, Secret Road, Area", "expected_pincode": "400001",
       "expected_lat": 19.0, "expected_lon": 73.0}


def test_place_accepted_only_near_and_with_the_right_pin():
    ok = {"lat": "19.001", "lon": "73.0", "pincode": "400001", "address": "x"}
    assert cap.evaluate_place(ok, LOC).ok
    assert not cap.evaluate_place({**ok, "pincode": "400002"}, LOC).ok
    assert not cap.evaluate_place({**ok, "lat": "19.05"}, LOC).ok
    for nothing in (None, {}, {"lat": None, "lon": None}, {"lat": "abc", "lon": "1"}):
        assert not cap.evaluate_place(nothing, LOC).ok


def test_place_problems_never_name_the_address():
    bad = {"lat": "19.05", "lon": "73.0", "pincode": "400002", "address": "Shop, Secret Road, Area"}
    text = " ".join(cap.evaluate_place(bad, LOC).problems)
    assert "Secret" not in text and "19.0" not in text and "4000" not in text


def test_every_form_of_the_address_is_tried_once():
    assert cap.place_queries(LOC) == ["Shop Area", "Shop, Secret Road, Area", "Shop Area 400001"]
    assert cap.place_queries({**LOC, "expected_formatted_address": "Shop Area"}) == ["Shop Area", "Shop Area 400001"]


def test_list_can_be_a_search():
    assert cap.list_path({"name": "x", "search": "air fryer", "loads": 1}) == "/grocery/s/air%20fryer"
