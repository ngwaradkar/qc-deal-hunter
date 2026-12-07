# Free hosting options (written note only — nothing deployed)

Constraint discovered during feasibility: quickcompare.in only returns data to a **non-headless** browser, so the scanner needs a desktop session (or a virtual display) with a real Chromium/Edge. That rules out most "serverless" free tiers.

| Option | Fits? | Notes |
|---|---|---|
| **This PC (current setup)** | ✅ | Free and already working. Monitoring stops while the PC sleeps, hibernates or is off, and resumes at the next logon/wake (the task restarts it). To keep it scanning, set Windows *Power & battery → Screen and sleep → "When plugged in, put my device to sleep after: Never"*, leave it plugged in, and stay signed in (locking the screen is fine). |
| Oracle Cloud "Always Free" ARM VM (Ampere A1) | ⚠️ possible | Enough RAM for Chromium on Linux with Xvfb (headed under a virtual display). Needs a card for sign-up, capacity is often unavailable, and India-region IPs may matter for location-based results. Migration: Linux service + `chromium` channel. |
| Google Cloud e2-micro (free tier, US regions) | ❌ mostly | 1 GB RAM is too little for a headed browser; US IPs. |
| GitHub Actions (cron) | ✅ technically (tested 2026-12-07) | A one-off probe on `ubuntu-latest` (US, Microsoft network) with a visible Chromium under Xvfb verified the Location 1 location and read 46 price-drop cards and 28 milk listings in 1 min 25 s — no VPN/proxy. Trade-offs: private repos get 2,000 free min/month (only ~2–3 rounds/day); public repos are unlimited but expose code and config (move addresses to Secrets); history must be kept in the Actions cache between runs; Telegram commands are only answered during a run; scheduled starts can be late; scraping on Actions is a grey area of GitHub's terms. |
| Render / Railway / Fly.io free tiers | ❌ | Sleep on idle or very small RAM; no persistent disk on free plans. |
| Raspberry Pi 4/5 at home (one-off hardware cost) | ✅ | Low power, always on; Chromium + Xvfb; same code with `browser_channel: "chromium"`. |

Recommendation: keep running on this PC with sleep disabled while plugged in. If 24×7 coverage matters later, a Raspberry Pi or an Oracle Always-Free VM is the realistic free/cheap path.
