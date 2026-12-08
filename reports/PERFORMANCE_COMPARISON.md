# V3 performance comparison

Live dry runs of the `master` code (before) and the `v3` code (after), measured on 2026-12-08. Each run scanned one location with Telegram alerts off.

## Setup and limits

- **Where:** the PC, with Microsoft Edge driven by Playwright. Production runs Chromium under xvfb on GitHub Actions, so absolute times there will differ. The ratios are the useful part.
- **Data:** both code versions started from copies of the same production database snapshot. Each wrote to its own copy.
- **Order:** the runs were sequential, never in parallel, so the site saw one scanner at a time. Throttling was unchanged: at least 3 s between navigations.
- **Run-to-run variation:** the runs were 25–35 minutes apart. QuickCompare's lists and prices changed between runs, so the runs did not see identical inputs.
- **Cold vs warm:**
  - The first v3 run was *cold*: no listing links yet, so nothing could be skipped as unchanged.
  - The later v3 runs were *warm*: they reused the links and checks of the runs before them.
- **Not measured:** CPU time, peak memory and GitHub runner minutes. A single run per configuration gives no variance estimate.

## Results

| | `master` | v3 run 1 (cold) | v3 run 2 (warm) | v3 run 3 (warm, lookup fix) |
|---|---|---|---|---|
| Total time | 23.4 min | 35.3 min | 27.1 min | **20.8 min** |
| Category reading | 13.4 min | 10.5 min | 11.1 min | 12.0 min |
| Category product-page checks | 7.3 min | 23.9 min | 15.2 min | **7.4 min** |
| Product pages opened (deals + categories) | 60 (26 + 34), cap reached | 41 (2 + 39) | 26 (1 + 25) | 29 (1 + 28) |
| Median gap between category product pages | 8 s | 44 s | 43 s | **10 s** |
| Gaps over 60 s | 3 | 5 | 6 | 1 |
| Candidates (at or above their type's level) | not recorded | 201 | 217 | 186 |
| … checked on a product page | ~34 | 42 | 26 | 29 |
| … skipped, unchanged since a recent check | — | 0 | 25 | 28 |
| … screened out, no genuine drop in history | — | 125 | 138 | 108 |
| … deferred | — | 4 | 9 | 9 |
| … not found when the list was reopened | not recorded | not recorded (~30) | not recorded (~19) | 12 |
| Confirmed deals | 5 | 14 | 13 | **17** |

The run 1 and run 2 "not found" figures are derived as candidates minus all recorded outcomes. Run 3 records them directly.

## What changed the numbers

**1. More of the candidate list is covered.**
- `master` spent its 60-page budget on 26 Price-drops cards and the same ~34 top-margin category listings, so the remaining ~170 candidates were never examined.
- v3 accounts for every candidate:
  - most are settled from history or an unchanged recent check without a visit;
  - alertable ones are checked first;
  - the rest are checked only while budget lasts.
- This is why confirmed deals rose from 5 to 13–17. Examples are dal, moong, oats, ghee, green tea and baby wipes, which `master` never reached.

**2. Slow lookups were the cost of reaching further (fixed in run 3).**
- A listing whose product page has never been opened is reached by reopening its category list and clicking it.
- A read-only probe of 35 such lookups in 6 categories (`data/audit/probe_lookup.py`, local) found that:
  - every candidate had appeared on the list's first screen when it was first read;
  - 13 of the 35 were **absent from the reloaded list**, because QuickCompare lists change between loads;
  - the old lookup then scrolled empty space for 25 rounds, about 37 s per miss.
- The lookup now stops once two scroll rounds show nothing new, logs the miss, and counts it (`scans.not_found`, shown in `/status`).
- Category check time fell from 15.2 to 7.4 minutes, and the median gap between pages from 43 s to 10 s.

**3. Warm runs skip unchanged listings.**
- 25–28 listings per warm run were not reopened, because their price, MRP and stock matched a product-page check from the last 6 hours.

## Remaining limits

- **Missed listings are still missed in that scan.** A listing missing from the reloaded list is not checked; the scan only stops wasting time on it. Once a listing's product page is opened, its path is stored and later scans go there directly, so misses should fall as paths accumulate. This has not been measured over many scans.
- **Category reading (11–13 min) is now the largest phase** and was not changed.
- **GitHub timings are unverified.** CI timing will only be known after deployment, which needs your approval.
