"""Automatic category discovery from QuickCompare's public sitemap (category
pages) and the home page's 'Trending Items' (which link to search results)."""
from __future__ import annotations

import logging
import re
import time
from urllib.parse import quote_plus

import httpx

from config import SITE

log = logging.getLogger("scanner.discovery")
SORT = "sort=discount_high_low"

TRENDING_JS = r"""
() => {
  const h = [...document.querySelectorAll('h1,h2,h3')].find(x => x.textContent.trim() === 'Trending Items');
  if (!h) return [];
  let box = h;
  for (let i = 0; i < 3 && box && box.querySelectorAll('button').length === 0; i++) box = box.parentElement;
  if (!box || box.querySelectorAll('button').length > 40) return [];
  return [...box.querySelectorAll('button')].map(b => b.innerText.trim()).filter(Boolean);
}
"""


def sitemap_categories(db) -> list[str]:
    cached = db.get_setting("sitemap_categories")
    if cached and time.time() - cached["at"] < 24 * 3600:
        return cached["slugs"]
    r = httpx.get(f"{SITE}/sitemap.xml", timeout=30, follow_redirects=True)
    r.raise_for_status()
    slugs = sorted(set(re.findall(r"<loc>https://quickcompare\.in/c/([a-z0-9-]+)</loc>", r.text)))
    db.set_setting("sitemap_categories", {"at": time.time(), "slugs": slugs})
    return slugs


def trending_terms(page) -> list[str]:
    try:
        return page.evaluate(TRENDING_JS)
    except Exception as e:  # noqa: BLE001
        log.warning("trending discovery failed: %s", e)
        return []


def build(db, home_page, extra: list[str], limit: int) -> list[dict]:
    cats: list[dict] = []
    seen: set[str] = set()
    try:
        slugs = sitemap_categories(db)
    except Exception as e:  # noqa: BLE001
        log.warning("sitemap discovery failed: %s", e)
        slugs = []
    for slug in slugs:
        seen.add(slug.replace("-", " "))
        cats.append({"name": slug.replace("-", " ").title(), "source": "sitemap", "path": f"/c/{slug}?{SORT}"})
    for term in list(trending_terms(home_page)) + list(extra or []):
        k = term.strip().lower()
        if not k or k in seen:
            continue
        seen.add(k)
        cats.append({"name": term.strip(), "source": "trending" if term not in (extra or []) else "config",
                     "path": f"/search-results?q={quote_plus(term.strip())}&{SORT}"})
    return cats[:limit]
