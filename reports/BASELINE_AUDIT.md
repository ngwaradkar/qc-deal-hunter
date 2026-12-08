# Baseline audit — QuickCompare Deal Hunter (v2, commit 8e4a938)

Audit date: 8 Dec 2026. Scope: Phase 1 of the V3 brief (read-only audit, no behaviour changed).

## How this baseline was measured

| Source | What it is | Type of evidence |
|---|---|---|
| `pytest -q` (local, Windows, Python 3.12) | 222 tests, all unit/fixture level | Executed |
| Production database | Encrypted export of the Actions cache taken 8 Dec 05:06 UTC, decrypted locally into the git-ignored `data/` folder (deleted when the V3 work ends). 35 scans, 93,263 observations, 1,380 deal decisions, 113 alerts | Real production data |
| GitHub Actions | Run list, cache list, cache usage, and the logs of all 39 runs whose logs are still available | Real production data |
| Source review | Every module on the path QuickCompare → Telegram → database, plus both workflows | Source-derived reasoning |
| `ruff` (pyflakes, bugbear, bandit rule sets), `pip-audit` | Static analysis, dependency CVEs | Executed |

Not executed in this phase: the live-site test (`tests/live`), browser end-to-end tests, sending any Telegram message, fault-injection on GitHub. Those belong to Phases 6 and 9.

Severity scale: **Critical** = secret/personal-data exposure or production data loss now; **High** = genuine deals systematically missed, or a realistic event causing wrong or flooding alerts; **Medium** = degraded accuracy, speed or resilience with a bounded impact; **Low** = hygiene, defence in depth, or cosmetic.

## Baseline numbers

| Metric | Value | Evidence |
|---|---|---|
| Automated tests | 222 passed, 0 failed (16.6 s) | pytest output |
| Scans in database | 35: 34 ok, 1 failed ("process ended during scan", the first run of the second location) | `scans` table |
| Scan duration (last 12) | median 22.2 min, max 39.9 min; 3 of 12 > 30 min (they skip the next slot) | `scans` start/finish |
| Product pages per scan | 56–60; the 60-page cap was reached or nearly reached in **35 of 35** scans | `scans.product_pages` |
| Category candidates per scan | 157–226 listing groups at or above their type's Good level | observations, re-classified with current rules |
| Category product pages per scan | 26–33 | product-page observations not from the deals page |
| Distinct pages verified, 12 scans | 172 pages, 702 visits; 20 pages verified in ≥ 10 of 12 scans | observations |
| Alerts | 113, all `sent` with a Telegram message id (100 % recorded delivery); 76 "new deal", 37 "deal is back" | `alerts` |
| Deal decisions | 558 confirmed, 234 promising, 588 rejected | `deals` |
| Database integrity | `PRAGMA integrity_check` = ok; 44.7 MB raw, 5.6 MB compressed in cache | export |
| Secrets in public git history / logs | none found | see Security |
| Dependency CVEs | none (`pip-audit`) | executed |

Phase timings (median of scans 24–35, from observation timestamps; boundaries are approximate):

| Phase | Median | Range |
|---|---|---|
| Browser start + location check | 0.5 min | 0.5–0.6 |
| Price-drops page and its ~30 product pages | 1.7 min | 1.4–1.9 |
| Reading ~64 category/search lists | 9.2 min | 8.7–10.5 |
| Verifying ~30 category candidates | 10.4 min | 4.1–27.3 |
| End location check, detection, alerts | 0.1 min | 0.1 |

## Findings

### High

**H-1. Most category candidates are never verified, so genuine deals are missed.**
*Files:* `scanner/scan.py` (`scan_deals`, `scan_categories`, `_by_margin`), `config.json` (`max_product_pages_per_scan: 60`).
*Evidence:* every scan reached the cap. Each scan read 157–226 listing groups at or above their type's Good level but opened only 26–33 of them. The ordering is deterministic (best margin first), so the same pages are re-opened every scan: 20 pages were verified in ≥ 10 of 12 consecutive scans, while lower-margin candidates are never reached.
*Impact:* the dominant cause of missed deals. Staples and packaged food that sit just above their level are the most likely to be starved, because electronics with inflated "90 % off" MRPs always have the largest margin.
*Fix:* spend product-page visits only where they can change the outcome:
- skip listings whose price and MRP are unchanged since a recent verification that already decided them;
- for electronics and fresh produce, use the listing history the bot already has to drop permanent discounts before opening the page;
- rotate fairly through the rest;
- record candidates that were deferred.

**H-2. Price-drops cards below every deal level use half the verification budget.**
*Files:* `scanner/scan.py:163-189`.
*Evidence:* every enabled-platform card on `/deals` is opened (27–37 per scan), but only 5–11 of them reach their type's Good level. Those ~20 wasted visits are about a third of the cap.
*Impact:* feeds H-1.
*Fix:* open a card only when its listed discount reaches its type's level, the same rule category rows already use.

**H-3. A missed cache restore would cause an alert flood and overwrite history.**
*Files:* `.github/workflows/hourly.yml` (restore with `restore-keys: qcdh-db-`, save with `if: always()`), `scheduler/runner.py:run_once`.
*Evidence (source-derived, not reproduced):*
- If the restore misses (eviction, outage, a key change), the run starts with an empty database.
- It is not in baseline mode, so every current deal counts as "new" (up to 15 alerts per scan, scan after scan).
- That empty history is then saved as the newest cache key, which every later run restores. The loss is permanent.
*Impact:* repeat alerts for every deal already sent, and loss of all price history, pause state and platform settings.
*Fix:*
- When the restore misses, run that scan in baseline mode and say so in Telegram.
- Never save a database whose scan history is shorter than the one restored.
- Keep a second, independent encrypted backup. This is a storage change and needs your approval.

**H-4. Non-food items with dimension, power or missing pack sizes can never alert.**
*Files:* `intelligence/units.py` (`parse_pack`), `intelligence/detector.py:65-67`.
*Evidence:* the most common rejection reasons among listings already above their level are:

| Rejection reason | Decisions |
|---|---|
| `pack size not verifiable (None)` | 214 |
| `'1 m'` | 62 |
| `'65 W'` | 35 |
| `'90 x 40 cm'` | 32 |
| `'15.5 cm'` | 15 |

*Impact:* a genuine price drop on a cable, charger, mat or gadget is rejected even after the electronics history check would pass. You asked for electronics on genuine drops only, not never.
*Fix:* treat length, power, dimensions and "no pack shown" as a single-item descriptor that must match exactly between listing and product page, instead of as unverifiable.

### Medium

**M-1. Category verification is slow and erratic (4–27 minutes).**
*Files:* `scanner/scan.py:264-283` (`open_group`), `verify_listing`.
*Evidence:* a product without a stored path is reached by reloading its category list and scrolling up to 25 times to find the row. Price-drops product pages take about 3.4 s each; category ones take 8–55 s.
*Impact:* three of the last 12 scans ran over 30 minutes and skipped a slot.
*Fix:*
- Store the product path for every listing that leads to a page; product-page and category keys only match 56 % of the time (see M-6).
- Group verifications by category so a list is loaded once and several rows are opened from it.

**M-2. The 15-alerts-per-scan cap fills in discovery order, not best-first.**
*Files:* `scanner/scan.py:_alert_now`, `_send`.
*Evidence:* alerts are sent the moment a deal is verified. Price-drops deals are verified first in page order, then category deals by margin. Only the end-of-scan pass sorts by score.
*Impact:* on a busy scan, the 15 slots go to whatever was verified first.
*Fix:* keep immediate sending for clearly top-tier deals (steal, or score above a bar), queue the rest, and send them best-first.

**M-3. Snacks containing staple words are judged at the 50 % staple level.**
*Files:* `config.json` `deal_types`, `intelligence/deal_types.py`.
*Evidence:* the four examples in the brief (milk frother, rice cooker, oil dispenser, electric tea kettle) are classified correctly. A 40-name spot check found 6 errors:
- "Butter Muruku" → staple;
- "Beetroot Chips … No Palm Oil" → staple; it was a real candidate at 61 %, which is below the 65 % packaged level;
- "Sugar Free Gold" → staple;
- "Tea Coaster Set" → staple;
- "Paneer Tikka Ready to Cook" → other;
- "Screen Cleaner & Duster" → packaged.

*Impact:* false positives at a lower threshold, and an occasional false negative.
*Fix:*
- Snack and product-form words (chips, muruku, coaster, "free") should override staple keywords.
- Add a labelled classification test set taken from real listing names.

**M-4. The database is cached without its WAL file and without an integrity check.**
*Files:* `hourly.yml` (cache path is only `deal_hunter.sqlite3`), `database/db.py` (WAL mode), `main.py` (`vacuum` in `finally`).
*Evidence (source-derived):*
- A run that is cancelled or killed skips the final checkpoint, yet the save step still runs (`always()`).
- Writes still in `-wal` are lost; the 3 cancelled runs in history are examples.
- A kill during an automatic checkpoint can leave a main file that is only consistent together with its WAL.

*Impact:* lost alert records cause repeat alerts. Rarely, a corrupt copy becomes the newest cache.
*Fix:* add a separate checkpoint and `integrity_check` step before saving. Save only a database that passes, otherwise keep the previous key.

**M-5. Failure warnings can be rejected by Telegram.**
*Files:* `scheduler/runner.py:143`.
*Evidence:* `out.error` is inserted into an HTML-mode message without escaping. Playwright timeout errors often contain `<button …>`-style text, which Telegram's HTML parser rejects (HTTP 400).
*Impact:* the "scan failed" warning, the one message that must arrive, can be lost.
*Fix:* escape the error text, and add a regression test.

**M-6. Listing and product-page observations of one product often use different keys.**
*Files:* `scanner/scan.py:113` (canonical h1 + majority brand) versus `:253` (row brand + row name).
*Evidence:* only 108 of 192 product-page keys (56 %) also appear as category-listing keys.
*Impact:* price history is split. Electronics and produce that need history build it only on the rare scans that verify them, so they stay "promising" much longer than necessary. The stored product paths also miss.
*Fix:* link the listing key to the product-page key when a page is opened (one owner for product identity), and read history through that link.

**M-7. Missed scan slots and a dead scan chain go unnoticed.**
*Files:* `hourly.yml`, `scheduler/runner.py`.
*Evidence:* the startup failure at 19:23 UTC on 7 Dec stopped the chain for 2.5 hours (until the backup cron fired at 21:58). Nothing recorded or reported the gap.
*Impact:* silent coverage holes, like the missed Medimix deal.
*Fix:*
- Record the expected slot on each run and report gaps in `/status` and the daily summary.
- A total GitHub outage cannot be reported from inside GitHub; document that limit.

### Low

| ID | Issue | File | Fix |
|---|---|---|---|
| L-1 | `recent_alert_families` matches `LIKE '%|<location id>'`; `_` in an id is a wildcard | `database/db.py` | match an exact suffix |
| L-2 | The daily summary covers 00:00–21:xx IST; scans after the summary are never summarised | `notifications/commands.py:daily_summary` | report the previous 24 h |
| L-3 | `actions/checkout` keeps the job token on disk while the scan runs, and the whole job has `actions: write`; actions are pinned by tag, not SHA | `hourly.yml` | `persist-credentials: false`, step-scoped token, SHA pins |
| L-4 | Location ids (building names) are stored in the cached database. Only workflows in this repository can read the cache, and fork PR runs need your approval (`all_external_contributors`) | `hourly.yml`, secret `QCDH_LOCATIONS` | use opaque ids in CI |
| L-5 | Captured shop links are checked for `https://` only, not for a known shop domain | `notifications/telegram.py:keyboard` | allow-list platform hosts |
| L-6 | The public `docs/TEST_REPORT.md` names one of the locations | `docs/TEST_REPORT.md:71` | reword |
| L-7 | Static analysis: unused imports, unused loop variables, a silent `except: pass`, SHA-1 used for a non-security key | various | tidy |

### Design decisions, recorded (not defects)

- A photo send that times out is recorded as `uncertain` and **not** followed by a text copy. This prevents duplicates and can very rarely lose an alert (QA-016 must test both paths).
- Price history is reduced to one observation per scan, with the product page winning (`db.history`). Repeated sightings in one scan therefore do not raise confidence (QA-034), but see M-6.
- Staples and packaged food alert on MRP discount alone when history is short ("New — no price history yet"). Electronics and fresh produce need history. This is your current rule and is unchanged.

## Security

| Check | Result |
|---|---|
| Bot token, chat id, export key in the full public history (`origin/master`) | Not present (searched for the exact values and the generic token pattern) |
| Place ids, coordinates, addresses, pincodes in the public history | Not present. They exist only in a private repository and a local branch. |
| Commit author emails on the public repo | GitHub no-reply address only |
| Public run logs (all 39 still downloadable) | No location names, place ids, addresses, chat id or bot id |
| Public artifacts | Only the encrypted database export (1-day retention) |
| Cached database | No addresses (`verified_address` empty in all 35 scans); contains location ids (L-4) |
| Telegram command authorisation | Chat id plus optional user allow-list; other users are ignored (unit-tested) |
| Token in error text | Telegram errors are passed through `redact()`; `httpx` request logging is silenced |
| Dependencies | `pip-audit`: no known vulnerabilities |

No credential exposure was found, so no rotation is needed.

## Test-suite quality

- 222 tests (101 functions, many parametrised) cover parsing, detection, de-duplication, formatting, authorisation and database behaviour using synthetic data. Two tests use saved QuickCompare HTML.
- **No test runs the scan orchestration** (deals → categories → verification → alert) against recorded pages. Gaps H-1, H-2 and M-2 are invisible to the suite.
- The live test is opt-in and was not part of this baseline.
- So "222 passing" says the pieces behave as written. It does not show the bot finds the deals that are there.

## Recommended order of work (for approval)

1. **Coverage first (H-1, H-2, M-1, M-6):** pre-screen, de-duplicate and rotate verification; direct product paths. Expected effect: far more candidates verified within the same 60-page cap, and shorter scans. Measure before and after on live scans.
2. **Accuracy (H-4, M-3):** single-item pack descriptors; classification overrides with a labelled test set taken from real listing names.
3. **Safe state (H-3, M-4, M-7):**
   - cache-miss guard;
   - integrity-checked saves;
   - recording of missed slots.

   Option needing approval: an extra encrypted backup of the database.
4. **Alerts (M-2, M-5)** and the Low items.

Thresholds stay as they are. Nothing has been deployed.
