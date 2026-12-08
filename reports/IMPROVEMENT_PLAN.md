# V3 improvement plan

Source: `reports/BASELINE_AUDIT.md`. Work happens on the `v3` branch. Nothing reaches `master` (production) without your approval. Deal levels are not changed.

## Status

| # | Work | Audit items | Status |
|---|---|---|---|
| 1 | Verification coverage and speed | H-1, H-2, M-1, M-6 | **Done on `v3`**, measured offline and in live dry runs, see below |
| 2 | Product types and pack sizes | M-3, H-4 | **Done on `v3`** |
| 3 | Safe state on GitHub | H-3, M-4, M-7 | Not started. The extra encrypted backup needs your approval. |
| 4 | Alerts | M-2, M-5, Low items | Not started (L-1 fixed along the way) |
| 5 | QA suite, deal-accuracy replay, daily report, user manual, recovery guide | Phases 6–9 of the brief | Not started |

## 1. Verification coverage (done)

**Problem:**
- Every scan used its 60 product-page visits.
- About 30 went to Price-drops cards, of which only about 10 reached a deal level.
- The rest went to about 30 of the ~200 category candidates, always the same top-margin ones.

**Approach:**
- **One identity for a listing.** A category row or deals card is linked to its product-page listing (same platform, verified name, same pack, unambiguous). Price history is read across all linked keys, still at most one observation per scan. Listing sightings now count towards history, so electronics and produce get their history sooner.
- **Visits are planned** (`LocationScanner._plan`):
  1. *Skip* a listing whose price, MRP and stock are unchanged since a product-page check in the last `reverify_unchanged_hours` (6) that settled it: below level, rejected, promising, or alerted. A confirmed deal that was not alerted (cap or held) is never skipped. A skipped deal keeps its alert state.
  2. *Pre-screen* types that need a genuine drop (fresh produce, electronics & other). When the listing's own history already shows the price is not at least 30 % below usual, no visit is made; the alert would be refused anyway.
  3. *Alertable first, by margin*; listings still building history afterwards, least recently checked first, only while the budget lasts.
- **Price-drops cards** are opened only when they reach their type's level, the same rule category rows use.
- **Coverage is recorded** on every scan: candidates, verified, skipped unchanged, pre-screened, deferred.

**Evidence:**
- Offline replay of the 12 latest production scans, using the new rules on recorded listings, per scan on average:

  | | Before | After |
  |---|---|---|
  | Category candidates competing for ~30 pages | ~203 | — |
  | Price-drops cards opened | ~30 | ~10 |
  | Alertable candidates | — | ~27 |
  | Pre-screened out | — | ~161 |
  | Waiting for history | — | ~18 |

  So **every alertable candidate fits in the 60-page budget**.
- The replay under-states pre-screening (old data has no links) and does not model skipping unchanged listings.
- Live dry-run results: `reports/PERFORMANCE_COMPARISON.md`. With the list-lookup fix, a warm scan took 20.8 min (`master`: 23.4) and confirmed 17 deals (`master`: 5).

**Not changed:**
- The 60-page cap.
- Scan rate and throttling (3 s minimum between navigations).
- Deal levels.
- Alert rules.

## 2. Product types and pack sizes (done)

- **Shared `non_food_words` list** in `config.json`, applied to every food type. It replaces the drifting per-type copies of gadget words. Snack, sweet and personal-care words now override staple words.
- **More fruit and vegetables recognised.** Dried fruit counts as packaged.
- **Labelled test set** `tests/fixtures/classification_labels.json`: 120 real listing names from production, typed by hand. Before: 82/120 correct. After: 120/120. The rules were tuned on this set, so accuracy on new names will be lower; extend the set when a misclassification is found.
- Of 2,009 production names at 50 %+ off, 57 changed type. Every change was reviewed by hand.
- **Pack sizes:** lengths, wattages and dimensions ("1 m", "65 W", "90 x 40 cm") are exact single-item descriptors. "set", "bunch", "combo", "pack of N" count as pieces. A non-food item with no pack shown is one item. Food without a readable pack is still rejected.
  - Product-page observations with an unreadable pack drop from 576 to 315. The 313 that remain have no pack at all; they are accepted only for non-food items. The other 2 are bare numbers, refused on purpose.
  - Product keys of items whose pack was unreadable before change, so their (short) history starts again.

## 3. Safe state on GitHub (proposed, needs approval)

| Change | Approval needed? |
|---|---|
| Cache-miss guard: a run that restores no database runs as a baseline (records current deals as already alerted, sends a warning) and never saves a database with less scan history than it restored | No (behaviour fix) |
| Checkpoint and integrity check before saving the cache; a database that fails is not saved | No |
| Record each expected :23/:53 slot; report gaps in `/status` and the daily summary | No |
| **Second encrypted backup** of the database, independent of the Actions cache. Proposal: once a day, an `openssl` AES-256 copy (key in a secret, like the export) committed to a separate orphan branch, keeping the last 7. Zero cost; restored automatically when the cache is missing. | **Yes: storage architecture** |

## 4. Alerts (proposed)

- Send immediately only top-tier deals; queue the rest and send them best-first within the 15-alert cap (M-2).
- Escape error text in failure warnings (M-5).
- Allow-list shop link hosts (L-5).
- The brief's extra commands (`/watchlist`, `/watch`, `/health`, …) and the new alert layout will be shown to you before building.
