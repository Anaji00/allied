# Roadmap, run 2: the CRM features that matter, and the ones to leave out

Written 5 Dec 2026 by the frontend-research session. Research only: no code or data changed, nothing committed.
For a six-person design-only firm that sends parts overseas, with a secretary-admin and non-technical staff. Design rule: "guide the sheep to water": zero hops, one obvious button per row, first screen is Today.
Built from `CRM_BLOAT_AND_GUI_RESEARCH.md`, `loved-hated-research.md`, `ROADMAP_NEXT.md` and the component folders in `frontend/src`. Screen names come from file names in the tree; confirm each in the app before relying on it.

## A. The 8 features that matter most

| # | Feature | Verdict | Where it is now | Why it matters to this firm | Smallest version |
|---|---|---|---|---|---|
| 1 | **One-click next action per record** | Keep, **partly built** | `jobs/order-journey.tsx` shows the steps; `today/today-hub.tsx` | Staff should never ask "what now?" A job moves through quote, deposit, photos, freight, invoice; the next step is always known. | One filled button in the record header whose label is the next step ("Ask the vendor for a price", "Approve the photos", "Add the freight"); a red "No next step" chip when none. |
| 2 | **Activity timeline per company** | Keep, **built** | `contacts/company-page.tsx`, `contacts/contacts-list.tsx` | Owens Corning alone is about half of the order board; everything about a plant in one place saves hours of searching. | Last 10 events with "Show more"; mail linked to the company (`secretary/mail-company.tsx`); every company name anywhere is a link. |
| 3 | **Follow-up reminders** | Keep, **built** | `today/old-quotes.tsx`, `today/reorder-reminders.tsx`, `today/chase-hub.tsx`, `today/after-delivery.tsx` | Repeat plants and the 52 old quotes are the growth; late vendors and delivery papers are the daily leak. | One Today chip "Due today (n)" and one button per row (Chase, Close, Keep, Draft the reorder). Nothing sends by itself. |
| 4 | **Quick log (call, note, visit)** | Keep, **partly built** | `contacts/log-note.tsx`, `jobs/call-note.tsx`, `data/follow-button.tsx` | Phone calls and plant visits are how the business runs; if logging takes more than 10 seconds it will not happen. | "Log a call" on the company and job header: who, what, next date (three fields, today and "me" prefilled). |
| 5 | **Saved views** | Keep, **partly built** | `data/saved-views.tsx` (tables) | Each person wants "Mine", "Late", "Quiet for 60 days" without building filters. | Three built-in views on every list (Mine, Late, Quiet 60 days), remember each person's last one. No view builder. |
| 6 | **Duplicate catch** | Keep, **partly built** | Backend checks leads; `leads/find.tsx` says "Already on your list"; `leads/make-customer.tsx` handles a 409 with candidates | Boards already hold duplicate POs and spelling variants; duplicates make customer and vendor history lie. | On add (company, contact, RFQ): "Looks like Owens Corning Amarillo: use it?" using the alias list; never merge by itself. |
| 7 | **One search** | Keep, **built** | `shell/command-menu.tsx`, the customer status search on Today | The owner and the secretary look things up all day; "where is the order for PO 8123?" must be one box. | Answer first ("Shipped Dec 3, with the forwarder"), then the records; "Opened lately" before typing. |
| 8 | **Undo** | Keep, **partly built** | `lib/undo.ts`, undo on drafts and cell edits | Non-technical people click fast and fear clicking. Undo is what makes the app safe to learn. | A 10-second "Undo" toast for Done, Snooze, stage change and Approve; sends keep their existing second-click and undo window; label what cannot be undone. |

Also keep as plumbing, not as features to sell: the lead list from your own history (`leads/leads-home.tsx`, `leads/pipeline.tsx`), the monday saved-copy strip, quote sheets (`jobs/quote-sheet.tsx`), Sage files with put-back.

## B. Features commonly sold in CRMs that this firm should NOT have

| Skip | Why |
|---|---|
| Custom-field and workflow builders | People hate blank-canvas setup (Attio: "three months and we still hadn't built our lists") and monday's learning curve. Ship ready-made automations only. |
| Report and dashboard designer | Six numbers and a trust page already answer the owner; a designer creates months of upkeep. |
| Sales forecasting, weighted pipeline value, charts | Few deals, long lead times, no data to forecast from; false precision. |
| Lead scoring beyond a plain "why" line | Six people know their customers; a score adds a number nobody trusts. |
| Cold-outreach sequences and mass email | The growth is repeat plants and old quotes, not cold lists; also a compliance and reputation risk. |
| Web scraping and LinkedIn search | Terms-of-service risk, poor data; manual add and CSV are enough. |
| Customer portal | Customers already send POs by email; it adds support work. |
| E-signature, marketing campaigns, landing pages | Not how Allied sells; other tools do this better. |
| Territory, commission and quota management | Six staff; no reps on commission. |
| Native phone app | The phone layout plus camera upload covers shop-floor use. |
| Calendar and meeting scheduling, call dialer | Staff already have calendars and phones; avoid a second place to look. |
| Gamification, leaderboards | Adds pressure, no value for a team of six. |
| More than one pipeline, many stages | One path (request to shipment) is clearer; the order journey already covers it. |
| A separate "conversations" or social inbox | Comments live on the job; mail lives in Email. |

## C. The order to build the "partly built" ones
1. One primary button in every record header (feature 1).
2. Three built-in views per list and "Due today" chip (features 5 and 3).
3. "Log a call" on company and job (feature 4).
4. Duplicate warning on add (feature 6).
5. 10-second undo for Done, Snooze, stage change, Approve (feature 8).
