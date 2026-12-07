"""Alert de-duplication. Pure decision logic; persistence lives in the DB.

Fingerprint = product key + platform + location + price + pack size. We alert on:
first qualification, a further price drop, return to stock, or a deal that
comes back after it had ended - each subject to configurable cooldowns."""
from __future__ import annotations

from datetime import datetime, timedelta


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
        if now - last_at >= timedelta(minutes=a["cooldown_back_minutes"]) or (last_price and price < last_price):
            return True, "deal is back"
        return False, "deal back but within cooldown"
    # active
    if last_price and price <= last_price * (1 - a["further_drop_min_percent"] / 100):
        if now - last_at >= timedelta(minutes=a["cooldown_further_drop_minutes"]):
            return True, "further price drop"
        return False, "further drop within cooldown"
    return False, "already alerted"
