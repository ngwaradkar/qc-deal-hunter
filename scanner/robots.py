"""robots.txt enforcement (supports '*' and '$' as used by quickcompare.in).
If robots.txt cannot be fetched, scanning is refused (fail closed)."""
from __future__ import annotations

import re
import time

import httpx

from config import SITE

_cache: dict = {"rules": None, "at": 0.0}


def parse(text: str, agent: str = "*") -> list[tuple[bool, str]]:
    rules: list[tuple[bool, str]] = []
    active = False
    seen_rule = False
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        k, v = (x.strip() for x in line.split(":", 1))
        k = k.lower()
        if k == "user-agent":
            if seen_rule:
                active = False
                seen_rule = False
            if v == "*" or v.lower() == agent.lower():
                active = True
        elif k in ("allow", "disallow") and active:
            seen_rule = True
            if v:
                rules.append((k == "allow", v))
    return rules


def _to_regex(pattern: str) -> re.Pattern:
    anchored = pattern.endswith("$")
    p = re.escape(pattern.rstrip("$")).replace(r"\*", ".*")
    return re.compile("^" + p + ("$" if anchored else ""))


def allowed(path_and_query: str, rules: list[tuple[bool, str]]) -> bool:
    """Longest matching rule wins; Allow wins ties (RFC 9309)."""
    best_len, verdict = -1, True
    for allow, pat in rules:
        if _to_regex(pat).match(path_and_query):
            ln = len(pat.rstrip("$"))
            if ln > best_len or (ln == best_len and allow):
                best_len, verdict = ln, allow
    return verdict


def rules(max_age_s: int = 6 * 3600) -> list[tuple[bool, str]]:
    if _cache["rules"] is not None and time.time() - _cache["at"] < max_age_s:
        return _cache["rules"]
    r = httpx.get(f"{SITE}/robots.txt", timeout=20, follow_redirects=True)
    r.raise_for_status()
    _cache["rules"] = parse(r.text)
    _cache["at"] = time.time()
    return _cache["rules"]


def check(path_and_query: str) -> bool:
    return allowed(path_and_query, rules())
