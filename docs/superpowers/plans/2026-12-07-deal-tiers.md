# Deal Tiers and Short Photo Alerts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Qualify deals against per-product-type discount levels, rate them (Good/Hot/Steal + 0–100 score), and send short photo alerts.

**Architecture:** A new pure module `intelligence/deal_types.py` owns classification, tiers and the score; the detector, scanner, formatting and commands consume its results (no other module re-derives a type or level). Formatting builds a ≤1024-char caption so `send_rich` can attach the photo. Product images are fixed at the extractor after a live DOM probe.

**Tech Stack:** Python 3.12, Playwright (sync), SQLite, httpx/Telegram Bot API, pytest.

**Spec:** `docs/superpowers/specs/2026-12-07-deal-tiers-design.md`

## Global Constraints

- Levels: staple 50/60/70; fresh 65/75/85 + ≥30% below usual price (insufficient history → promising); packaged 65/75/85; other 75/85/90.
- `other.good` = effective `threshold_percent` (so `/threshold N` and DB overrides still apply).
- Score: `40 + 35×(disc−good)/(100−good) + 15×min(below_usual%,50)/50 + 10×min(cheaper%,50)/50`, unknown parts contribute 0, clamp 0–100, 1 decimal.
- `scanner.early_stop_margin_percent` 15 → 10; listing cutoff = lowest Good level − margin.
- Caption must be ≤ 1024 characters (check on the HTML string that is sent).
- QuickCompare only, rendered DOM only, no invented selectors: image selectors come from the live probe in Task 5.
- Public repo: no addresses, place ids, token or chat id in code, docs, tests or CI logs.
- Tests: `.venv/Scripts/python.exe -m pytest -q` from `D:\Antigravity\quickcompare_deal_hunter`.

## Review Focus

- Staple word inside a non-food name ("Hair Oil", "Tea Cup Set", "Rice Cooker", "Milk Chocolate") → must not be `staple` (Task 1 test).
- Very long product names (electronics titles ≥ 300 chars) → caption still ≤ 1024 and photo still attached (Task 3 test).
- A `fresh` item with no history at a 90% "MRP" discount → promising, not alerted (Task 2 test).
- `/threshold 80` → only `other` moves; staples stay at 50 (Task 4 test).
- Missing image URL or Telegram photo rejection → text alert still sent (existing `send_rich` fallback; Task 3 test).

---

### Task 1: Product types, tiers and score

**Files:**
- Create: `intelligence/deal_types.py`
- Modify: `config.json` (add `deal_types`, set `scanner.early_stop_margin_percent` to 10)
- Test: `tests/unit/test_deal_types.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class DealType: id: str; label: str; good: float; hot: float; steal: float; min_below_usual: float | None`
  - `load_types(cfg: dict) -> list[DealType]` — from `cfg["deal_types"]` in order, `other` last with `good=cfg["threshold_percent"]` and hot/steal from config.
  - `classify(name: str | None, context: str | None, types: list[DealType], cfg: dict) -> DealType` — whole-word, case-insensitive match of each type's `keywords` (phrases allowed) against `name` first (all types in order), then against `context`; a type's `exclude` words veto that type for that text; fallback `other`.
  - `tier(discount: float | None, t: DealType) -> str | None` — `"steal" | "hot" | "good" | None`.
  - `min_good(types: list[DealType]) -> float`
  - `deal_score(discount: float, t: DealType, below_usual_pct: float | None, cheaper_pct: float | None) -> float`
  - `TIER_LABEL = {"good": "🔥 GOOD DEAL", "hot": "🔥🔥 HOT DEAL", "steal": "🔥🔥🔥 STEAL"}`

`config.json` shape (keyword lists are the builder's call, per spec table; keep `packaged` before `staple` only if needed to make "milk chocolate" packaged — otherwise use `exclude`):

```json
"deal_types": [
  {"id": "staple", "label": "Daily staple", "good": 50, "hot": 60, "steal": 70,
   "keywords": ["milk", "curd", "dahi", "paneer", "butter", "ghee", "oil", "atta", "flour", "rice", "dal", "..."],
   "exclude": ["chocolate", "hair", "body", "massage", "baby", "cup", "mug", "kettle", "cooker", "..."]},
  {"id": "fresh", "label": "Fresh produce", "good": 65, "hot": 75, "steal": 85, "min_below_usual": 30,
   "keywords": ["onion", "potato", "tomato", "leaves", "banana", "vegetables", "fruits", "..."], "exclude": []},
  {"id": "packaged", "label": "Packaged & household", "good": 65, "hot": 75, "steal": 85, "keywords": ["..."], "exclude": []},
  {"id": "other", "label": "Electronics & other", "hot": 85, "steal": 90}
]
```

- [ ] **Step 1: Write failing tests** in `tests/unit/test_deal_types.py` (cfg fixture = `load_static_config()` deep copy, as in `test_detection_dedup.py`):
  - `test_classify_staples`: "Amul Taaza Toned Milk", "Fortune Sunflower Refined Oil", "Aashirvaad Whole Wheat Atta", "Tata Salt" → `"staple"`.
  - `test_classify_exclusions`: "Parachute Coconut Hair Oil", "Ceramic Tea Cup Set", "Pigeon Rice Cooker", "Cadbury Dairy Milk Chocolate" → not `"staple"`.
  - `test_classify_fresh_packaged_other`: "Onion" → fresh; "Coriander Leaves" → fresh; "Lay's Chips" → packaged; "Leopard Wireless Mouse" → other.
  - `test_classify_uses_context_when_name_silent`: `classify("Amaranth Red", "Leafy Vegetables", ...)` → fresh; `classify("XYZ", "Price drops", ...)` → other.
  - `test_other_good_follows_threshold`: cfg `threshold_percent=80` → `load_types(cfg)[-1].good == 80` and staple good stays 50.
  - `test_tier_boundaries`: staple: 49.9 → None, 50 → good, 60 → hot, 70 → steal.
  - `test_score`: `deal_score(50, staple, None, None) == 40.0`; `deal_score(52, staple, 46.7, 42.9)` == `round(40 + 35*2/50 + 15*46.7/50 + 10*42.9/50, 1)` (= 64.0); `deal_score(100, other, 80, 80) == 100.0`.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/unit/test_deal_types.py -q` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `intelligence/deal_types.py` and the `config.json` changes. Word matching: `re.search(rf"\b{re.escape(kw)}\b", text, re.I)`; plural forms are listed explicitly in config (no stemming).
- [ ] **Step 4: Run** the same command — Expected: all pass.
- [ ] **Step 5: Commit** `feat: classify products into deal types with tiers and score`.

### Task 2: Detector uses the type's levels

**Files:**
- Modify: `intelligence/detector.py` (`evaluate`, replace `score`)
- Modify: `tests/unit/test_detection_dedup.py`
- Test: `tests/unit/test_detection_dedup.py`

**Interfaces:**
- Consumes: Task 1 `load_types`, `classify`, `tier`, `deal_score`.
- Produces: `Decision.metrics["deal_type"]` (id), `["tier"]` (`good|hot|steal`), `["score"]`; `Decision.score` = `deal_score(...)`. `evaluate` signature unchanged; it classifies with `classify(display_name-equivalent of brand+name, c.get("category"), ...)`. The old `score()` function is deleted.

- [ ] **Step 1: Write/adjust failing tests:**
  - Change `test_discount_computed_not_taken_from_site` to a non-staple name (e.g. `name="Wireless Mouse", brand=None`) so 50% stays `below_threshold`.
  - `test_staple_confirmed_at_50`: `obs(name="Toned Milk", brand="Amul", mrp=32.0, price=16.0, pack_raw="500 ml", card_pack_raw="500 ml")` with empty history → `confirmed`, `metrics["tier"] == "good"`, `metrics["deal_type"] == "staple"`.
  - `test_other_needs_75`: mouse at 70% → `below_threshold`.
  - `test_fresh_without_history_is_promising`: `obs(name="Onion", brand=None, mrp=71.0, price=9.0, pack_raw="1 kg", card_pack_raw="1 kg")`, empty history → `promising`.
  - `test_fresh_needs_30pct_below_usual`: Onion at ₹9 with history `[10, 10, 11, 10]` → `rejected`; with history `[20, 20, 22, 20]` → `confirmed`.
  - `test_score_matches_deal_score`: confirmed decision's `score == metrics["score"]` and is in `[40, 100]`.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/unit/test_detection_dedup.py -q` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.** Gate `disc < t.good` → `below_threshold` (reason names the type and level). For `t.min_below_usual`: insufficient history → `promising` (reason "fresh produce: needs price history"); sufficient and `drop_pct < t.min_below_usual` → `rejected`. Score inputs: `below_usual_pct = metrics.get("drop_vs_usual_pct")`, `cheaper_pct = metrics.get("cross_platform_advantage_pct")`.
- [ ] **Step 4: Run** full suite `.venv/Scripts/python.exe -m pytest -q` — Expected: all pass.
- [ ] **Step 5: Commit** `feat: qualify deals by product-type levels`.

### Task 3: Short alert caption

**Files:**
- Modify: `notifications/formatting.py` (`deal_message`, `deal_line`)
- Modify: `scanner/scan.py` / `notifications/notifier.py` only where they count sends (photo vs text) for the run summary
- Modify: `main.py` `cmd_run_once` output line: `location N: status, X qualifying deals, Y alerts sent (Z with photo)`
- Test: `tests/unit/test_location_telegram.py`

**Interfaces:**
- Consumes: `Decision.metrics["tier"|"score"|"deal_type"]`, `TIER_LABEL`.
- Produces: `deal_message(c, d, h, peers, loc, reason) -> tuple[str, list[tuple[str, str]], str | None]` (signature unchanged). `SendResult` gains no fields; `send_rich` returns which path was used via a new `SendResult.kind: str = "text" | "photo"` default `"text"`.

Caption lines (omit a part when unknown; spec layout):
1. `<b>{heading} · {disc:.0f}% off · score {score:.0f}</b>` — heading = `TIER_LABEL[tier]` for "new deal"; re-alert reasons keep "📉 PRICE DROPPED AGAIN" / "🔁 BACK IN STOCK" / "♻️ DEAL IS BACK" followed by ` · {tier emoji}`.
2. `{display_name} · {pack_raw}` (+ ` (variable weight)`), name cut to 150 chars with `…`.
3. `<b>{price}</b>  (MRP {mrp})` + ` · usual {usual}` when history sufficient.
4. `{platform} · ⏱ {delivery_info} · 📍 {location label}`.
5. History/compare: `📉 Lowest we've seen` (price ≤ lowest) or `📉 {x}% below usual` or `📊 About its usual price` or `🆕 New — no price history yet`; plus ` · {rs(diff)} cheaper than {next platform}` when another in-stock platform is pricier.

- [ ] **Step 1: Write failing tests:**
  - `test_alert_is_short`: caption has ≤ 5 lines, contains tier label, `52% off`, `₹16`, `MRP ₹32`, platform, delivery text, location label; does not contain "Fees", "Offer conditions", "Verified".
  - `test_alert_long_name_fits_photo`: 400-char name → `len(text) <= 1024` and image URL returned.
  - `test_alert_history_lines`: insufficient → "no price history"; genuine drop → "below usual"; usual_price → "usual price".
  - `test_send_rich_falls_back_to_text`: fake client whose `send_photo` returns `failed` → `send_message` called, `kind == "text"`; success → `kind == "photo"`.
  - Update the existing variable-weight message test to the new layout.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/unit/test_location_telegram.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** caption, `deal_line` prefix with tier emoji from stored metrics (no emoji when metrics lack a tier), `SendResult.kind`, photo count in run output.
- [ ] **Step 4: Run** full suite — Expected: all pass.
- [ ] **Step 5: Commit** `feat: short deal alerts with tier, score and photo`.

### Task 4: Scanner and commands use type levels

**Files:**
- Modify: `scanner/scan.py` (`__init__`, `read_product_page` outbound-capture gate, `collect_category` cutoff and candidates, `_cold_skip`)
- Modify: `notifications/commands.py` (`cmd_threshold`, help/start text, `/status` threshold line)
- Test: `tests/unit/test_db.py` (cold skip), `tests/unit/test_ci_mode.py` or a new `tests/unit/test_scan_levels.py`

**Interfaces:**
- Consumes: Task 1 `load_types`, `classify`, `min_good`.
- Produces: `LocationScanner._good_level(name: str | None, brand: str | None, category: str | None) -> float`; `self.cutoff = min_good(types) - margin` replaces `self.threshold` everywhere (delete `self.threshold`).

- [ ] **Step 1: Write failing tests:**
  - `test_listing_candidate_levels`: `_good_level("Toned Milk", "Amul", "Dairy")` → 50; `_good_level("Wireless Mouse", None, "mouse")` → 75 (construct the scanner with a temp `Database` like the existing cold-skip tests).
  - `test_cold_skip_uses_lowest_level`: two reads with best 45% → not cold (cutoff 40); two reads with best 30% → cold.
  - `test_threshold_command_moves_other_only`: `/threshold 80` → reply lists staple 50 and other 80; `/threshold` alone lists all four types.
- [ ] **Step 2: Run** those tests — Expected: FAIL.
- [ ] **Step 3: Implement.** Category rows: candidate when `disc >= _good_level(...)` with `cat["name"]` as context; deal cards are unchanged (all opened). Outbound capture in `read_product_page`: `disc >= _good_level(canon, canon_brand, category)`.
- [ ] **Step 4: Run** full suite — Expected: all pass.
- [ ] **Step 5: Commit** `feat: scanner and commands use product-type levels`.

### Task 5: Product images from the live page

**Files:**
- Create: `tools/probe_images.py` (one-off, prints only element attributes, no personal data)
- Modify: `scanner/extract.py` (`ROWS_JS` image pick, product-page `image` pick)
- Test: `tests/unit/test_extract_images.py` with saved HTML fragments under `tests/fixtures/`

Evidence so far: deal-card images work (483/483); category rows 0/15050; product pages reached from categories 0/109 (the gallery `img[alt=h1]` never matches and og:image is the site default). Note images are blocked by the route guard (`block_images_fonts`), so the probe must report `src`, `srcset`, `data-src` and `currentSrc` attributes, not loaded pixels.

- [ ] **Step 1: Probe.** Run `tools/probe_images.py` locally (pattern: `tools/probe_silent.py`, Edge off-screen, verified location) on one category search page and one product page opened from it; save the product-image elements' outer HTML (trimmed) as `tests/fixtures/category_row_image.html` and `tests/fixtures/product_page_image.html`. Record the chosen selectors in the commit message.
- [ ] **Step 2: Write failing tests** that load each fixture into Playwright's `page.set_content` and assert `extract.category_rows(page)[0]["image_url"]` / `extract.product_page(page)["image_url"]` start with `https://` and are not the og default.
- [ ] **Step 3: Run** `.venv/Scripts/python.exe -m pytest tests/unit/test_extract_images.py -q` — Expected: FAIL.
- [ ] **Step 4: Implement** the selectors the probe found (prefer `src`, then the largest `srcset` entry, then `data-src`; only `https://`).
- [ ] **Step 5: Run** full suite — Expected: all pass.
- [ ] **Step 6: Commit** `fix: capture product images on category and product pages`.

### Task 6: Docs, push and live check

**Files:**
- Modify: `README.md` §5 (levels table, tiers, score, short alert; fees disclaimer moves here), `/threshold` row in §4; `docs/TEST_REPORT.md` (new section with measured results).

- [ ] **Step 1:** Update docs; run full suite — Expected: all pass.
- [ ] **Step 2:** `git push origin master`; dispatch `hourly.yml` (no baseline) with `gh workflow run hourly.yml -R ngwaradkar/qc-deal-hunter --ref master`.
- [ ] **Step 3:** When it completes, record in `docs/TEST_REPORT.md`: run duration vs previous runs, `location 1:` line (deals, alerts, alerts with photo). Expected: run success and photo count > 0 if any alert was sent. Commit and push `docs: test report for deal tiers`.
