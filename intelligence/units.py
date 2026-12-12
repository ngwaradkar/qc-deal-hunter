"""Price and pack-size parsing. Pure functions, no I/O.

Pack sizes are normalised to a base unit (g, ml or pc) and a total quantity.
Variable-weight ranges ("190-210g") are kept as an *approximate* pack (exact
bounds, midpoint for unit price, never equal to an exact pack). Unknown or
conflicting formats return None rather than a guess."""
from __future__ import annotations

import re
from dataclasses import dataclass
from statistics import median

_RUPEE = re.compile(r"₹\s*([0-9][0-9,]*(?:\.[0-9]+)?)")
_UNIT_FACTORS = {
    "g": ("g", 1), "gm": ("g", 1), "gms": ("g", 1), "gram": ("g", 1), "grams": ("g", 1), "gr": ("g", 1),
    "kg": ("g", 1000), "kgs": ("g", 1000), "kilo": ("g", 1000),
    "mg": ("g", 0.001),
    "ml": ("ml", 1), "mls": ("ml", 1),
    "l": ("ml", 1000), "ltr": ("ml", 1000), "ltrs": ("ml", 1000), "litre": ("ml", 1000), "liter": ("ml", 1000),
    "litres": ("ml", 1000), "lt": ("ml", 1000),
    "pc": ("pc", 1), "pcs": ("pc", 1), "piece": ("pc", 1), "pieces": ("pc", 1), "u": ("pc", 1), "unit": ("pc", 1),
    "units": ("pc", 1), "n": ("pc", 1), "nos": ("pc", 1), "no": ("pc", 1), "tablets": ("pc", 1), "sheets": ("pc", 1),
    "bags": ("pc", 1), "pods": ("pc", 1), "sachets": ("pc", 1), "rolls": ("pc", 1), "pack": ("pc", 1),
    "packs": ("pc", 1), "dozen": ("pc", 12), "pair": ("pc", 2),
    "set": ("pc", 1), "sets": ("pc", 1), "bunch": ("pc", 1), "bunches": ("pc", 1), "combo": ("pc", 1),
    "batteries": ("pc", 1),
}
# Single-item descriptors (non-food): an exact identity attribute, never a quantity to price per unit.
_LEN_CM = {"mm": 0.1, "cm": 1.0, "m": 100.0, "mtr": 100.0, "metre": 100.0, "meter": 100.0, "inch": 2.54,
           "inches": 2.54, '"': 2.54}
_LEN_RE = "|".join(sorted((re.escape(u) for u in _LEN_CM), key=len, reverse=True))
_LEN = re.compile(rf"(\d+(?:\.\d+)?)\s*({_LEN_RE})(?![a-z])", re.I)
_DIMS = re.compile(rf"(\d+(?:\.\d+)?)\s*[x×*]\s*(\d+(?:\.\d+)?)(?:\s*[x×*]\s*(\d+(?:\.\d+)?))?\s*({_LEN_RE})(?![a-z])",
                   re.I)
_WATT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:w|watt|watts)\b", re.I)
_PACK_OF = re.compile(r"\bpack\s+of\s+(\d+)\b", re.I)
_UNIT_RE = "|".join(sorted((re.escape(u) for u in _UNIT_FACTORS), key=len, reverse=True))
_QTY = re.compile(rf"(\d+(?:\.\d+)?)\s*({_UNIT_RE})\b", re.I)
_MULT_PRE = re.compile(rf"(\d+)\s*[x×*]\s*(\d+(?:\.\d+)?)\s*({_UNIT_RE})\b", re.I)
_MULT_POST = re.compile(rf"(\d+(?:\.\d+)?)\s*({_UNIT_RE})\s*[x×*]\s*(\d+)\b", re.I)
_RANGE = re.compile(rf"(\d+(?:\.\d+)?)\s*({_UNIT_RE})?\s*[-–]\s*(\d+(?:\.\d+)?)\s*({_UNIT_RE})\b", re.I)
_INNER = re.compile(r"\(([^)]*)\)")


def parse_rupees(text: str | None) -> float | None:
    if not text:
        return None
    m = _RUPEE.search(text)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def all_rupees(text: str) -> list[float]:
    return [float(x.replace(",", "")) for x in _RUPEE.findall(text or "")]


def mrp_discount(mrp: float | None, price: float | None) -> float | None:
    """(MRP - price) / MRP * 100, computed locally. None when inputs are invalid."""
    if mrp is None or price is None or mrp <= 0 or price <= 0 or price > mrp:
        return None
    return round((mrp - price) / mrp * 100.0, 2)


@dataclass(frozen=True)
class Pack:
    qty: float          # total quantity in base unit
    unit: str           # g | ml | pc
    count: int          # number of inner packs
    raw: str
    approx: bool = False          # variable weight: qty is the midpoint of [lo, hi]
    lo: float | None = None
    hi: float | None = None
    dims: tuple[float, ...] | None = None   # sorted sizes in cm for "90 x 40 cm"

    @property
    def descriptor(self) -> bool:
        """A length, wattage or size that identifies one item (cable, charger, mat)."""
        return self.unit in ("cm", "W", "dim")

    @property
    def key(self) -> str:
        if self.dims:
            return "x".join(str(_num(v)) for v in self.dims) + "cm"
        if self.approx:
            return f"{_num(self.lo)}-{_num(self.hi)}{self.unit}"
        return f"{_num(self.qty)}{self.unit}"


def reference_mrp(listed: float | None, others: list[float], max_ratio: float,
                  agree: float = 1.1) -> tuple[float | None, str | None]:
    """The MRP to judge a listing by. When at least two other apps agree on the same
    product's MRP (within `agree`) and this app's MRP is missing or differs by more
    than `max_ratio`, the agreed (median) MRP is used. Returns (mrp, note) with note
    "low" | "high" | "missing" when replaced, else None. With fewer agreeing apps
    nobody can tell which MRP is wrong, so the listed one stands."""
    others = [o for o in others if o and o > 0]
    if len(others) < 2 or max(others) > min(others) * agree:
        return listed, None
    ref = median(others)
    if not listed or listed <= 0:
        return ref, "missing"
    if listed * max_ratio < ref:
        return ref, "low"
    if listed > ref * max_ratio:
        return ref, "high"
    return listed, None


def _num(v: float) -> int | float:
    q = round(v, 3)
    return int(q) if q == int(q) else q


def parse_pack(raw: str | None) -> Pack | None:
    if not raw:
        return None
    text = raw.strip()
    # "1 pack (500 ml)" -> inner quantity is authoritative
    inner = _INNER.search(text)
    if inner and _QTY.search(inner.group(1)):
        outer = text[: inner.start()].strip()
        p = parse_pack(inner.group(1))
        if p is None:
            return None
        if p.approx:
            # "500 g (4 pcs - 5 pcs)": an exact outer weight beats an approximate inner count.
            o = parse_pack(outer) if outer else None
            if o is not None and not o.approx and o.unit in ("g", "ml"):
                return Pack(o.qty, o.unit, o.count, raw)
        n = re.match(r"(\d+)\s*(?:pack|packs|pc|pcs|u|unit)s?\b", outer, re.I)
        mult = int(n.group(1)) if n else 1
        return Pack(p.qty * mult, p.unit, p.count * mult, raw, p.approx,
                    p.lo * mult if p.approx else None, p.hi * mult if p.approx else None)
    t = text.lower().replace("|", " ")
    ranges = _RANGE.findall(t)
    if ranges:
        if len(ranges) > 1:
            return None
        lo, lo_u, hi, hi_u = ranges[0]
        (b1, f1), (b2, f2) = _UNIT_FACTORS[(lo_u or hi_u).lower()], _UNIT_FACTORS[hi_u.lower()]
        lo, hi = float(lo) * f1, float(hi) * f2
        if b1 != b2 or lo <= 0 or hi < lo:
            return None
        return Pack((lo + hi) / 2, b1, 1, raw, True, lo, hi)
    m = _MULT_PRE.search(t)
    if m:
        n, q, u = int(m.group(1)), float(m.group(2)), m.group(3).lower()
        base, f = _UNIT_FACTORS[u]
        return Pack(n * q * f, base, n, raw)
    m = _MULT_POST.search(t)
    if m:
        q, u, n = float(m.group(1)), m.group(2).lower(), int(m.group(3))
        base, f = _UNIT_FACTORS[u]
        return Pack(n * q * f, base, n, raw)
    m = _PACK_OF.search(t)
    if m and not _QTY.search(t):
        n = int(m.group(1))
        return Pack(float(n), "pc", n, raw)
    found = _QTY.findall(t)
    if not found:
        return _descriptor(t, raw)
    # Prefer a weight/volume over a count when both appear ("Pack of 2, 500 g").
    measures = [(float(q), u.lower()) for q, u in found if _UNIT_FACTORS[u.lower()][0] in ("g", "ml")]
    counts = [(float(q), u.lower()) for q, u in found if _UNIT_FACTORS[u.lower()][0] == "pc"]
    if measures:
        if len({(_UNIT_FACTORS[u][0], q * _UNIT_FACTORS[u][1]) for q, u in measures}) > 1:
            return None  # conflicting measures - do not guess
        q, u = measures[0]
        base, f = _UNIT_FACTORS[u]
        return Pack(q * f, base, 1, raw)
    q, u = counts[0]
    base, f = _UNIT_FACTORS[u]
    return Pack(q * f, base, int(q * f) if q * f == int(q * f) else 1, raw)


def _descriptor(t: str, raw: str) -> Pack | None:
    """One size, length or wattage ("65 W", "1.2 m", "90 x 40 cm"). Two different
    kinds in one string ("1 m ... 65 W") or a bare number are refused."""
    dims = _DIMS.search(t)
    rest = _DIMS.sub(" ", t) if dims else t
    lens, watts = _LEN.findall(rest), _WATT.findall(rest)
    if sum(bool(x) for x in (dims, lens, watts)) != 1 or len(lens) > 1 or len(watts) > 1:
        return None
    if dims:
        f = _LEN_CM[dims.group(4).lower()]
        vals = tuple(sorted(round(float(v) * f, 3) for v in dims.groups()[:3] if v))
        return Pack(1.0, "dim", 1, raw, dims=vals)
    if lens:
        q, u = lens[0]
        return Pack(round(float(q) * _LEN_CM[u.lower()], 3), "cm", 1, raw)
    return Pack(float(watts[0]), "W", 1, raw)


def unit_price(price: float | None, pack: Pack | None) -> tuple[float, str] | None:
    """Price per 100 g / 100 ml / 1 pc (none for a single-item descriptor)."""
    if price is None or pack is None or pack.qty <= 0 or pack.descriptor:
        return None
    if pack.unit in ("g", "ml"):
        return round(price / pack.qty * 100, 2), f"100{pack.unit}"
    return round(price / pack.qty, 2), "pc"


def packs_equal(a: Pack | None, b: Pack | None, tol: float = 0.01) -> bool:
    if a is None or b is None or a.unit != b.unit or a.approx != b.approx:
        return False
    if a.dims or b.dims:
        return bool(a.dims and b.dims and len(a.dims) == len(b.dims)
                    and all(abs(x - y) <= tol * max(x, y) for x, y in zip(a.dims, b.dims)))
    if a.approx:
        return abs(a.lo - b.lo) <= tol * max(a.lo, b.lo) and abs(a.hi - b.hi) <= tol * max(a.hi, b.hi)
    return abs(a.qty - b.qty) <= tol * max(a.qty, b.qty)


_BBD = re.compile(r"\b(?:bbd|best before|exp(?:iry)?)\s*[:\-]?\s*(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", re.I)


def best_before(text: str | None):
    """Return a date if the listing name embeds a best-before/expiry date."""
    from datetime import date
    if not text:
        return None
    m = _BBD.search(text)
    if not m:
        return None
    d, mth, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 100:
        y += 2000
    try:
        return date(y, mth, d)
    except ValueError:
        return None
