# CRM bloat and GUI research for allied3

Written 1 Dec 2026 by the frontend-research session. Research only: no app code, shell, nav or layout files were touched, nothing was rebuilt or committed, no real data was read or changed.

## How this was done, and what I could not see
- **Read:** `docs/ALLIED_CONTEXT.md`, `SYSTEM_WALKTHROUGH.md`, `BUILD_LIST.md`, and the current screens in `frontend/src` (contacts, company page, today, chase, boards, secretary tabs, assistant chat, nav).
- **Not done:** I did not open `http://127.0.0.1:3010`. It needs a sign-in and I had no credentials, so every finding about screens comes from the code, not from clicking. Run the checklist at the end on the live app before acting.
- **Facts about Allied used here:** about 6 staff; design-only, outside makers, mostly China; Owens Corning sites are 49% of the 2026 order board (132 of 269 items); 52 old quotes without an outcome; 49 jobs awaiting invoice; the Daily Work Schedule board has 5 items last touched in August and Project Follow Up has 3 items never closed.

## Part 1. What is redundant, duplicated, rarely needed or confusing

Ranked by value for effort. "Hide" means fold behind a link or a filter, not delete.

| # | Where | Problem | Change | Why | Effort |
|---|---|---|---|---|---|
| 1 | Chase page (`app/chase/page.tsx`) | Stacks nine boxes on one page: vendors late, payments due, vendor payments, certs to chase, after delivery, old quotes, vendor asks, reorder reminders, and the chase list. Most are empty on most days. | One list with a type filter ("All, Quotes, Vendors, Money, Delivery, Reorders"), one row shape (who, what, how late, one button), empty types hidden. Keep every rule behind it. | Nobody scrolls nine boxes; six people need one list. | M |
| 2 | Today, My day, Who has the ball, Who owes us | Four pages for "what needs a person". Today also shows two "waiting on you" lists (the inbox view and the day view). | One Today list with chips: Mine, Waiting on others, Money, Mail. Keep the counts. | One question ("what needs me?") should have one place. | M |
| 3 | Secretary tabs (`shell/secretary-tabs.tsx`) | Eight tabs: Start here, Today, Email, Orders and Sage, Freight and shipping, Contacts, Sales, Help. "Start here" is a page of about 20 tiles that repeats the menu and Today. | Make Today the start page, drop "Start here" and move Help to the top bar. Five tabs left. | Fewer choices on day one; the "?" already exists in the top bar. | S |
| 4 | Phone bottom bar (`PHONE_TABS` in `lib/nav.ts`) | The four phone tabs are Secretary, Boards, Toolkit, Admin. Toolkit and Admin are rare; Today, Email and Jobs are daily. | Phone tabs: Today, Jobs, Email, More. Admin and Toolkit go under More. | A thumb should reach the daily work. | S |
| 5 | Menu (`lib/nav.ts`) | More than 20 labels, including Conversations (dropped), Control room, Projects, Shipments, Vendors, Carrier prices and RFQs as separate entries that also exist as tabs. | Seven items: Today, Jobs, Orders and Sage, Email, Contacts, Boards, Admin. Redirect the old addresses. | Two doors to one room. | M (needs the owner's OK: protected file) |
| 6 | Contacts (`contacts-home.tsx`) | Better now (three tabs) but "Freight prices" sits under company kinds, and "Names to tidy" is a data-cleaning tool in a daily screen. | Move Freight prices to Shipping and Names to tidy to Admin; keep Companies (Customers, Vendors, Forwarders) and People. | A price list is not a contact; cleaning is not daily work. | S |
| 7 | Company page (`contacts/company-page.tsx`) | Five separate "Open ..." boxes (jobs, quotes, orders, POs, shipments), plus timeline, people, plants. | One "Open work" list grouped by type, empty groups hidden; timeline shows the last 10 with "Show more". For Owens Corning show plants as sub-accounts (49% of the order board). | Same data, one scan. | S-M |
| 8 | Boards (`boards-view.tsx`) | Every monday board is a chip, including ones nobody uses (Daily Work Schedule, Project Follow Up, finished 2025 Orders). Five view types. | Fold boards with no change in 90 days under "More boards"; keep Table, Columns, Calendar, Late; Timeline behind "...". | The chips should be the boards people use. | S |
| 9 | Leads (Sales > Leads) | A scored pipeline with sequences, search and settings is more than six people with a few big plants need. Cold outreach is not Allied's main growth; reorders and old quotes are. | Default the page to "From your own history" (reorders, lapsed customers, the 52 old quotes). Put Find, scoring weights and sequences behind "Advanced". Stages: Found, Contacted, Replied, Quote sent, Won, Lost. | The value is in repeat business from known plants. | S |
| 10 | Copilot / Ask (`assistant-chat.tsx`, `/chat`, Toolkit tiles) | Three ways in: the floating Ask button, the `/chat` page and Toolkit tiles (Email, Translate, Read a document). | Keep the floating Ask and the top-bar search; make `/chat` and the Toolkit tiles links to it with the task preselected. | One door. | S |
| 11 | Toolkit | About 20 tools; several belong to a record. | Keep four (Translate, Read a document, Phone call, Our words); the rest become buttons on the job, order or Orders page (see the earlier audit). | Tools beside the work, not in a drawer. | M |
| 12 | Job and PO screens | Customs, gates, payment parts, redaction and shipments appear on every job, even a US parcel job. | Show a section only when the job's fulfilment path needs it (customs and forwarder panels for China jobs; none for US parcel). Collapse the rest with a count. | Progressive disclosure: the page shows what applies. | M |
| 13 | Small tools: tags, owner field, "kept in the app only" notes | Extra labels on every record. | Keep Owner (and "Waiting on"); hide Tags until someone asks for them. | Fewer fields means more of them get used. | S |
| 14 | Words | "Vendor", "supplier", "vendor contact" and "freight prices"; "Control room"; "Command hub". | One word each: vendor, Admin, Shipping. | One word per thing. | S |

Do not cut: drafts that wait for a person's OK, the Sage export files with put-back, monday staged changes, quote follow-up (52 old quotes), reorder reminders per plant, the Owens Corning plant grouping.

## Part 2. Best layout and habits for six office staff who live in this daily

| Topic | Recommendation | Where it applies |
|---|---|---|
| Navigation depth | Menu, then a list, then a record: two levels. Tabs at most five per page. Findability matters more than click counts: the "three-click rule" did not hold up in studies (Joshua Porter, 44 users), so test with real staff instead of counting. | Whole app |
| Home | Today is the home: one list of what needs a person, counts as chips, a "Next step" on each row. | Today |
| Defaults | Open on Today. Filter to Mine for staff and Everyone for managers. Sort by needs-me, then due date. Remember each person's last filter. | Today, Jobs, Orders, Email |
| One primary action | One filled button per screen ("Send the email", "Open the job"); everything else is quiet or in a "..." menu. | Every record header |
| Density | Compact table, 13px text, 36px rows on desktop; 44px touch targets on phone; at most three competing buttons per row. Progressive disclosure keeps dense screens usable. | Lists |
| Empty states | Say what to do next ("No quotes waiting. Log one."), and hide empty sections instead of showing "0". | All lists |
| Keyboard | Ctrl+K search and commands, j/k to move, e to mark done, h to snooze, "g" then a letter to jump (g t Today, g c Companies), "?" for the list. Shortcuts must be discoverable in context (tooltips, menus, Help), not only learned. A shortcuts sheet already exists (`shortcuts-sheet.tsx`); show hints on the buttons. | Today, lists |
| Phone | Bottom bar Today, Jobs, Email, More. Cards instead of wide tables. `tel:` and `mailto:` links on every person. A camera button where photos are needed (vendor crate photos for the engineering gate). One-hand reach for the primary button. | Phone |
| Language | Short sentences; labels that survive 40% longer text; Vietnamese and Chinese names for the menu already exist. | Everywhere |
| Trust | Every send is a draft with undo; every money, date or spec change needs a person; AI shows a "check this" tag. | Drafts, quotes, AI |

## Part 3. How small-firm tools solve the same screens (and how sure I am)
- **Job flows through stages:** Jobber presents one job moving through quote, schedule and invoice, with leads tagged so they get answered first. Source: Jobber, https://www.getjobber.com/industries/general-contracting-crm-software/ . Confidence: medium (vendor page).
- **Pipeline plus follow-up reminders as the core, extra features optional:** Nutshell, https://www.nutshell.com/blog/most-important-crm-features-small-businesses . Confidence: medium (vendor blog).
- **Quotes and email threads attached to the account:** Capsule, https://capsulecrm.com/blog/crm-for-machinery-manufacturers-what-it-is-and-how-it-helps-your-team/ . Confidence: medium.
- **Mobile access for people in the field; adoption is a design problem when a CRM asks for extra work with no immediate payoff:** BuildOps and a small-business CRM guide, https://buildops.com/resources/best-crm-for-small-construction-business and Nutshell above. Confidence: medium-low (vendor blogs).
- **Dense interfaces stay usable through progressive disclosure; shortcuts need to be discoverable in context:** UX Collective, https://uxdesign.cc/designing-for-information-density-69775165a18e and https://bootcamp.uxdesign.cc/designing-a-data-heavy-enterprise-application-part-2-9af9f172f0e6 . Confidence: medium.
- **Click counts are a poor proxy for usability:** Lisa Wade Shaw summarising Joshua Porter, https://lisawadeshaw.squarespace.com/blog/2019/3/24/number-of-clicks-usability . Confidence: medium. The NN/g article on the same point came back as a title only, so I did not rely on it.
- **Not sourced:** Pipedrive's design and Material's navigation guidance (3 to 5 destinations on a bottom bar) did not come back in searches. Treat the bottom-bar count as a common rule of thumb, not a checked fact.

## Ranked change list (value for effort)
1. Phone bottom bar to Today, Jobs, Email, More (S, needs the owner's OK to edit `lib/nav.ts`).
2. Chase page to one filterable list (M).
3. Today to one list with chips; fold My day and Who has the ball in (M).
4. Drop "Start here"; Help to the top bar (S, shell file).
5. Company page: one "Open work" list; Owens Corning plants as sub-accounts (S-M).
6. Leads default to history-based suggestions; advanced settings behind a link (S).
7. Menu to seven items (M, shell file, owner's OK).
8. Boards: fold unused boards; Timeline behind "..." (S).
9. Job screens show sections by fulfilment path (M).
10. Move Freight prices to Shipping; Names to tidy to Admin (S).
11. One door for the copilot (S).
12. Toolkit to four tools, the rest become record buttons (M).
13. One word per thing (vendor, Admin, Shipping) (S).
14. Hide Tags; keep Owner and Waiting on (S).
15. Discoverable keyboard hints and "g" jumps (S).

## Checklist to verify on the live app before acting
- Does the Chase page really show nine boxes at once, and how many are empty on a normal day?
- Does Today show two "waiting on you" lists?
- What does the phone bottom bar show for a signed-in operator?
- Which boards had no change in 90 days (ask a manager)?
- Which of the Toolkit tools did staff open in the last month (if usage is logged)?
