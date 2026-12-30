# QuickCompare Autonomous Telegram Deal Hunter

A small Windows app that checks a price-comparison site (**catchaprice.com** or **quickcompare.in**, set by `source` in `config.json`) every hour (every 30 minutes on GitHub) for your delivery location, keeps its own price history, and sends you a short Telegram alert with the product photo when something is a **good deal for its kind of product** (milk or oil from 50% off MRP, electronics from 75%). It runs on its own via Windows Task Scheduler; Claude Code does not need to be open.

* Only data sources: catchaprice.com and quickcompare.in, one per scan (rendered pages a person would see). Blinkit, Zepto, Instamart, BigBasket and Flipkart Minutes are **never** contacted directly; their links are only recorded from QuickCompare's buttons.
* Free: no paid APIs, no AI models, no scraping services.
* Light: one minimised Edge window during a scan (about 15–30 min per hour), closed afterwards.

---

## 1. One-time setup

1. Install **Python 3.12** from python.org (tick "Add python.exe to PATH" / the `py` launcher). Microsoft Edge is already on Windows 11.
2. Double-click **`scripts\setup.bat`**. It creates `.venv`, installs pinned packages, creates `.env` from `.env.example`, runs a self-check and the unit tests.

## 2. Telegram setup (about 3 minutes)

1. In Telegram, open **@BotFather** (blue tick) → send `/newbot`.
2. Give it a name (e.g. *My Deal Hunter*) and a username ending in `bot` (e.g. `my_qc_deals_bot`).
3. BotFather replies with a **token** like `123456789:AA…`. Open `.env` in Notepad and paste it after `TELEGRAM_BOT_TOKEN=`. **Don't paste it in any chat** (including Claude) or share it.
4. Open your new bot in Telegram and press **Start** (or send `/start`).
5. In the project folder run:
   ```powershell
   .venv\Scripts\python.exe main.py find-chat-id
   ```
   Copy the printed number into `TELEGRAM_CHAT_ID=` in `.env`.
6. Send a test message:
   ```powershell
   .venv\Scripts\python.exe main.py test-telegram
   ```
7. If the service is already running, restart it so it picks up `.env`: `scripts\stop.bat`, then `scripts\start.bat`.

## 3. Run it

* Start now: `scripts\start.bat`. The first scan begins about 10 seconds later.
* Stop: `scripts\stop.bat`.
* Auto-start at logon with crash recovery: run `powershell -ExecutionPolicy Bypass -File scripts\install_scheduler.ps1`. It prints exactly what it will register and asks before changing anything. Remove it with `-Uninstall`.

> ⚠️ **Monitoring stops while the PC is asleep, hibernating, off, or signed out.** It resumes automatically when you sign in again. To keep it running, set *Settings → System → Power → Screen and sleep → "When plugged in, put my device to sleep after: Never"*. Locking the screen is fine. QuickCompare only serves data to a normal (non-headless) browser, so a signed-in session is required. See `docs/HOSTING.md` for always-on options.

## 3b. Run it on GitHub instead (works while your PC is off)

`.github/workflows/hourly.yml` runs one scan round every 30 minutes, at :23 and :53 IST (GitHub may start it late; a run still going makes the next one wait), on GitHub Actions (Linux, Playwright's Chromium in a visible window under a virtual display; tested to work without any VPN/proxy).

1. Repository secrets (Settings → Secrets and variables → Actions): `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and `QCDH_LOCATIONS` = the contents of your `locations.json`.
2. Start the first run by hand (Actions → *Hourly deal scan* → Run workflow) with **baseline** ticked if you already received alerts from the PC version: current deals are then recorded as already alerted.
3. Stop the PC version (`scripts\stop.bat`) so you don't get duplicate alerts.

Differences from the PC version: commands such as `/status` are answered at the start and end of each run (so up to about 30 minutes later). Each run starts the next one at the following :23 or :53 IST slot, because GitHub's own scheduler can skip runs; to stop scanning, disable the workflow (Actions → *Hourly deal scan* → ⋯ → Disable workflow). `/scan` and `/interval` can't change the 30-minute schedule; the price history kept between runs is trimmed to 3 days of category listings (product pages 35 days). Public-repository logs only show counts, never your locations; details and failures go to Telegram.

## 4. Telegram commands (only your chat id is obeyed)

| Command | What it does |
|---|---|
| `/deals` | Confirmed deals from the latest successful scan per location, plus the separate *promising – awaiting history* list |
| `/top3` | Best three confirmed deals |
| `/scan` | Scan now (never overlaps a running scan) |
| `/status` | Health, last scans, category coverage, per-app availability, next scan |
| `/history amul ghee` | Our stored price history for matching products |
| `/location` · `/location enable <id>` | Show / toggle locations |
| `/threshold` · `/threshold 75` | Show deal levels per product type / set the *electronics & other* level |
| `/interval 60` | Show / set minutes between scans (20–1440) |
| `/platforms` · `/platforms disable zepto` | Show / toggle platforms (DMart is always excluded) |
| `/pause` · `/resume` | Pause / resume scheduled scans |
| `/start` · `/help` | Help |

A **daily summary** arrives at **21:00 IST**: scans, products, categories, deals, top 3, max discount and savings, per-platform and per-location counts, failed scans, and health.

## 5. How a deal qualifies

Discount is always computed here: **(MRP − price) / MRP × 100**. The site's "% OFF" label is ignored.

**Deal levels depend on the product type**, worked out from words in the product name (else the category or search term). The word lists are in `deal_types` in `config.json`.

| Product type | 🔥 Good | 🔥🔥 Hot | 🔥🔥🔥 Steal |
|---|---|---|---|
| Daily staples: milk, curd, paneer, butter, ghee, cooking oil, atta, rice, dal, sugar, salt, tea, coffee, eggs, bread… | 40% | 50% | 65% |
| Packaged food & household: snacks, biscuits, chocolate, spices, dry fruits, detergent, soap… | 40% | 55% | 70% |
| Personal care: serum, face wash, lotion, hair oil, deodorant… | 40% | 55% | 70% |
| Fresh fruit & vegetables | 40% | 55% | 70% |
| Baby wipes | 70% | 80% | 90% |
| Shampoo | 80% | 87% | 93% |
| Electronics, including phones and home appliances | 92% | 95% | 98% |
| Cables, covers, screen guards, headphones, power banks | 95% | 97% | 99% |
| Home & everything else: bedsheets, toys, wallets, perfume… | 90% (`/threshold`) | 93% | 96% |

Fresh produce and electronics/everything else must **also** be at least 30% below the usual price in our own history: some apps show unrealistic "MRPs" on loose produce, and gadgets such as smartwatches, earbuds and cables are permanently sold at "90% off" an inflated MRP. Until there is enough history such items wait on the *promising* list instead of alerting. Gadgets, appliances and kitchen tools (one shared word list, `non_food_words` in `config.json`: air fryers, rice cookers, choppers, earbuds…) never count as food, whatever food word their name contains.

Each alert has a **score out of 100**. It starts at 40 for a deal that just reaches its Good level, and rises with a deeper discount, a price well below its usual price, and other apps charging more.

A listing is alerted as soon as all of these hold:

* the location was verified before **and** after the scan (place id, pincode, coordinates, address, and the header text all match);
* the platform is enabled (never DMart), the item is in stock, and MRP and price are valid and non-zero;
* name and pack size were re-verified on the QuickCompare product page. Variable-weight produce ("280-320g") is accepted and labelled *variable weight*. A length, wattage or size ("1 m", "65 W", "90 x 40 cm") identifies a single item and must match exactly; a non-food item with no pack shown is one item. Other unknown pack formats, and food without a readable pack, are not accepted;
* the discount reaches the product type's Good level;
* the price is fresh (< 90 min old) and has a valid QuickCompare product link;
* no coupon / cart-value / membership condition is shown, and the item isn't a near-expiry clearance listing (best-before within 2 days);
* the MRP is not inflated compared with other platforms' MRP for the same product;
* alerts go out **as soon as** a deal is verified on its product page (that page also re-confirms the location), not at the end of the scan. Anything not sent then is sent at the end, after the product page is opened again; it's held if price, MRP, stock or pack changed. `"send_immediately": false` under `alerts` restores end-of-scan sending.

**The alert** is a product photo with five short lines:

```
Amul Taaza Toned Milk · 500 ml
🔥🔥 HOT DEAL · 62% off · score 74
₹12  (MRP ₹32) · usual ₹30
Zepto · ⏱ 8 mins · 📍 <your location>
📉 Lowest we've seen · ₹16 cheaper than Blinkit
```

Each alert also says what **our own price history** shows: *not enough history yet*, a *genuine drop* (≥ 25% below the 30-day median of our observations), or *about its usual price*. To alert only on genuine drops, set `"require_history": true` under `alerts` in `config.json`; other items then go to the *promising – awaiting history* list. Both are the current setting: no proof, no alert. A price that is as far below the cheapest other shop selling the same product (same MRP, same variant) is proof too (`"cheaper_than_other_shops_proves": true`; not for fresh produce or headphones). (`"alert_without_history": true` would also alert items that have no price history yet, marked *not confirmed as a real drop*.)

**Very big discounts on food:** groceries, produce and household items from 60% off MRP (`enough_off` in `deal_types`) are alerted even at their normal price, unless they cost more than usual or than at another shop. The alert says which it is.

**Coverage on Catch-A-Price:** the lists in `catchaprice.lists`, groceries first. The main grocery sections are read in every scan; lists with `"turns": true` take turns, longest unread first, each at least every second scan. At most 96 list loads and 25 product pages per location, at least 5 s apart. The site has no usable price history, so only our own history (3 sightings over 12 h) can prove a drop. A shop missing from a page is treated as unknown, not out of stock.

**Coverage on QuickCompare:** its price-drops page, its category pages, its trending searches, and about 60 extra search terms in `scanner.extra_categories` (tea, oats, ghee, rice, dry fruits, stationery, LED bulbs, mice, earphones, air fryers, …). All lists are sorted by discount, and reading stops once the listings fall 10 points below the lowest deal level (50%). Each scan opens at most 60 QuickCompare product pages, so it plans them: listings unchanged since a check in the last 6 hours that settled them are not reopened, fresh produce and electronics whose own price history shows no genuine drop are skipped, and the remaining candidates go best margin first. `/status` and the database record how many candidates each scan verified, skipped, screened out and deferred. You can only get alerts for what QuickCompare itself shows: in-app or cart-only offers that QuickCompare doesn't list can't be detected.

Fees and final payable amounts are **not shown by QuickCompare**, so the price in an alert excludes delivery and handling fees. "View deal" links point at the real shopping-app URL captured from QuickCompare's button (only when captured). "Compare" opens the QuickCompare product page.

**Re-alerts** happen only on first qualification, a further ≥ 3% drop (1 h cooldown), return to stock (6 h cooldown), or a deal coming back after it ended **at least 3% cheaper than alerted** (or a week later). Only **one variant of a product** (colour or pack size) is alerted per 24 hours. The fingerprint is product + platform + location + price + pack. Telegram sends are retried only when Telegram certainly didn't receive them, so retries never create duplicates.

A **failed scan is never reported as "0 deals"**: it shows as FAILED in `/status`, in the daily summary, and as a one-time warning message.

## 6. Configuration

`config.json` holds threshold, interval, platforms, locations, history/verification rules, cooldowns and scanner limits. Telegram commands store overrides in the database, so `config.json` is never rewritten. Locations are fully separate: each has its own browser profile (`data/profiles/<id>`), its own history and its own alert state.

**Locations** are personal data, so they are not in git: put them in `locations.json` next to `config.json` (same fields as the example in `config.json`; find a place's id with `main.py locate "<place>"`). On GitHub they come from the `QCDH_LOCATIONS` secret. Each location is scanned in turn with its own location check, history and alerts; turn one off with `/location disable <id>`.
## 7. Tests

```powershell
.venv\Scripts\python.exe -m pytest -q
```
runs the mock-data unit tests (price math, pack parsing, location validation, matching, detection, dedup, robots, Telegram formatting/auth/retries).

```powershell
.venv\Scripts\python.exe -m pytest tests/live -m live -s
```
runs the live test against quickcompare.in (opens Edge; takes ~1 minute).

## 8. Files

```
main.py                CLI entry (serve, scan-once, test-telegram, find-chat-id, check, locate, status, summary)
config.py / config.json
scanner/               browser session, robots.txt, location verify/select, DOM extractors, category discovery, scan orchestration
intelligence/          units & pack sizes, matching, history stats, deal detector, dedup
notifications/         Telegram client, message formatting, commands, daily summary
database/db.py         SQLite schema + queries (data/deal_hunter.sqlite3)
scheduler/runner.py    service: APScheduler + Telegram polling, single-instance lock
scripts/               setup.bat, start.bat, stop.bat (+stop.ps1), install_scheduler.ps1
docs/                  FEASIBILITY.md (live-site evidence), RESEARCH.md, HOSTING.md, TEST_REPORT.md
logs/                  rotating logs (2 MB × 5)
```
