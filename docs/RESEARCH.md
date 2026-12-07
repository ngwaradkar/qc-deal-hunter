# Library and prior-art research (2026-12-06)

Checked via PyPI JSON and the public GitHub API; nothing was cloned or executed.

| Project | Version / activity | License | Decision |
|---|---|---|---|
| microsoft/playwright-python | 1.65.3, pushed 2026-12-04, 15k★ | Apache-2.0 | **Used.** Drives the preinstalled, signed Microsoft Edge (`channel="msedge"`), so no extra browser download. |
| encode/httpx | 0.29.0, pushed 2026-11-26 | BSD-3-Clause | **Used** for Telegram Bot API, robots.txt, sitemap. |
| agronholm/apscheduler | 3.11.3 (stable 3.x), pushed 2026-11-21 | MIT | **Used** (BackgroundScheduler, interval + cron, `max_instances=1`, `coalesce`). 4.x is still pre-release. |
| python-telegram-bot | 22.8, very active | LGPL-3.0 (lib) / GPL-3.0 (repo) | **Not used**: pins `httpx<0.29`, which conflicts with httpx 0.29, and it is heavy for ~4 Bot API methods. A ~150-line httpx client covers sendMessage/sendPhoto/getUpdates/setMyCommands with explicit duplicate-safe retry rules. |
| anthropics/skills `webapp-testing` | active | see repo | Pattern applied: reconnaissance-then-action (render → inspect DOM → derive selectors). Its "always headless" advice does not fit this site (headless gets no data; see FEASIBILITY.md). |
| python-dotenv 1.2.4, tzdata | maintained | BSD-3 / Apache-2.0 | Used. |

## Comparable projects (pattern reference only)

GitHub searches for "price tracker telegram", "quick commerce price comparison" and "product matching grocery" found mostly small, unlicensed or stale repos, several of which scrape shopping platforms directly (out of scope here). `nikosklms/FareBot` (MIT, active) is a reasonable pattern reference for a self-hosted Telegram tracker. No third-party code was copied or run.

## Security notes

* Secrets are only in `.env` (gitignored). The bot token is redacted from all error text, and httpx request logging is turned down because its URLs contain the token.
* Commands are accepted only from `TELEGRAM_CHAT_ID` (and `TELEGRAM_ALLOWED_USER_IDS`); others are ignored without a reply.
* Page content is treated as data. Text is HTML-escaped before it goes into Telegram messages, and only `https://` URLs captured from the site become buttons.
