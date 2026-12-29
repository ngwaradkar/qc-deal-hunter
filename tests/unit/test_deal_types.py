"""Product-type classification, tiers and the deal score."""
import copy

import pytest

from config import load_static_config
from intelligence.deal_types import classify, deal_score, load_types, min_good, tier


@pytest.fixture
def cfg():
    return copy.deepcopy(load_static_config())


def kind(cfg, name, context=None):
    return classify(name, context, load_types(cfg), cfg).id


def by_id(cfg, i):
    return next(t for t in load_types(cfg) if t.id == i)


@pytest.mark.parametrize("name", ["Amul Taaza Toned Milk", "Fortune Sunflower Refined Oil",
                                  "Aashirvaad Whole Wheat Atta", "Tata Salt", "Farm Fresh Eggs", "Toor Dal"])
def test_classify_staples(cfg, name):
    assert kind(cfg, name) == "staple"


@pytest.mark.parametrize("name", ["Parachute Coconut Hair Oil", "Ceramic Tea Cup Set", "Pigeon Rice Cooker",
                                  "Cadbury Dairy Milk Chocolate", "Johnson's Baby Oil", "Electric Kettle with Tea Strainer"])
def test_classify_exclusions(cfg, name):
    assert kind(cfg, name) != "staple"


def _labels():
    import json
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "fixtures" / "classification_labels.json"
    return json.loads(p.read_text(encoding="utf-8"))["labels"]


@pytest.mark.parametrize("name,context,expected", _labels())
def test_classify_reviewed_real_listings(cfg, name, context, expected):
    """Hand-labelled real listing names from production scans (V3 audit)."""
    assert kind(cfg, name, context) == expected


def test_non_food_words_apply_to_every_food_type(cfg):
    # One shared list: a gadget word keeps any food word from choosing a food type.
    for name in ("Mint Green Wireless Earbuds", "Orange Smartwatch", "Rice Cooker", "Masala Grinder Mixer",
                 "Instant Water Geyser", "Vegetable Chopper", "Desidiya Rice String Lights", "Dual Color Yoga Mat Orange",
                 "Cherry Black Backpack", "Penguin Jam Plush Soft Toy", "Glass Set (Rice Husk)", "Apple EarPods"):
        assert kind(cfg, name) not in ("staple", "packaged", "fresh"), name


def test_classify_fresh_packaged_other(cfg):
    assert kind(cfg, "Onion") == "fresh"
    assert kind(cfg, "Coriander Leaves") == "fresh"
    assert kind(cfg, "Lay's Classic Salted Potato Chips") == "packaged"
    assert kind(cfg, "Cadbury Dairy Milk Chocolate") == "packaged"
    assert kind(cfg, "Leopard Wireless Mouse") == "electronics"


def test_classify_uses_context_when_name_silent(cfg):
    assert kind(cfg, "Amaranth Red", "Leafy Vegetables") == "fresh"
    assert kind(cfg, "XYZ Gadget", "Price drops") == "other"
    assert kind(cfg, None, None) == "other"


def test_other_good_follows_threshold(cfg):
    cfg["threshold_percent"] = 80
    types = load_types(cfg)
    assert types[-1].id == "other" and types[-1].good == 80
    assert min_good(types) == by_id(cfg, "staple").good == 40


def test_levels_the_user_set(cfg):      # 2026-12-28; change them only on the user's request
    assert {t.id: t.good for t in load_types(cfg)} == {
        "staple": 40, "packaged": 40, "fresh": 40, "personal_care": 40, "shampoo": 80, "baby_wipes": 70, "electronics": 92,
        "phone": 92, "appliance": 92, "accessory": 95, "audio": 95, "power_bank": 95, "other": 90}


@pytest.mark.parametrize("name,context,exp", [
    ("Neutrogena Hydro Boost Serum 30 ml", "face serum", "personal_care"),
    ("Head & Shoulders Anti Dandruff Shampoo", "soap, shampoo", "shampoo"), ("Dove Bar", "soap, shampoo", "packaged"),
    ("Mamaearth Baby Wipes 72 pulls", "baby wipes", "baby_wipes"), ("Makeup Remover Wipes", None, "packaged"),
    ("Organic Tattva Suji", "atta, rice, dal", "staple"), ("Daawat Basmati Rice Jar", "atta, rice, dal", "packaged"),
    ("McCain Air Fryer French Fries", "noodles, frozen, instant", "packaged"),
    ("Portronics Toad 103", "mouse (electronics)", "electronics"), ("Bella Vita Honey Oud Perfume", "perfume", "other"),
    ("Lifelong Yoga Mat", "yoga mats", "other"), ("Decent Home Cotton Bedsheet", "bedsheets", "other")])
def test_each_group_gets_its_own_level(cfg, name, context, exp):
    assert kind(cfg, name, context) == exp


def test_tier_boundaries(cfg):
    s = by_id(cfg, "staple")
    assert tier(39.9, s) is None
    assert tier(40, s) == "good"
    assert tier(50, s) == "hot"
    assert tier(65, s) == "steal"
    assert tier(None, s) is None


def test_score(cfg):
    s, o = by_id(cfg, "staple"), by_id(cfg, "other")
    assert deal_score(40, s, None, None) == 40.0
    assert deal_score(52, s, 46.7, 42.9) == round(40 + 35 * 12 / 60 + 15 * 46.7 / 50 + 10 * 42.9 / 50, 1) == 69.6
    assert deal_score(100, o, 80, 80) == 100.0
    assert deal_score(95, o, -20, -5) == round(40 + 35 * 5 / 10, 1)


@pytest.mark.parametrize("name", [
    "Britannia Milk Bikis", "Ching's Egg Noodles", "Bread Pakoda", "Butter Chicken Masala", "Pav Bhaji Masala",
    "Paneer Tikka Masala", "Haldiram's Moong Dal Namkeen", "Dal Makhani Ready to Eat", "Amul Kool Milk Shake",
    "Rice Crackers", "Roasted Chana", "Tea Light Candles", "Egg Boiler", "Milk Frother", "Atta Kneader",
    "Flour Sifter", "Oil Massager", "Tea Tree Oil", "Butter Paper", "Milk Bottle"])
def test_processed_and_nonfood_are_not_staples(cfg, name):
    assert kind(cfg, name) != "staple"


def test_search_term_never_makes_a_staple(cfg):
    # Search "tea" / "rice" results whose names carry no staple word.
    assert kind(cfg, "Milton Thermosteel Flask", "tea") != "staple"
    assert kind(cfg, "Prestige Electric Cooker", "rice") != "staple"
    assert kind(cfg, "Amaranth Red", "Leafy Vegetables") == "fresh"


@pytest.mark.parametrize("name,exp", [
    ("Apple 20W USB-C Power Adapter", "other"), ("Apple iPhone Lightning Cable", "accessory"),
    ("Polo Mint", "packaged"), ("Lime Soda", "packaged"), ("Coconut Water", "packaged"),
    ("Kellogg's Corn Flakes", "packaged"), ("Red Chilli Powder", "packaged"), ("Ginger Garlic Paste", "packaged"),
    ("Amul Butter", "staple"), ("Fortune Rice Bran Oil", "staple"), ("Rice Flakes (Poha)", "staple")])
def test_brand_and_product_form_words(cfg, name, exp):
    assert kind(cfg, name) == exp


# Names from the 2026-12-07/08 alert review.
@pytest.mark.parametrize("name,exp", [
    ("Kent Classic Hot Air Fryer 4L 1300 W | 80% Less Oil | Instant Electric", "other"),
    ("Instant Brands Instant Pot Air Fryer, Vortex 6 Litre, Uses 95 % Less Oil 1500W", "other"),
    ("Quace Battery Tea Light | Pack of 3", "other"),
    ("Jensons Stainless Steel Tea & Milk Pan 1.1L | Heavy Gauge | Induction", "other"),
    ("Prestlee Stainless Steel Sauce Pan (16.5 cm, 1.1 L, Gas Compatible Only)", "other"),
    ("HASHWOW Powerful Milk Frother, Battery Operated, Stainless Steel Whisk", "other"),
    ("The Health Factory Zero Maida Rusk - Classic Milk", "packaged"),
    ("Daily Good Raisin Afghan | Kismish", "packaged"),
    ("Daily Good Unpolished Toor | Tur | Arhar Dal", "staple"),
    ("Elina Long Grain Rice", "staple"),
    ("Rajdhani Mota Poha", "staple"),
    ("NOICE Millet Murukku (Homestyle Recipe No Palm Oil Snacks & Namkeen)", "packaged")])
def test_review_names(cfg, name, exp):
    assert kind(cfg, name) == exp


def test_other_needs_genuine_drop(cfg):
    assert by_id(cfg, "other").min_below_usual == 30


def test_search_term_can_rule_out_a_type(cfg):
    # The same name is a cooking staple from a cooking-oil search, not from a hair-oil search.
    assert kind(cfg, "Parachute Coconut Oil", "Cooking Oil") == "staple"
    assert kind(cfg, "Parachute Coconut Oil", "hair oil") != "staple"
    assert kind(cfg, "Amul Butter", "butter") == "staple"


def test_cake_is_packaged_not_fruit(cfg):
    # The "cake" search category: a fruit word in a cake's name must not make it fresh produce.
    assert kind(cfg, "Plum Cake 300 g", "cake") == "packaged"
    assert kind(cfg, "Britannia Fruit Cake 100 g", "cake") == "packaged"
    assert kind(cfg, "Fresh Plum 500 g", "fruits") == "fresh"


@pytest.mark.parametrize("name,context,expected", [
    ("Redmi a7 pro 5g smartphone (4 gb, 128 gb, black)", "redmi phones (electronics)", "phone"),
    ("Samsung galaxy s25 fe 5g white 128 gb", "samsung phones (electronics)", "phone"),
    ("Homebasic steam iron (1000 w, blue)", "irons (electronics)", "appliance"),
    ("Lifelong air fryer llhf25 1 year warranty 1 pc", "air fryers (electronics)", "appliance"),
    ("Tekcool air fryer liner", "air fryers (electronics)", "electronics"),
    ("Samsung Galaxy S25 Silicone Case", "samsung phones (electronics)", "electronics"),
    ("Tempered Glass for Redmi Note 13", "redmi phones (electronics)", "accessory"),
    ("Redmi Buds 5 TWS Earbuds", "redmi phones (electronics)", "audio"),
    ("Universal Mobile Phone Holder", "phone accessories (electronics)", "electronics"),
    ("Tide power gel liquid detergent for front load washing machine", "detergent, floor cleaner", "packaged"),
    ("IceDot Mag Air Magnetic Mobile Phone Cooler", "phone accessories (electronics)", "electronics"),
    ("SUGAR Cosmetics La La Love Lipstick", "x", "other"),
    ("Galaxy Smooth Milk Chocolate Bar", "chocolate, sweets", "packaged"),
])
def test_phones_and_appliances_but_not_their_accessories(name, context, expected):
    assert classify(name, context, load_types(load_static_config())).id == expected


@pytest.mark.parametrize("name,context,exp", [
    ("Capsicum kitchen weighing scale", "capsicum", "other"), ("Capsicum cotton bath towel large size", "capsicum", "other"),
    ("Joyo better home bucket 25 ltr ice cabbage", "cabbage", "other"), ("Green capsicum", "capsicum", "fresh"),
    ("Fackelmann banana dividerslicer plastic", "banana", "other"), ("Lady s finger", "lady finger", "fresh"),
    ("Puma men outer wear t shirt sweet grapes", "grapes", "other"), ("Fresho brinjal green round", "brinjal", "fresh")])
def test_goods_found_by_a_vegetable_search_are_not_vegetables(cfg, name, context, exp):
    assert kind(cfg, name, context) == exp
