# Test report — 2026-12-06/07 (IST)

Everything below was actually run. "Not tested" means exactly that.

## Unit tests (mock data, no network) — ✅ 121 passed
`.venv\Scripts\python.exe -m pytest -q` covers price/discount math, pack-size parsing (variable-weight ranges kept as approximate; unknown formats refused), product keys, cross-platform matching (pack/brand/variant mismatches), history stats, every detector rejection rule, immediate alerts with history labels (and history-required mode), inflated-MRP check, dedup cooldowns, DB history precedence, location isolation, crashed scan → failed, location validation (place id, pincode, coordinates, address, header), robots.txt rules incl. `/search$`, DOM-parser helpers, Telegram formatting/HTML escaping, chat/user authorisation, and duplicate-safe retries (connect error retried; read timeout and 5xx not resent; 429 honours `retry_after`; token redaction).

## Live integration tests — ✅ 3 passed
`pytest tests/live -m live`: Location 1 location verified; `/deals` cards parsed with valid prices/platforms; `/c/milk` rows, apps sidebar and coverage line parsed.

## Real scans of Location 1 (`scan-once --no-alerts`)

| Scan | Status | Location verified (start+end) | Categories | Observations | Distinct products | Product pages | Confirmed | Promising | Duration |
|---|---|---|---|---|---|---|---|---|---|
| #1 | ok | ✅ | 8/8 (+ deals) | 339 | 334 | 40 | 0 | 1 | 5.4 min |
| #2 | ok | ✅ | 21/21 (+ deals) | 1,038 | 969 | 42 | 0 | 2 | 9.6 min |

Scan #1 had 8 categories because "Trending Items" discovery was broken; fixed before #2. Per-app availability in scan #2: Amazon Now, Blinkit, BigBasket, Zepto, Instamart, Flipkart Minutes, DMart (excluded), Milkbasket open; JioMart **Closed**.

Promising (MRP discount ≥ 75%, awaiting history, **not** alerted): bb Royal Singara Flour 500 g on BigBasket (₹40, MRP ₹180, 77.8%) and Baby Banana 500 g on Flipkart Minutes (₹23, MRP ₹133, 82.7%; the produce MRP looks doubtful and history will decide). Correctly rejected: variable-weight produce ("190-210g", "280-320g" …), an out-of-stock listing.

Zero confirmed deals is expected: confirmation needs ≥ 3 own observations over ≥ 12 h.

## Scan #5 with immediate alerts and wider coverage (2026-12-07 00:02–00:22 IST) — ✅
Changes since #4: alerts no longer wait for 12 h of history (history is a label), variable-weight produce accepted, ~40 extra search terms with early stop on discount-sorted lists, Telegram configured.

| Status | Location verified | Categories | Observations | Products | Product pages | Confirmed | Alerts sent | Held | Duration |
|---|---|---|---|---|---|---|---|---|---|
| ok | ✅ start+end | 50/50 (+ deals, 41 cards) | 1,570 | 1,444 | 46 | 9 | 8 (all `sent` by Telegram) | 1 | 19.6 min |

Alerts sent: Society Masala Flavour Tea 500 g BigBasket ₹30/₹370; bb Royal Till White 500 g ₹197/₹1,200; Society Tea 100 g ₹1/₹62; Prestlee Stainless Steel Sauce Pan Instamart ₹173/₹999; bb Royal Til White 200 g ₹79/₹480; Society Elaichi Adrak Tea 250 g ₹30/₹250; bb Royal Till White 100 g ₹56.50/₹240; Organic Picks Sweet Potato 500 g Zepto ₹26/₹109. Each passed the product-page re-check right before sending. Held: Coriander Leaves (Flipkart Minutes): the re-check could not find its "Open in" button, so no alert was sent (it is retried next scan).

Telegram: `test-telegram` → sent. Commands were not exercised from this side (they need messages from the user's account).

## Manual comparison with the live site (independent in-app browser, Location 1 verified)

| Product | Platform | Scanner | Site (manual) | Result |
|---|---|---|---|---|
| Vrat Natural Cashew Nuts 200 g | Blinkit | MRP ₹389 / ₹219 | MRP ₹389 / ₹219 | ✅ |
| Protein Tandoori Tempeh Thins 150 g | Zepto | MRP ₹159 / ₹99 | MRP ₹159 / ₹99 | ✅ |
| bb Royal Singara Flour 500 g | BigBasket | MRP ₹180 / ₹40, in stock | MRP ₹180 / ₹40, in stock | ✅ (also re-checked live by `recheck()`) |
| Modern Kitchens Roasted Chana 405 g | Instamart | MRP ₹99 / ₹49 (product page, 17:54 UTC) | product page ₹59 at ~17:56 UTC, **while the site's own /deals list still showed ₹49** | ❌ mismatch caused by QuickCompare's own inconsistency/price change. Mitigation added: every alert re-opens the product page right before sending and is held if price/MRP/stock/pack changed. |

Category-row values were not independently compared in the pane: its narrow layout virtualises the list differently. Category rows only feed history and candidate selection; alerts always use product-page values.

## Other checks
- `main.py check`: Edge found, robots.txt allows all scanned paths. ✅
- `install_scheduler.ps1 -Yes` (user-approved 2026-12-07): task QuickCompareDealHunter registered; its 00:32 run exited with code 0 because the service was already running, leaving exactly one service. ✅
- Single-instance lock: a second `serve` refuses to start while a scan runs. ✅
- `serve` start → scheduled next scan, stop flag → clean exit in ~40 s. ✅
- `start.bat` → service started (venv launcher + interpreter child) and began a scheduled scan; `stop.bat` mid-scan → force-stopped exactly those two processes after 60 s, no Edge/driver left behind; `start.bat` again → the interrupted scan #3 was recorded as **failed** ("process ended during scan") and scan #4 started. ✅
- Location 2 selected and verified in its own profile; its /deals list (37 cards) differs from Location 1's. ✅ (location still disabled pending user confirmation)
- Evidence: `data/evidence/latest_<location_id>.png`, logs in `logs/deal_hunter.log`, feasibility probe screenshots in `data/probe/`.

## Silent mode (2026-12-07, live) — ✅
`tools/probe_silent.py`: "Open in BigBasket" captured `https://www.bigbasket.com/pd/40053891` with no new tab (pages 1 → 1); window at screen position −10000, −10000; the foreground app stayed the user's app in all 105 samples during the run; `/c/milk` still rendered 246 listings off-screen with images/fonts blocked.

## GitHub Actions feasibility (2026-12-07) — ✅
Run 47750566495 (`ubuntu-latest`, US/Microsoft network, Chromium under Xvfb): Location 1 verified; 46 price-drop cards; 28 milk listings; 1 min 25 s. No VPN/proxy used.

## Not tested yet
- Telegram **commands** and the 21:00 **daily summary** delivery (not yet observed).
- Electronics/appliance search terms (added after scan #5; first used by scan #6).
- Auto-start at an actual Windows sign-in (task registered, logon trigger not yet observed). `setup.bat` was not run end-to-end (its steps were run individually).
- Streamlit dashboard: not built (spec: only after Telegram works).

## Deal tiers and short photo alerts (2026-12-07)

* Unit tests: 201 passed (`.venv\Scripts\python.exe -m pytest -q`), including product-type classification for ~60 realistic names, tier/score values, caption ≤ 1024 characters for a 400-character name, fresh produce held without history, `/threshold` moving only *electronics & other*, and image extraction from saved QuickCompare DOM.
* Live image check (local Edge, verified location): search *milk* 92/92 rows and *atta* 73/73 rows with a product image (before: 0 of 15,050 category rows); two product pages resolved their gallery image.
* GitHub run 47763024903 (Everest location, after the baseline run): **success in 30.6 min** (baseline run with the previous version: 27.1 min). 15 qualifying deals, **10 alerts sent, all 10 with photo**. The first run after deploy alerts staples/packaged deals that newly qualify at their lower levels.
* Not measured: CPU/memory; how often the 60 product-page cap is reached (listings are now verified best-margin-first).
