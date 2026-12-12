# Genuine deals only, and more categories (2026-12-12)

## Why
Of 200 listings confirmed in four scans (9-10 Dec), 19 had evidence of a price
drop. 67 sat at their usual price every day (permanent MRP markdowns such as
84% "off" sesame) and 114 had no history yet. The user wants alerts only for
genuine deals, and wider product coverage.

## Approaches
- **A. Require proof of a drop (chosen).** Every product type needs the price
  to be a set percentage below either its 30-day usual price (our history) or
  that app's recent high in QuickCompare's price table. Permanent markdowns
  are never alerted. Fewer alerts, nearly all real.
- B. Only stop "usual price" alerts. Keeps unproven first sightings, about half
  of which are permanent markdowns too.
- C. Lowest-ever only. Too strict: QuickCompare's history is short.

## Design
- Discount levels (staple 50, packaged 65, fresh 65, other 75) are unchanged.
- `alerts.require_history` becomes true. One rule owns "how far below normal":
  a type's own `min_below_usual` (fresh, other: 30%), else
  `history.genuine_drop_min_percent` (25%) for staples and packaged goods.
- Evidence order: our 30-day history when sufficient; otherwise QuickCompare's
  price table (now read for every type on the product page); with neither, the
  deal is "promising" (listed, not alerted).
- The scan plan no longer puts no-history listings last: the product page's
  price table can prove a drop, so they are ordered by discount margin like
  the rest. Listings whose own history already shows too small a drop are
  still skipped.
- Categories: about 45 more search terms (fruit and vegetables, dairy and
  breakfast, meat and frozen, personal care, home, baby and health, gadgets);
  category limit 100 -> 150.

## Not in scope
Changing discount levels, alert cap (15 per location per scan), page limit (100).
