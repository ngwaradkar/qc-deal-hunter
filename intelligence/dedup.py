"""Alert de-duplication. Pure decision logic; persistence lives in the DB.

Fingerprint = product key + platform + location + price + pack size. We alert on:
first qualification, a further price drop, return to stock, or a deal that
comes back after it had ended cheaper than alerted (or a week later)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from .matching import full_name, name_similarity


def state_key(product_key: str, platform: str, location_id: str) -> str:
    return f"{product_key}|{platform}|{location_id}"


def fingerprint(product_key: str, platform: str, location_id: str, price: float, pack_key: str) -> str:
    return f"{product_key}|{platform}|{location_id}|{price:.2f}|{pack_key}"


def should_alert(state: dict | None, price: float, now: datetime, cfg: dict) -> tuple[bool, str]:
    """Return (send?, reason). `state` is the persisted alert_state row or None."""
    a = cfg["alerts"]
    if state is None or not state.get("last_alert_at"):
        return True, "new deal"
    last_at = datetime.fromisoformat(state["last_alert_at"])
    last_price = state.get("last_alert_price")
    st = state.get("state")
    if st == "out_of_stock":
        if now - last_at >= timedelta(minutes=a["cooldown_back_minutes"]) or (last_price and price < last_price):
            return True, "back in stock"
        return False, "back in stock but within cooldown"
    if st == "ended":
        # Listings often drop out of a scan and reappear; at the same price that is not news.
        cheaper = bool(last_price and price <= last_price * (1 - a["further_drop_min_percent"] / 100))
        if cheaper or now - last_at >= timedelta(days=a.get("realert_same_price_days", 7)):
            return True, "deal is back"
        return False, "deal back at a price already alerted"
    # active
    if last_price and price <= last_price * (1 - a["further_drop_min_percent"] / 100):
        if now - last_at >= timedelta(minutes=a["cooldown_further_drop_minutes"]):
            return True, "further price drop"
        return False, "further drop within cooldown"
    return False, "already alerted"


# Colour words that only tell variants apart ("gold" is left out: Amul Gold is a different milk).
_COLOURS = ("black", "white", "grey", "gray", "pink", "blue", "red", "green", "silver", "beige", "rose", "purple",
            "yellow", "orange", "brown", "maroon", "navy", "teal", "midnight", "space")
_COLOUR_RE = re.compile(r"\b(?:" + "|".join(_COLOURS) + r")\b", re.I)


def family(brand: str | None, name: str | None) -> str:
    """Product name without colour words, for spotting variants of one product
    (colours, pack sizes) so only one of them is alerted."""
    text = full_name(brand, name).lower().replace("smart watch", "smartwatch")
    return re.sub(r"\s+", " ", _COLOUR_RE.sub(" ", text)).strip()


def same_family(a: str, b: str) -> bool:
    return name_similarity(a, b) >= 0.9
