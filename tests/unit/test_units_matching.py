"""Mock-data unit tests: price math, pack parsing, matching. No network."""
import pytest

from intelligence.matching import match, name_similarity, product_key
from intelligence.units import (all_rupees, best_before, mrp_discount, packs_equal, parse_pack, parse_rupees,
                                unit_price)


@pytest.mark.parametrize("text,val", [("₹1,499", 1499.0), ("MRP ₹180", 180.0), ("₹8.5/100 ml", 8.5), ("", None),
                                      (None, None), ("free", None)])
def test_parse_rupees(text, val):
    assert parse_rupees(text) == val


def test_all_rupees():
    assert all_rupees("₹32 ₹28 ₹5.6/100 ml") == [32.0, 28.0, 5.6]


@pytest.mark.parametrize("mrp,price,exp", [(180, 40, 77.78), (100, 25, 75.0), (100, 100, 0.0), (0, 10, None),
                                           (100, 0, None), (None, 10, None), (50, 60, None), (-5, 1, None)])
def test_mrp_discount(mrp, price, exp):
    assert mrp_discount(mrp, price) == exp


@pytest.mark.parametrize("raw,qty,unit,count", [
    ("500 g", 500, "g", 1), ("1 kg", 1000, "g", 1), ("0.5 kg", 500, "g", 1), ("1 ltr", 1000, "ml", 1),
    ("1 L", 1000, "ml", 1), ("500 ML", 500, "ml", 1), ("1 pack (500 ml)", 500, "ml", 1), ("3 × 35 g", 105, "g", 3),
    ("2 x 225 g", 450, "g", 2), ("1 ltr x 3", 3000, "ml", 3), ("1 ltr x 12", 12000, "ml", 12),
    ("New Born | 36 Pcs", 36, "pc", 36), ("1 U", 1, "pc", 1), ("1 unit", 1, "pc", 1), ("1 pc", 1, "pc", 1),
])
def test_parse_pack(raw, qty, unit, count):
    p = parse_pack(raw)
    assert p is not None and p.qty == pytest.approx(qty) and p.unit == unit and p.count == count


@pytest.mark.parametrize("raw", ["", None, "assorted", "Lowest ever", "200 g - 300 ml"])
def test_parse_pack_refuses_to_guess(raw):
    assert parse_pack(raw) is None


@pytest.mark.parametrize("raw,lo,hi,unit,key", [
    ("190-210g", 190, 210, "g", "190-210g"), ("200 g - 300 g", 200, 300, "g", "200-300g"),
    ("0.95-1.05Kg", 950, 1050, "g", "950-1050g"), ("1 pc (400 g - 600 g)", 400, 600, "g", "400-600g"),
    ("1 Pc (200-300 g)", 200, 300, "g", "200-300g"), ("250 - 300 g", 250, 300, "g", "250-300g"),
])
def test_parse_pack_variable_weight(raw, lo, hi, unit, key):
    p = parse_pack(raw)
    assert p is not None and p.approx and (p.lo, p.hi, p.unit, p.key) == (lo, hi, unit, key)
    assert p.qty == pytest.approx((lo + hi) / 2)


def test_variable_weight_pack_equality():
    assert packs_equal(parse_pack("1 pc (400 g - 600 g)"), parse_pack("400-600g"))
    assert not packs_equal(parse_pack("400-600g"), parse_pack("500 g"))
    assert not packs_equal(parse_pack("190-210g"), parse_pack("280-320g"))


def test_exact_outer_weight_beats_approx_inner_count():
    p = parse_pack("500 g (4 pcs - 5 pcs)")
    assert p is not None and not p.approx and p.qty == 500 and p.unit == "g"


def test_packs_equal_and_unit_price():
    assert packs_equal(parse_pack("1 L"), parse_pack("1000 ml"))
    assert packs_equal(parse_pack("1 pack (500 ml)"), parse_pack("500 ML"))
    assert not packs_equal(parse_pack("500 g"), parse_pack("500 ml"))
    assert not packs_equal(parse_pack("500 g"), parse_pack("1 kg"))
    assert unit_price(40, parse_pack("500 g")) == (8.0, "100g")
    assert unit_price(99, parse_pack("3 pcs")) == (33.0, "pc")


def test_best_before():
    assert str(best_before("Frubon Dahi Double Toned(BBD:08-12-2026)")) == "2026-12-08"
    assert best_before("Amul Taaza") is None


def test_product_key_consistent_across_sources():
    # category group: brand + name; product page: h1 already contains brand; deals card: no brand
    k1 = product_key("Amul", "Taaza Toned Milk", parse_pack("500 ml"), "500 ml")
    k2 = product_key("Amul", "Amul Taaza Toned Milk", parse_pack("1 pack (500 ml)"), "1 pack (500 ml)")
    k3 = product_key(None, "Amul Taaza Toned Milk", parse_pack("500 ML"), "500 ML")
    assert k1 == k2 == k3
    assert k1 != product_key("Amul", "Taaza Toned Milk", parse_pack("1 L"), "1 L")


def test_match_same_product():
    m = match("Amul", "Taaza Toned Milk", "500 ml", "Amul", "Amul Taaza Toned Milk Pouch", "1 pack (500 ml)")
    assert m.same, m.reasons


def test_match_rejects_pack_mismatch():
    m = match("Amul", "Taaza Toned Milk", "500 ml", "Amul", "Taaza Toned Milk", "1 L")
    assert not m.same and any("pack" in r for r in m.reasons)


def test_match_rejects_variant_and_brand():
    assert not match("Amul", "Gold Full Cream Milk", "1 L", "Amul", "Taaza Toned Milk", "1 L").same
    assert not match("Amul", "Taaza Toned Milk", "1 L", "Nandini", "Toned Milk", "1 L").same
    assert not match("Lays", "Classic Salted Chips", "50 g", "Lays", "Magic Masala Chips", "50 g").same


def test_name_similarity_bounds():
    assert name_similarity("Amul Taaza Milk", "Amul Taaza Milk") == 1.0
    assert name_similarity("", "x") == 0.0


# ---------------------------------------------------------------- single-item descriptors (V3)
@pytest.mark.parametrize("raw,key", [
    ("65 W", "65W"), ("1 m", "100cm"), ("1.2 m", "120cm"), ("15.5 cm", "15.5cm"), ('55"', "139.7cm"),
    ("32 inch", "81.28cm"), ("90 x 40 cm", "40x90cm"), ("40 x 90 cm", "40x90cm"),
])
def test_descriptor_packs_are_exact_identity(raw, key):
    p = parse_pack(raw)
    assert p is not None and p.descriptor and p.key == key
    assert unit_price(500, p) is None           # a length or wattage is not a quantity to price per unit


def test_descriptor_pack_equality():
    assert packs_equal(parse_pack("1 m"), parse_pack("100 cm"))
    assert not packs_equal(parse_pack("1 m"), parse_pack("1.5 m"))
    assert not packs_equal(parse_pack("65 W"), parse_pack("30 W"))
    assert not packs_equal(parse_pack("90 x 40 cm"), parse_pack("60 x 60 cm"))
    assert not packs_equal(parse_pack("1 m"), parse_pack("1 pc"))


@pytest.mark.parametrize("raw,qty", [("1 set", 1), ("2 Bunch", 2), ("1 Combo", 1), ("Pack of 3", 3),
                                     ("2 Batteries", 2)])
def test_counted_items(raw, qty):
    p = parse_pack(raw)
    assert p is not None and p.unit == "pc" and p.qty == qty


@pytest.mark.parametrize("raw", ["1 m (Type C) 65 W", "2"])
def test_conflicting_or_bare_descriptors_are_refused(raw):
    assert parse_pack(raw) is None
