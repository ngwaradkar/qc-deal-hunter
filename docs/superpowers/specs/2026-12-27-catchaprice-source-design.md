# Catch-A-Price as a second price source (2026-12-27)

Status: approved by the user on 2026-12-27, with the exact address.

## Why
QuickCompare refuses GitHub's runners (since 8 Dec) and the home Wi-Fi (since
16 Dec), so no full scan has succeeded for days. The user wants genuine deals on
Telegram again, at zero cost, without getting around any block.

`catchaprice.com/grocery` needs no login. Its robots.txt allows all paths. Its
terms do not mention automated use: that is silence, not permission.

## Goals and non-goals
- Same alerts, commands, deal levels and price-drop rule, fed by the new site.
- QuickCompare's code and history stay; one setting chooses the source.
- Not in scope: new deal levels, DMart/JioMart alerts, Amazon Now (not on this
  site), reading the site's data requests directly, proxies or disguises.

## Approaches
- **A. New reader inside the current bot (chosen by the user).** Reuses rules,
  Telegram, dedup and history. Costs changes where the code assumes QuickCompare.
- B. Separate bot. Isolated, but two sets of rules, mutes and history.
- C. Read the site's data requests. Faster, but not offered for public use.

## Observed on the site (27 Dec, by hand)
- List: `/grocery/s?category=<c>&sub_category=<s>&sort=price_low`; 20 cards, 20
  more per scroll. No discount sort. Relevance order can change between loads.
- Card: `div[role=button][aria-label]` with brand, name, pack buttons, and one
  link per shop holding delivery time, price and MRP (second amount), or
  "Unavailable". One amount only means that no MRP is shown.
- A card can mix models. Each shop link carries the shop's own product id and,
  except on Instamart, that product's name.
- Product page: `/grocery/product/<n>`, reached by clicking a card. It has the
  same shop links. Its price chart shows only the best price of any shop, without
  dates, so it cannot prove a price drop and is not used.
- Chosen place: `localStorage` keys `lat`, `lon`, `pincode`, `address`.
- Shops come and go between loads (Blinkit and Zepto at Balewadi).

## Design
**Setting.** `source` in `config.json`: `catchaprice` or `quickcompare`. One
source runs per scan. Site address, allowed host, robots.txt, block state and
the wording of Telegram messages follow the source.

**Reader.** New `scanner/catchaprice.py`: pure parsing of card and shop-link
data, plus place selection. A new scan flow uses it and hands observations to the
existing `_evaluate`, `_send` and `detect_and_alert`.

**Place.** Search text is either the PIN code or the location's existing
`search_query` or full address (the user chose the exact address); no secret changes. Accepted only
if the site's PIN code equals `expected_pincode` and the point is within 5 km
(PIN code) or 500 m (address). Checked before and after the scan, and before
each alert. Otherwise: `location_failed`, no alerts.

**Identity.** `product_key` is `cap:<shop>:<shop product id>`, so mixed models
never share a price history. The name comes from the shop link. A listing is
rejected when its link name does not match the card's (existing similarity limit)
or states a different pack size.
- Instamart has no name in its link: it qualifies only if it is the card's only
  shop, or its MRP equals that of a name-checked shop on the card.
- 👎 must still mute the product at every shop: besides the key, the mute check
  compares the product family (`dedup.same_family`).

**What is read.** Up to 41 list loads per place (30 until phones and appliances were added) (a page or a scroll counts as
one), 5 s or more apart, always the same pages so that history builds up:
Covers & Accessories 2, Earbuds and Headsets 3, Power banks 1, and 2 each for
Atta/Rice/Dal, Oil/Ghee/Masala, Dairy, Munchies, Sweet Tooth, Breakfast,
Tea/Coffee, Cold Drinks, Bakery, Cleaning, Personal Care, Fruits & Vegetables.
Electronics lists are sorted by price, low to high; the others by relevance.

**Checking a deal.** A listing that meets its level and price drop is opened on its product page (at
most 10 per place). It is alerted only if the same shop link shows the same
price and MRP there. `detector.evaluate` accepts the active source's product link
instead of only `quickcompare.in/p/`. Telegram buttons: the shop, and "Compare on Catch-A-Price".

**Rules.** Unchanged. `alerts.require_history` stays on, so every alert needs our
own history: at least 3 sightings over 12 hours, then 25-30% below usual.

**Missing is unknown.** A shop or product not seen in a scan is not recorded as
out of stock. Alert states of one source are not ended by the other's scans.

**Blocking.** HTTP 403 or 429, or a challenge page, stops the scan at once as
`blocked`; the existing 1/2/4 h pauses and single notice apply, stored per
source. Three empty lists in a row fail the scan ("page changed?").

**Project rules.** `CLAUDE.md` says QuickCompare is the only source; approval of
this design changes that line to name both sites. Its other rules stay.

**Storage.** No table changes and nothing deleted. Old QuickCompare history is
kept but not linked: only 2 of 133 compared listings had a matching id.

## Rollout (each step needs the user's OK where marked)
1. Build on `deal-coverage` with unit tests on saved, trimmed page samples.
2. One trial scan on the PC, without alerts.
3. **OK needed:** push the branch; one-page check from GitHub, no secrets.
4. **OK needed:** deploy to `master`, run once with no alerts, then every 2 h.
If GitHub is refused, stop and ask the user where to run it. The user may also
write to the site's support address first; its reply overrides this design.

## Risks
- First alerts take at least 12 hours, more likely days.
- Accessories rarely reach 98%: the best of the 20 cheapest was about 90%.
- A changing relevance order slows history for items outside the top lists.
- Prices are the site's; only 5 were compared with ours
  by hand (2 by shop id, 1 by name, 2 by an identical price and MRP pair only).

## Decided by the user: exact address
The site's lookup is exact for one form of an address and kilometres off for
another, so `search_query`, the full address and `search_query` + PIN are tried
in turn; the 500 m and PIN checks decide.

| | PIN code only | Exact address |
|---|---|---|
| Shared with the site | the area | the same search text QuickCompare got |
| Accuracy | 3-4 km away; may be another local store | the user's own store |
