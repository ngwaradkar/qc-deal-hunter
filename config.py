"""Configuration: static defaults in config.json, secrets in .env, and runtime
overrides (set via Telegram commands) persisted in the SQLite settings table."""
from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LOG_DIR = BASE_DIR / "logs"
PROFILE_DIR = DATA_DIR / "profiles"
EVIDENCE_DIR = DATA_DIR / "evidence"
# QCDH_DB_PATH points a run at another database (a copy for dry runs and tests).
DB_PATH = Path(os.getenv("QCDH_DB_PATH") or DATA_DIR / "deal_hunter.sqlite3")
CONFIG_PATH = BASE_DIR / "config.json"
# Real delivery locations are personal data: kept out of git in locations.json
# (or, on GitHub Actions, in the QCDH_LOCATIONS secret). config.json only has an example.
LOCATIONS_PATH = BASE_DIR / "locations.json"
IST = ZoneInfo("Asia/Kolkata")
SITE = "https://quickcompare.in"

# Canonical platform ids and every display form QuickCompare uses for them
# (aria-labels, logo alt text, "Open in X" buttons).
PLATFORM_ALIASES = {
    "blinkit": ["blinkit"],
    "zepto": ["zepto"],
    "instamart": ["instamart", "swiggy instamart", "swiggy"],
    "bigbasket": ["bigbasket", "bb now", "bbnow"],
    "flipkart_minutes": ["flipkart minutes", "minutes", "flipkart"],
    "amazon_now": ["amazon now", "amazon", "now"],   # "Now": its logo's alt text in Price History
    "jiomart": ["jiomart"],
    "milkbasket": ["milkbasket"],
    "dmart": ["dmart"],
}
PLATFORM_DISPLAY = {
    "blinkit": "Blinkit",
    "zepto": "Zepto",
    "instamart": "Swiggy Instamart",
    "bigbasket": "BigBasket",
    "flipkart_minutes": "Flipkart Minutes",
    "amazon_now": "Amazon Now",
    "jiomart": "JioMart",
    "milkbasket": "Milkbasket",
    "dmart": "DMart",
}


def canonical_platform(text: str | None) -> str | None:
    if not text:
        return None
    t = " ".join(text.lower().replace("open in", "").replace("open on", "").split())
    for pid, names in PLATFORM_ALIASES.items():
        if t in names:
            return pid
    return None


@dataclass(frozen=True)
class Secrets:
    bot_token: str | None
    chat_id: str | None
    allowed_user_ids: frozenset[str]

    @property
    def telegram_ready(self) -> bool:
        return bool(self.bot_token and self.chat_id)


def load_secrets() -> Secrets:
    load_dotenv(BASE_DIR / ".env", override=False)
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip() or None
    chat = (os.getenv("TELEGRAM_CHAT_ID") or "").strip() or None
    users = {u.strip() for u in (os.getenv("TELEGRAM_ALLOWED_USER_IDS") or "").split(",") if u.strip()}
    if chat and not users and not chat.startswith("-"):
        users = {chat}  # private chat: chat id == user id
    return Secrets(token, chat, frozenset(users))


def load_static_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        cfg = json.load(fh)
    raw = (os.getenv("QCDH_LOCATIONS") or "").strip()
    if raw:
        cfg["locations"] = json.loads(raw)
    elif LOCATIONS_PATH.exists():
        cfg["locations"] = json.loads(LOCATIONS_PATH.read_text(encoding="utf-8"))
    # Environment overrides for non-Windows runners (e.g. GitHub Actions).
    channel = os.getenv("QCDH_BROWSER_CHANNEL")
    if channel is not None:
        cfg["scanner"]["browser_channel"] = channel.strip() or None
    parallel = os.getenv("QCDH_PARALLEL_LOCATIONS")
    if parallel:
        cfg["scanner"]["parallel_locations"] = parallel.strip().lower() not in ("0", "false", "no")
    days = os.getenv("QCDH_CATEGORY_OBS_DAYS")
    if days:
        cfg.setdefault("storage", {})["category_observation_days"] = int(days)
    return cfg


def running_in_ci() -> bool:
    """GitHub Actions (or QCDH_CI=1): public logs, so keep personal details out of them."""
    return os.getenv("QCDH_CI") == "1" or os.getenv("GITHUB_ACTIONS") == "true"


def merged_config(overrides: dict | None) -> dict:
    """Static config with runtime overrides applied. Overrides only touch the
    keys that commands are allowed to change."""
    cfg = copy.deepcopy(load_static_config())
    o = overrides or {}
    if "threshold_percent" in o:
        cfg["threshold_percent"] = float(o["threshold_percent"])
    if "scan_interval_minutes" in o:
        cfg["scan_interval_minutes"] = int(o["scan_interval_minutes"])
    for pid, on in (o.get("platforms") or {}).items():
        if pid in cfg["platforms"]:
            cfg["platforms"][pid] = bool(on)
    for loc in cfg["locations"]:
        if loc["id"] in (o.get("location_enabled") or {}):
            loc["enabled"] = bool(o["location_enabled"][loc["id"]])
    for pid in cfg.get("hard_excluded_platforms", []):
        cfg["platforms"][pid] = False
    cfg["paused"] = bool(o.get("paused", False))
    return cfg


def enabled_platforms(cfg: dict) -> set[str]:
    return {p for p, on in cfg["platforms"].items() if on and p not in cfg.get("hard_excluded_platforms", [])}


def ensure_dirs() -> None:
    for d in (DATA_DIR, LOG_DIR, PROFILE_DIR, EVIDENCE_DIR):
        d.mkdir(parents=True, exist_ok=True)
