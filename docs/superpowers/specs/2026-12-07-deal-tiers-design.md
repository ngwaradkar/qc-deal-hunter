# Deal tiers by product type, deal score, short photo alerts

Status: approved 2026-12-07.

## Intent

A single 75%-off-MRP bar misses what the user actually buys. Everyday staples
rarely drop far: milk usually ₹32 at ₹16 (50% off) or cooking oil usually ₹160
at ₹80–100 (≈40–50% off) is a good deal. Meanwhile loose produce on some apps
carries unrealistic "MRPs" (potato ₹9 "instead of" ₹71), so many current alerts
are leaves and onions that are not real bargains. Alerts are also long, so
Telegram drops the photo (captions are limited to 1024 characters) and the user
cannot recognise the product at a glance.

Goal: alert on what is a good deal *for that kind of product*, rate it, and
send a short message with the product photo.

Non-goals: new data sources, scraping shopping apps directly, AI models,
user-specific purchase history.

Anti-goals: alert floods from produce with fake MRPs; fabricated "usual" prices;
a rating that implies certainty the data does not support.

## Approaches considered

1. **Product type from the name with per-type levels (chosen).** A small,
   configurable keyword list maps each product name to a type; each type has its
   own Good/Hot/Steal discount levels. Cheap, explainable, testable offline.
2. Per-category levels from QuickCompare's category. Rejected: most deals come
   from the "Price drops" page, whose category says nothing about the product.
3. History-only ("x% below its usual price"). Rejected as the main rule: the
   hourly GitHub runs keep only 3 days of listing history, so most products have
   too little history; used as an extra signal and as the gate for produce.

## Design

### Product types (config `deal_types`, my call on the lists)

Checked in order; the first match wins; anything unmatched is `other`.

| Type | Matches (whole words in the product name, then in the listing's category/search term) | Good | Hot | Steal | Extra rule |
|---|---|---|---|---|---|
| `staple` | milk, curd, dahi, paneer, butter, ghee, oil (cooking), atta, flour, rice, dal, pulses, sugar, salt, jaggery, tea, coffee, eggs, bread, poha, besan, sooji/rava | 50 | 60 | 70 | — |
| `fresh` | vegetables, fruits, leaves, onion, potato, tomato, banana, … (produce words) | 65 | 75 | 85 | also ≥ 30% below our recorded usual price; with too little history it is *promising*, not alerted |
| `packaged` | snacks, chips, namkeen, biscuits, chocolate, noodles, sauce, spices/masala, dry fruits, juice, detergent, dishwash, cleaner, soap, shampoo, toothpaste, … | 65 | 75 | 85 | — |
| `other` (electronics, kitchenware, home, everything else) | default | 75 | 85 | 90 | — |

Exclusion words stop a staple match on non-food items (hair/body/massage oil,
chocolate milk is `packaged`, tea cup/kettle, rice cooker, etc.). Lists live in
`config.json` so they can be tuned without code changes.

`/threshold N` keeps working and moves the `other` type's Good level (current
behaviour for electronics); `/threshold` with no argument lists all types.

### Qualification

The single `threshold_percent` gate becomes "discount ≥ the type's Good level".
All existing verification checks stay unchanged (location, stock, product page,
pack size, freshness, coupons, near-expiry, inflated MRP). `fresh` adds the
history gate above.

The listing stage classifies each row by name so only rows at or above their
own type's Good level are opened on product pages. Lists are read down to the
lowest Good level (50) minus the early-stop margin; that margin drops from 15 to
10 points to limit extra reading. Scan time impact is measured on a live run.

### Tier and score

- Tier from the discount against the type's levels: 🔥 Good, 🔥🔥 Hot, 🔥🔥🔥 Steal.
- Score 0–100 (replaces the old ranking score, used for alerts, `/top3` and the
  daily summary):
  `40 + 35 × (discount − Good)/(100 − Good) + 15 × min(below-usual %, 50)/50 + 10 × min(cheaper-than-other-apps %, 50)/50`,
  where unknown history or no other apps contribute 0. A deal that just meets
  its Good level with nothing else known scores 40.

### Alert (photo caption, ≤ 1024 characters)

```
🔥🔥 HOT DEAL · 52% off · score 64
Amul Taaza Toned Milk · 500 ml
₹16  (MRP ₹32) · usual ₹30
Zepto · ⏱ 8 min · 📍 Sample Tower
📉 Lowest we've seen · ₹12 cheaper than Blinkit
[View on Zepto]  [Compare]
```

- Line 1: re-alert reasons keep their own heading (price dropped again, back in
  stock, deal is back) followed by the tier.
- Line 3: "usual ₹X" only when history is sufficient.
- Line 5 (history/comparison, one line, parts omitted when unknown): lowest we've
  seen / x% below usual / about its usual price / new, no history yet; cheapest
  other app difference.
- Dropped from the alert (still in `/deals` and the database): unit price,
  offer-condition line (offers with conditions are rejected anyway), the fees
  disclaimer (moved to `/help` and README), verified time, best-before.
- Photo sent whenever an image URL exists; if Telegram rejects the photo, the
  text is sent instead (existing behaviour).

### Product images

Only 5 of 48 alerted observations had an image URL. The builder checks the live
product page and listing card DOM (no invented selectors) for the product
picture, stores it with the observation, and falls back to the listing-card
image. A regression test covers the extraction from a saved page fragment.

## Left to the builder

Exact keyword lists and exclusions, where classification lives
(`intelligence/` owns it; scanner and formatting consume its result), how the
category/search term is passed to the classifier, and README/test-report updates.
