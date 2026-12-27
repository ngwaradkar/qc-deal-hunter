"""The price-comparison sites the scanner can read. One is active per scan
(`source` in config.json); shop sites are never opened."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Site:
    id: str
    name: str
    base: str
    host: str                          # pages may only be opened on this host (and its subdomains)
    product_prefix: str                # what a product link on this site starts with
    refused: tuple[int, ...] = (403,)  # HTTP statuses that stop a scan at once
    profile_suffix: str = ""           # keeps each site's browser profile apart

    def owns(self, host: str | None) -> bool:
        return bool(host) and (host == self.host or host.endswith("." + self.host))


QUICKCOMPARE = Site("quickcompare", "QuickCompare", "https://quickcompare.in", "quickcompare.in",
                    "https://quickcompare.in/p/")
CATCHAPRICE = Site("catchaprice", "Catch-A-Price", "https://catchaprice.com", "catchaprice.com",
                   "https://catchaprice.com/grocery/product/", refused=(403, 429), profile_suffix="_catchaprice")
SITES = {s.id: s for s in (QUICKCOMPARE, CATCHAPRICE)}


def site_for(cfg: dict) -> Site:
    """The active site; an unknown name is a configuration error, not a silent default."""
    return SITES[cfg.get("source", QUICKCOMPARE.id)]


def site_of(url: str | None) -> Site | None:
    """The site a product link belongs to, or None."""
    return next((s for s in SITES.values() if (url or "").startswith(s.product_prefix)), None)
