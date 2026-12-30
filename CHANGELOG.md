# Changelog

## 2026-12-30

- Groceries, fresh produce and household items from 60% off MRP are alerted without proof of a price drop (`"enough_off": 60` in `deal_types`), unless they cost over 10% more than usual or another shop sells the same item cheaper. The alert says when it is the normal price or when there is no history yet. Below 60%, and for everything else, a real drop is still required. In the stored scans of one day this adds about 50 products per location, most of them in the first scans, then a few a day.
- Idols, umbrellas and baskets found by a food search are no longer judged as food.

## 2026-12-29

- Far more everyday products are followed: 141 lists instead of 60, with the same page budget (96 loads per location). New are searches for common vegetables and fruits, dairy, dals, flours, oils and household goods, and 16 sub-sections (curd, spices, dry fruits, chips…). The 12 main sections are read in every scan (2 screens instead of 4); all other lists take turns (`"turns": true`), longest unread first, each at least every second scan. In a test of 66 of these searches, 93 of the 102 offers at the deal levels had never been seen by the old lists.
- Old prices count as proof only when they were seen with about the same MRP (within 10%; loose produce excepted). A shop had put a ₹249 perfume on the product number of a ₹799 one, which looked like a 70% price drop.
- A deal is no longer counted as ended, and later announced as "back", when its list was simply not read in a scan.
- Towels, buckets, scales and similar found by a vegetable search ("Capsicum" is also a household brand) are no longer judged as vegetables.

## 2026-12-28

- New deal levels (off MRP): groceries, fresh produce, household and personal care 40%, baby wipes 70%, shampoo 80%, electronics including phones and appliances 92%, cables/covers/headphones/power banks 95% (unchanged), home and everything else 90%. Proof of a real drop is still required. Electronics, personal care and baby wipes are now separate product types.
- Telegram deal alerts start with the product name; the deal rating and discount follow on the second line.
- Groceries first: grocery lists are read, checked and alerted before gadgets, and twice as deep (4 screens each instead of 2). Other lists are read 1 screen deep; none is removed. At most 96 list loads per location (was 80); far fewer product pages are opened now that a deal needs proof.
- A price far below every other shop's price for the same product now also proves a deal (`alerts.cheaper_than_other_shops_proves`): 25% below the cheapest other shop, 30% for "other" items. Another shop counts only with the same MRP (within 10%) and the same variant words (Plus, Pro, Max…). Not used for fresh produce or headphones. Discount levels are unchanged. On the stored scans it finds 5 deals.
- Only proven price drops are alerted again (`alerts.alert_without_history` off), as in the genuine-deals rules of 12 December. All 150 alerts sent overnight had no price history, and most of those products never changed price.

## 2026-12-27

- Deals are no longer dropped when the product page shows the shop's price but no MRP: the price must still match, the list's MRP is used, and the alert says "not shown on the product page". A different MRP still stops the alert.
- 14 more search lists (now 60): mouse, USB hubs, selfie sticks, string lights, night lamps, emergency lights, blenders, weighing scales, wallets, sunglasses, yoga mats, soft toys and serum. At most 80 list loads and 25 product checks per location (was 66 and 15).
- String lights, yoga mats, backpacks, soft toys, bedsheets, glass sets and similar are no longer judged by food discount levels because of a word like "rice" or "orange" in the name.
- New price source: Catch-A-Price (`"source": "catchaprice"`), because QuickCompare refuses our networks. Same deal levels, price-drop rule, alerts and commands; QuickCompare stays available by changing `source`. Each site has its own block pause. Alerts start once our own history on the new site proves a price drop.
- Cables, covers, screen guards, headphones, earbuds and power banks are alerted only from 95% off MRP.
- 23 more search lists that showed deals in a test: smartwatches, chargers, smart bulbs, bedsheets, fans, toys and others (at most 66 list loads and 15 product checks per location).
- Mobile phones qualify from 40% off MRP and home appliances from 65% (was 75%).
- New lists: Redmi and Samsung phones, air fryers, irons, mixer grinders, kettles, trimmers, speakers and TV accessories (at most 41 list loads per location, was 30).
- Deals without price history are alerted at once, marked "not confirmed as a real drop" (`alerts.alert_without_history`, on). Discount levels are unchanged, and a product known to be at its usual price is still not alerted. Deals already alerted no longer use up product-page checks.
- Old QuickCompare prices (7–15 December) of 218 listings that clearly match a Catch-A-Price listing are added to the GitHub price history once. They are stored encrypted in `seed/old_prices.enc`.
- Location setup no longer mistakes the site's own first-visit guess for the chosen place, and waits for that guess to finish so it cannot overwrite the choice.
- When QuickCompare refuses only its location lookup (HTTP 403), the scan is reported as blocked and backs off, instead of reporting a wrong address.

## 2026-12-20

- Location setup waits up to 20 s for the site to store the chosen place (was a fixed 4 s) and retries each matching suggestion once. When it still fails, the Telegram notice says whether the click never applied or the site stored a different place, plus how many suggestions matched.

## 2026-12-16

- GitHub scans run 2 hours apart (`QCDH_SCAN_GAP_MINUTES=120`) to go easier on QuickCompare. The 30-minute runs in between still answer Telegram commands and send the daily summary.

## Unreleased (v3 branch)

### Fixed
- Deals lost when a product link went stale: QuickCompare's "couldn't find this product near you" page is recognised at once instead of after a 20 s wait, and the product is then found by a search for its exact name before the long category list is reloaded. In the last full scan 25 product pages timed out and 57 listings were not found again (organic sweet potato at ₹25 vs a usual ₹46 was lost this way).
- Product types: one shared `non_food_words` list keeps gadgets, appliances and kitchen tools out of every food type ("Mint Green" earbuds, "Orange" smartwatches, water geysers, vegetable choppers were judged as food). Snacks, sweets, muesli and personal care no longer use the 50% staple level. More fruit and vegetables are recognised. Hand-labelled set of 120 real listings: 82 → 120 correct.
- Pack sizes: lengths, wattages and dimensions are single-item descriptors; "set", "bunch", "combo", "pack of N" are counted; a non-food item with no pack shown is one item. Electronics with a genuine price drop can now qualify instead of always failing "pack size not verifiable".
- Alert-state and family lookups match the location id exactly (an `_` in an id acted as a wildcard).
- Reopening a category list to click a listing stops once the list ends: QuickCompare lists change between loads, and a listing absent from the reloaded list used to cost about 37 s of scrolling. Category product-page checks: 15.2 to 7.4 min in a live run (`reports/PERFORMANCE_COMPARISON.md`).

### Added
- Phone accessories (screen guards, tempered glass, back covers, phone cases, cables) are their own type: 98% off MRP needed (hot 99%, steal 99.5%), because their MRPs are inflated (₹49 on ₹499 is not a deal).
- Headphones and earbuds (headphones, earphones, earbuds, TWS, neckbands, Airdopes, Bassheads, Rockerz) are judged on our own tracked prices only: 30% below their 30-day usual price. A one-day high in QuickCompare's 7-day table no longer proves a drop, so new listings wait until we have their history.
- 👎 now mutes a product for good, at any price, on every app and location. `/unmute N` (or 👍 on the same alert) undoes it.
- 40 more search categories (now 166 plus the home page's own; limit 150 → 200): pantry staples and dry fruit (poha, jaggery, olive oil, makhana, almonds…), more fruit and vegetables, beauty and oral care, home items (lunch box, water bottle, towel, agarbatti) and winter gadgets (room heater, geyser). A full PC scan takes about 30–40 min, within the 55 min limit.
- 👍/👎 buttons under every alert. 👎 mutes that product until it is cheaper than when you tapped; votes on a brand or search category add or remove up to 10 score points, so similar deals are checked and alerted first or last when a scan has more than it can send. The tapped button shows a ✓ (on GitHub the tap is picked up by the next run). `/feedback` lists your preferences and muted products, `/unmute <n>` alerts one again. Discount levels are never changed by feedback.

### Changed
- Wrong MRPs: when at least two other apps agree on a product's MRP and one app shows a much lower, much higher (more than 1.6x apart) or no MRP, the agreed MRP is used, both when choosing listings to open and when judging the deal. A real discount hidden by a too-low MRP is no longer missed, and an inflated one is judged at its real size. Alerts say so ("MRP ₹110; Zepto lists ₹49"). With only one other app the listed MRP stands (an inflated one is still rejected). Listings far down a list sorted by discount are still not read.
- Genuine deals only (`alerts.require_history` on). Every product type now needs proof that the price is below normal: at least 25% below its 30-day usual price (fresh produce, electronics and other: 30%), or below that app's 7-day high in QuickCompare's price table, which is now read for every type. Permanent MRP markdowns ("84% off" every day) are no longer alerted; deals with no evidence yet are listed as promising. In four scans on 9-10 Dec only 19 of 200 confirmed deals had such evidence. Discount levels are unchanged. Listings without their own history are no longer checked last.
- 46 more searches (fruit and vegetables, dairy and breakfast, meat and frozen, personal care, home, baby and health, gadgets); category limit 100 -> 150.
- Product types: a listing's search term can rule out a type ("hair oil", "kitchen", "deodorant" and other non-food searches are never daily staples), popcorn, protein bars and wafers are packaged snacks, and racks, organisers, containers and dispensers are non-food. Hair oils, popcorn, protein bars and a spice rack were judged at the 50% staple level.
- Product pages checked per scan: 60 → 100 (`scanner.max_product_pages_per_scan`); with more apps and categories, about 100 candidates per location were left for later scans. 22 more everyday categories are searched (salt, besan, honey, pasta, frozen food, chicken, hair oil, deodorant, sanitary pads, batteries and others); category limit 90 → 100.
- QuickCompare refusing the connection (HTTP 403, as its CDN has done for many GitHub runner addresses since 8 Dec 2026) ends the scan at once with status `blocked`, instead of retrying and waiting on page elements. Consecutive blocked rounds pause scheduled scans for 1 h, 2 h, then 4 h; commands and the daily summary keep working. Telegram gets one notice when blocking starts and one when QuickCompare answers again; `/status` shows the pause and the summary counts blocked scans. The block is never worked around.
- On GitHub, locations are scanned one after another with one browser (`scanner.parallel_locations`, `QCDH_PARALLEL_LOCATIONS=0`), and a blocked location ends the round. The PC keeps parallel scanning. The GitHub job limit is 130 min.
- Locations are scanned at the same time, one browser each, so a scan round takes as long as its slowest location instead of the sum. The database and Telegram client are shared; Telegram calls go one at a time. One location crashing no longer stops the others. Live dry run with two locations on the PC: both finished within 29.2 min (18.8 and 29.2 min each).
- Product-page visits are planned: unchanged, already-settled listings are not reopened for 6 hours (`scanner.reverify_unchanged_hours`); fresh produce and electronics are pre-screened with their own listing history; deals-page cards are opened only when they reach their product type's level; alertable candidates go first, best margin first.
- Category rows and deals cards are linked to their product-page listing; price history is read across both (still one observation per scan).

### Added
- Per-scan coverage: candidates, verified, skipped unchanged, pre-screened, deferred, not found in the reloaded list (new `scans` columns, shown in `/status`).
- `QCDH_DB_PATH` selects another database (dry runs).
- `tests/fixtures/classification_labels.json` and tests for the planner, identity links and descriptors.
- `reports/BASELINE_AUDIT.md`, `reports/IMPROVEMENT_PLAN.md`.

Deal levels (Good/Hot/Steal per product type) are unchanged.
