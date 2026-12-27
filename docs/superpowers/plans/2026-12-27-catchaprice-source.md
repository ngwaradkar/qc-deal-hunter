# Catch-A-Price source: build plan

**Goal:** scan catchaprice.com with the existing rules, alerts and history.
**Architecture:** `scanner/sites.py` names the two sites. `scanner/catchaprice.py`
parses cards and sets the place. `scanner/cap_scan.py` subclasses
`LocationScanner`, whose `run` gains hooks for the site-specific steps.
**Spec:** `docs/superpowers/specs/2026-12-27-catchaprice-source-design.md`.
Executed inline in this session; approved 2026-12-27 with "exact address".

## Global constraints
Deal levels and `require_history` unchanged; no table changes; no address, token
or chat id in code, logs or reports; list loads <= 30 and product checks <= 10
per place, >= 5 s apart; HTTP 403/429 stops at once; nothing pushed without OK.

## Review focus (each has a test)
- Mixed models on one card: other shop's id, MRP and history never leak across.
- One amount on a listing (no MRP shown) is not read as price = MRP.
- "Unavailable" is unknown: no price stored, no "back in stock" alert.
- Address resolves to the wrong place: every form tried, then no scan.
- Data requests refused while the page itself loads: `blocked`, not "0 deals".

## Tasks
1. **Sites, robots, browser.** `Site(id, name, base, host, product_prefix,
   refused)`; `site_for(cfg)`; `robots.check(path, base)`;
   `BrowserSession(..., site=QUICKCOMPARE)`. Tests: host guard, 429, profiles apart.
2. **Reader.** `parse_link(url) -> (listing_id, link_name)`,
   `parse_card(raw) -> list[dict]`, `cards(page)`, `same_model(a, b)`,
   `link_pack(name)`, `evaluate_place(state, loc)`, `set_place(session, loc)`.
   Tests on trimmed samples in `tests/fixtures/`.
3. **Scan flow.** `LocationScanner` hooks; `CatchaScanner`; detector and Telegram
   buttons accept both sites; mutes cover the same product at other shops.
4. **Scheduler.** Source picks the scanner; block state and wording per source.
5. **Verify.** All unit tests, then one PC trial with no alerts, on a copy database.
