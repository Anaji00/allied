# Roadmap next: what to remove, what to build

Written 4 Dec 2026 by the frontend-research session. Research only: no code edited, no real data touched, nothing committed.
Read for this: `HANDOFF_CLAUDE.md` (section 1B), `CRM_BLOAT_AND_GUI_RESEARCH.md`, `BUILD_LIST.md`, `SYSTEM_WALKTHROUGH.md`, `backend-shapes-*.md`, and a check of the tree (`git ls-files`, routes in `app/api/v1/endpoints`, a search of `frontend/src` for each route). I did not run the app, so screen behaviour is from the code.

Owners: **Frontend** (the single frontend writer), **senior-swe** (backend), **copilot-crm** (docs and CRM research). Effort S, M or L.

## A. Bloat to remove or hide (max 8, best first)

| # | Item | What changes | Why | Effort | Owner | Needs |
|---|---|---|---|---|---|---|
| 1 | Committed scratch files: `scratch_p90.py`, `tmp_r11b.py`, `vendor_contacts_proposed.csv`, `sage_test_import/` (all tracked by git; `tests/_patch_g.py` is also named in HANDOFF) | Remove them from git (`git rm`). First grep the tests for `sage_test_import`; if used, move it to `tests/fixtures/`. Move the vendor contacts proposal into `PEOPLE_DRAFT.md` or the owner's inbox. | They are scratch work in the repo root and can be mistaken for real data. | S | senior-swe | Owner's OK to remove tracked files |
| 2 | Two copies of the master lists (`app/data/master_vendors.csv` and `data/catalog/master_vendors.csv`, same for customers and items) | One copy is the source; the other is deleted or generated. Confirm which `DATA_DIR` resolves to in the running app. | Two sources of truth caused the vendor-address mismatch. | S-M | senior-swe | Owner decision on which copy; no migration |
| 3 | `app/services/agent_memory_cache.py` (411 lines of hard-coded demo vendors and orders) and its `/cache` routes | Read vendors from the master list (spec already sent); then delete the hard-coded demo orders and point the Orders screen at `/accounts` and `/orders`. | Hard-coded sample data can show next to real data. | M | senior-swe | None (spec with the coordinator) |
| 4 | Repo-root clutter: 5 PDFs (`Allied_*.pdf`, `Allied-Operations-Overview.pdf`), `HANDOFF_GEMINI.md`, `HANDOFF_CLAUDE.md`, `PEOPLE_DRAFT.md`, `MEETING_*`, `AFTER_MEETING.md`, `PITCH_PLAYBOOK.md`, `QUOTE_PIPELINE_PLAN.md`, three `backend-shapes-*.md` | Move to `docs/` (keep README, CLAUDE.md, SYSTEM_WALKTHROUGH, INTEGRATION_GUIDE at the root). Archive finished handoffs. | The root should say what the project is. | S | copilot-crm | Owner's OK |
| 5 | Redirect-only pages: `app/conversations/page.tsx`, `app/mine`, `app/ball`, `app/projects`, `app/rfqs`, `app/shipments`, `app/vendors`, `app/carriers` | The redirects already live in `next.config.mjs`; delete the page files after about 90 days. (The unused components `conversations-view.tsx`, `today-tabs.tsx`, `ui/avatar.tsx`, `ui/badge.tsx` are already gone from the tree.) | Fewer files, one place for redirects. | S | Frontend | None |
| 6 | Leads tab: Find, Settings, Savings calculator and Upgrade proposal sit beside the daily "From your own history" view | Hide Find while web search is off; move the two calculators next to Wear & quotes; keep Pipeline and Accounts. | Four of six tabs are rarely used by six people. | S | Frontend | None |
| 7 | Toolkit tiles (about 17 tools earlier; recount in the tree) | Keep Translate, Read a document, Phone call, Our words. Turn the rest into buttons on the job, order or Orders screens. | Tools belong beside the work. | M | Frontend | None |
| 8 | Stale docs and tests: `AFTER_MEETING.md` items already fixed (3, 6, 8, 14, 18), 8 `xfail` marks, flaky `test_autopilot.py:162` | Close the fixed items; resolve or delete each xfail; fix the weekend flake. | Old lists hide what is really open. | S | senior-swe / copilot-crm | None |

## B. New features worth building (max 8, checked against what exists)

Six of the best ones are **already built in the backend with no screen**. I searched `frontend/src` for each route: no match for `leader/numbers`, `leader/trust`, `/changes`, `status/customer`, `quality/sweep`, `secretary/day`. These are quick wins.

| # | Feature | What changes | Why | Effort | Owner | Needs |
|---|---|---|---|---|---|---|
| 1 | The secretary's day on one card (`GET /secretary/day`) | Today's top card: mail to answer, who owes us, after delivery, quiet quotes, drafts waiting, each row one button. | The secretary should start from one list. The route exists and has no screen. | S | Frontend | None |
| 2 | Customer status by PO (`GET /status/customer`) | A search box (top bar and Today): type the customer's PO, our SO or their name and get one plain line a caller can hear. | The CEO and Karissa asked for it; phone calls are daily. Route built, no screen. | S | Frontend | None |
| 3 | "What changed since I last looked" (`GET /changes`) | A chip on Today with a short list, newest first (no amounts). | Staff return from a day out and need the gist. Route built, no screen. | S | Frontend | None |
| 4 | Sage export batches: history, put-back per file, "imported" tick | The Sage tab lists each file (who, when, how many orders) with Put back and Imported on each; the overview route already returns history. Unmark works by order today; add a batch id. | The secretary's daily Sage work: today a reload loses the "Put them back" chance. | M | senior-swe + Frontend | Batch id on unmark; a migration only if batches are not stored yet |
| 5 | Phone camera for photos and delivery papers | A "Take a photo" button (camera capture) on the job for Gate 2 crate photos, proof of delivery and freight invoices, filed to the shipment (`/follow-ups/logistics/{id}/file` exists). No `capture` input exists in the frontend. | Gate 2 and chasing delivery proof are phone jobs for people away from a desk. | M | Frontend | None (files route exists) |
| 6 | Leader's six numbers and the trust page (`GET /leader/numbers`, `/leader/trust`) | Admin Status tab: six plain numbers with a colour each, and green, amber, red for backup, mail read, monday read, last Sage file, sign-in trouble. | Doug's "how are we doing" and "can we trust what we see". Built, no screen. | S-M | Frontend | None |
| 7 | Vietnamese and Mandarin on the daily screens | `lib/language.ts` covers the menu, phone bar and Today greeting only. Add a small message catalogue for the buttons and chips on Today, Email, Orders and the job page (about 150 strings, short sentences). | The two engineers work in Mandarin and Vietnamese; most buttons are still English. | M | Frontend | Owner decision on which screens first; a native reader to check the text |
| 8 | First-day tour and a data-quality sweep screen | A skippable four-step tour (Today, "+ New", search, Ask) reopened from Help; and a Manager "Tidy up" list from `GET /quality/sweep` (duplicates, stale rows, reviews piled on one engineer). | A non-technical user needs a first-minute map; the sweep route is built, no screen. | S-M | Frontend | None |

## Already covered (do not rebuild)
Unbilled-work queue and cash per job; old quotes (chase, close or keep); proof-of-delivery follow-ups and vendor questions; reorder reminders; masking before AI; quote sheets and the Sage quote layout (CSV off on purpose); company page and timeline; vendor lead-time check-ins; repeat orders and past prices (`seen-before.tsx`); price requests (`ask-vendors.tsx`).

## Notes
- Gemini's polish (4-tab job page, one Money tab on Today, calmer Send, plain labels, 44px targets, Vietnamese and Mandarin menu) is in the tree; the second browser check in `HANDOFF_CLAUDE.md` section 5 is still to do after the next backup-first rebuild.
- Nothing here needs a migration except possibly B4. The owner decisions are in A1, A2, A4 and B7.
