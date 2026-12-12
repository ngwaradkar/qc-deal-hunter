# Genuine Deals Only Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Alert only deals with evidence of a real price drop, and search about 45 more categories.

**Architecture:** One function owns "how far below normal a product type must be". The detector, the scan plan, the product-page reader and `/start` text use it instead of reading `min_below_usual` directly. Config turns `alerts.require_history` on.

**Tech Stack:** Python 3.12, pytest, Playwright (unchanged).

**Spec:** `docs/superpowers/specs/2026-12-12-genuine-deals-design.md`

## Global Constraints
- Discount levels unchanged: staple 50, packaged 65, fresh 65, other 75 (hot/steal unchanged).
- Required drop: type `min_below_usual` when set (fresh, other: 30); else `history.genuine_drop_min_percent` (25) when `alerts.require_history` is true; else none.
- Alert cap 15 per location per scan and page limit 100 unchanged. Category limit 100 -> 150.

## Review Focus
- Own history sufficient and showing a usual price, while QuickCompare's table shows a higher recent high: own 30-day history wins (not alerted). Test in Task 1.
- Product page without a price table (read fails or table absent): deal is promising, never confirmed. Test in Task 1.
- `require_history` false (PC users who turn it off): staples/packaged keep MRP-only behaviour. Test in Task 1.
- No-history listing in the scan plan is ordered with the rest, not dropped. Test in Task 2.
- Listing whose own history shows too small a drop is still skipped before opening. Existing test in Task 2.

---

### Task 1: One rule for the required drop, used by the detector

**Files:**
- Modify: `intelligence/deal_types.py`, `intelligence/detector.py`, `notifications/commands.py` (`_levels`)
- Test: `tests/unit/test_genuine_deals.py` (new)

**Interfaces:**
- Produces: `required_drop(t: DealType, cfg: dict) -> float | None` in `intelligence/deal_types.py`.

- [ ] **Step 1: Write failing tests** in `tests/unit/test_genuine_deals.py`:
  - `test_required_drop_per_type`: with `require_history` true, staple 25, packaged 25, fresh 30, other 30. With it false, staple and packaged None, fresh and other 30.
  - `test_usual_price_staple_is_not_alerted`: staple with sufficient own history at its usual price -> status `rejected`.
  - `test_staple_drop_in_own_history_is_confirmed`: price 30% below the 30-day usual -> `confirmed`, history_status `genuine_drop`.
  - `test_staple_without_history_confirmed_by_site_table`: no own history, `site_history` max 30% above price -> `confirmed`, `site_drop`. 10% above -> not confirmed.
  - `test_staple_without_any_history_is_promising`: no own history, no site table -> `promising`.
  - `test_own_history_beats_site_table`: sufficient own history at usual price plus site max 50% higher -> `rejected`.
  - `test_require_history_off_keeps_mrp_only`: `require_history` false, staple without history -> `confirmed`.
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest -q tests/unit/test_genuine_deals.py` and see them fail (import error for `required_drop`).
- [ ] **Step 3: Implement** `required_drop`. In `detector.evaluate` use `need_drop = required_drop(t, cfg)` wherever it reads `t.min_below_usual`. In `commands._levels`, show the required drop from `required_drop`.
- [ ] **Step 4: Run** the new tests plus `tests/unit/test_site_history.py tests/unit/test_deal_types.py`. All pass.
- [ ] **Step 5: Commit** `feat(detector): require evidence of a price drop for every product type`.

### Task 2: Scan plan and product page use the rule

**Files:**
- Modify: `scanner/scan.py` (`_plan`, its two callers, `read_product_page` site-history condition)
- Test: `tests/unit/test_db.py` (plan tests), `tests/unit/test_site_history.py`

**Interfaces:**
- Consumes: `required_drop` (Task 1).
- Produces: `_plan(cands) -> list[tuple[dict, dict]]`. One queue, ordered by margin plus feedback bonus. The `later` queue is removed.

- [ ] **Step 1: Update tests.** `_plan_one` returns `"first"` or `"skipped"`. The no-history mouse case expects `"first"`. The test at `tests/unit/test_db.py:188` expects one list. Add `test_staple_product_page_reads_site_history` (site history requested for a staple when `require_history` is true).
- [ ] **Step 2: Run** them and see them fail.
- [ ] **Step 3: Implement.** `_plan` prescreens with `required_drop` and puts no-history listings in the single queue. The callers use the single list. `read_product_page` reads site history when `required_drop(...)` is not None.
- [ ] **Step 4: Run** the full suite `.venv/Scripts/python -m pytest -q`. All pass.
- [ ] **Step 5: Commit** `feat(scanner): judge every type's drop on its product page; one planning queue`.

### Task 3: Config, categories, changelog

**Files:**
- Modify: `config.json`, `CHANGELOG.md`

- [ ] **Step 1:** Set `alerts.require_history` to true. Add these 45 search terms to `scanner.extra_categories`: apple, grapes, pomegranate, papaya, carrot, cucumber, garlic, ginger, lemon, mushroom, yogurt, cream, peanut butter, muesli, health drink, green tea, fish, mutton, prawns, frozen paratha, nuggets, sunscreen, razor, shaving, perfume, lip balm, hair colour, conditioner, body wash, handwash, sanitizer, air freshener, scrub sponge, aluminium foil, cling wrap, phenyl, baby lotion, baby oil, vitamins, ORS, phone case, screen guard, hair dryer, straightener, smart bulb, torch. Set `scanner.max_categories` to 150.
- [ ] **Step 2: Run** the full suite. All pass, and a config test shows 125 or more categories.
- [ ] **Step 3:** Add a CHANGELOG entry. Commit `feat: genuine deals only; 45 more categories`.
