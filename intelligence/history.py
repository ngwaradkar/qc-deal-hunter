"""Price-history statistics derived only from our own stored observations."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from statistics import median


@dataclass
class HistoryStats:
    count: int = 0
    previous: float | None = None
    lowest: float | None = None
    highest: float | None = None
    median_7d: float | None = None
    median_30d: float | None = None
    first_seen: str | None = None
    span_hours: float = 0.0
    change_since_last: float | None = None
    change_since_last_pct: float | None = None
    usual: float | None = None
    change_vs_usual: float | None = None
    change_vs_usual_pct: float | None = None
    sufficient: bool = False
    note: str = "insufficient history"
    prior_prices: list[float] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = asdict(self)
        d.pop("prior_prices", None)
        return d


def same_mrp(prior: list[dict], mrp: float | None) -> list[dict]:
    """Earlier observations whose MRP is within 10% of today's. A shop can put another pack, or a
    corrected MRP, on the same product number: its old prices are then not this offer's usual price."""
    if not mrp:
        return prior
    return [p for p in prior if not p.get("mrp") or max(p["mrp"], mrp) <= 1.1 * min(p["mrp"], mrp)]


def compute(prior: list[dict], current_price: float | None, now: datetime, min_obs: int,
            min_span_hours: float) -> HistoryStats:
    """`prior` = earlier observations (dicts with price, observed_at ISO), oldest
    first, excluding the current scan. Nothing is extrapolated."""
    pts = [(datetime.fromisoformat(p["observed_at"]), float(p["price"])) for p in prior if p.get("price")]
    st = HistoryStats(count=len(pts))
    if not pts:
        return st
    prices = [p for _, p in pts]
    st.prior_prices = prices
    st.previous = prices[-1]
    st.lowest, st.highest = min(prices), max(prices)
    st.first_seen = pts[0][0].isoformat(timespec="seconds")
    st.span_hours = round((now - pts[0][0]).total_seconds() / 3600, 2)
    w7 = [p for t, p in pts if t >= now - timedelta(days=7)]
    w30 = [p for t, p in pts if t >= now - timedelta(days=30)]
    st.median_7d = round(median(w7), 2) if w7 else None
    st.median_30d = round(median(w30), 2) if w30 else None
    st.usual = st.median_30d
    if current_price is not None:
        st.change_since_last = round(current_price - st.previous, 2)
        st.change_since_last_pct = round((current_price - st.previous) / st.previous * 100, 2) if st.previous else None
        if st.usual:
            st.change_vs_usual = round(current_price - st.usual, 2)
            st.change_vs_usual_pct = round((current_price - st.usual) / st.usual * 100, 2)
    st.sufficient = st.count >= min_obs and st.span_hours >= min_span_hours
    st.note = "ok" if st.sufficient else (
        f"insufficient history ({st.count}/{min_obs} observations over {st.span_hours:.1f}h/{min_span_hours:g}h)")
    return st
