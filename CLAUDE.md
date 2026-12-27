# CLAUDE.md — QuickCompare Deal Hunter

Personal, local Windows app. Read `docs/FEASIBILITY.md` before touching the scanner.

## Hard rules
- quickcompare.in and catchaprice.com (approved 2026-12-27) are the **only** data sources; `source` in `config.json` picks one per scan. Never request Blinkit/Zepto/Instamart/BigBasket/Flipkart/DMart sites; outbound "Open in …" navigations are captured and aborted in `scanner/browser.py`.
- Read only the rendered DOM. Do **not** call either site's data service (`api.quickcompare.in`, Catch-A-Price's API) directly, forge `x-request-id`, or decrypt its encrypted responses. No stealth plugins, UA spoofing, `navigator.webdriver` patching, CAPTCHA solving or login.
- Headed Edge (`channel="msedge"`, minimised) is required. Headless gets no data. Keep it honest (no disguise).
- Respect robots.txt (`scanner/robots.py`, fail-closed) and keep `min_navigation_interval_seconds` ≥ 3.
- Never fabricate prices, history, stock, fees or results. Unknown stays unknown (`None`, "unverified", "insufficient history").
- No alerts unless the location verified before and after the scan. A failed scan must never read as "0 deals".
- Secrets live only in `.env` (gitignored). Never print or log the bot token.

## Layout
`sites.py` (the two sites) → `scanner/` (browser, robots; QuickCompare: location, extract, discovery, scan; Catch-A-Price: catchaprice, cap_scan) → `intelligence/` (units, matching, history, detector, dedup; pure functions) → `database/db.py` → `notifications/` (telegram, formatting, commands, notifier) → `scheduler/runner.py` → `main.py`.

## Commands
- Unit tests (mock data, no network): `.venv\Scripts\python.exe -m pytest -q`
- Live test (opens Edge): `.venv\Scripts\python.exe -m pytest tests/live -m live -s`
- One real scan without alerts: `.venv\Scripts\python.exe main.py scan-once --location <location_id> --no-alerts`
- Git Bash mangles args starting with `/`; prefix with `MSYS_NO_PATHCONV=1`.

## When the site changes
Selectors are documented in `docs/FEASIBILITY.md`. Re-inspect the live DOM (reconnaissance first), update `scanner/extract.py`, then run the live test.
