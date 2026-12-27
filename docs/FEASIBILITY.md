# Feasibility study — quickcompare.in (2026-12-06)

All findings below were observed on the live site; nothing is assumed.

## Permission

| Check | Result |
|---|---|
| `robots.txt` | `User-agent: * / Allow: /`; disallows `/login`, `/profile`, `/alerts`, `/favourites`, `/cart-comparison`, `/geolocation`, `/search$`, `/action-ios`, `/action-android`. Pages we use — `/`, `/deals`, `/c/<slug>`, `/search-results?q=…`, `/p/<slug>` — are allowed. The scanner re-checks robots.txt (fail-closed) before every navigation. |
| Terms (`/terms`, effective 2025-01-01) | No ban on personal use. Forbids "unauthorized commercial extraction" and circumventing/abusing rate limits. This tool is personal, non-commercial, makes ~1 page view every 3–4 s during an hourly scan, and does not touch rate-limit mechanisms. |
| Login / CAPTCHA | None needed for any page we read. |

## Data interfaces

* The site's SPA calls `https://api.quickcompare.in/qc?type=…` (`home`, `bestdeals`, `groupsearch`, `item`, `mapsuggest`, `placedetails`, `pricehistory`).
* A direct request returns **401 "Missing encrypted request ID"**; responses are **encrypted** (`{"qce":1,"iv":…,"ct":…}`).
* Forging the request ID or decrypting responses would circumvent a protection → **not done**. We read only the **rendered page** a person would see.

## Browser mode

* Headless Chromium: the site's own API calls fail (CORS preflight rejected) → pages render without data.
* A normal (headed) Microsoft Edge started by Playwright works, with its real user agent and `navigator.webdriver = true` left visible (no stealth, no UA spoofing). The window starts minimised.
* Consequence: scans need a logged-in Windows session (Task Scheduler "run only when user is logged on").

## Location

* Location is chosen through the site's own dialog (header button → "Search area, street or landmark" → suggestion).
* The site stores it in `localStorage.geolocation` (`formatted_address`, `place_id`, `latitude`, `longitude`, `pincode`) and shows it in the header button `title`.
* **Location 1**: a unique suggestion → one `place_id`, coordinates, pincode and formatted address (stored privately in `locations.json`).
* **Location 2**: the search returned 5 similarly named suggestions (one per building) → ambiguous; the user picked one, and its `place_id` is what verification checks.
* A fresh browser profile defaulted to another place (Shaniwar Wada / Bengaluru); verification caught it and the scanner re-selected the configured place before collecting anything.

## Page structures used

| Page | What we read |
|---|---|
| `/deals` ("Price drops near you", ~41 items, not paginated) | card `button` containing `<s>` (MRP), price span, "NN% OFF", `[role=link][aria-label="Open on <Platform>"]`, "Lowest ever · <pack>" |
| `/c/<slug>?sort=discount_high_low` and `/search-results?q=<term>&sort=discount_high_low` | one `div[role=button]` per platform listing, `aria-label="Zepto, ₹28, 8 min, 1 pack (500 ml)"` or `"…, out of stock, …"`; group header = brand + name; struck-through MRP; "APPS · 9/9" sidebar with per-app delivery status and result counts; "Checked 9 apps · 229 products". The list is virtualised, so rows are collected while scrolling. |
| `/p/<slug>-<id>` | one card per platform: brand, listing name, `button[aria-label="Open in <Platform>"]`, delivery time or "Out of stock", MRP (only if shown), price, pack, unit price, "Cheapest", "7-day low ₹X on <date>" |
| Outbound links | Clicking "Open in …" opens the shopping app via script. We record that URL and **abort** the navigation, so no platform site is loaded. |

Platforms seen at Location 1: Amazon Now, Zepto, BigBasket, Blinkit, Instamart, Flipkart Minutes, DMart, JioMart (often "Closed"), Milkbasket.

Notable: some listings embed a best-before date ("Frubon Dahi … (BBD:08-12-2026)"); these are flagged as near-expiry clearance.

## Catch-A-Price (2026-12-27)

robots.txt allows all paths; the terms do not mention automated use. No login. Page structures and limits: `docs/superpowers/specs/2026-12-27-catchaprice-source-design.md`; selectors: `scanner/catchaprice.py`. An app advert ("Not now") appears a few seconds after the first page and covers it.
