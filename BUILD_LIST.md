# Build list (merged from five sessions, 26 Nov 2026)

Sources: CEO walkthrough, allied-scholar (monday boards, 17 Nov counts), researcher, adversary, and the owner's flow map. Nothing here is built yet unless marked. Size S/M/L. "Data" = needs something from Allied first. Rules for all of it: never change real data, temp databases for tests, nothing live until a backup-first rebuild with the owner's OK.

## A. Safety first (no owner data needed)
1. **One outbound guard for anything sent to a vendor or forwarder.** Check subject, body and notes for the customer's name, and every attachment for redaction, in one place instead of path by path; the redaction "Verify" button should require opening the redacted copy. M, no migration. (adversary 1)
2. **Customer quote PDF and email: scrub vendor names, part numbers, origin and cost hints** from item descriptions and notes; strip PDF metadata. S-M. Adversary probe running. (adversary 2)
3. **Duplicate-order guard:** the same customer PO twice gives a 409 naming the existing sales order; import preview tokens are used up once. S-M. (adversary 5)
4. **Drafts:** edits carry a version so a stale edit cannot overwrite; bulk send lists recipients and attachments. S-M, partly done on the screen. (adversary 8)
5. **Input and time caps on every text and PDF route**, plus a linear-time test for each new pattern route. M. (adversary 10)
6. **Complete backups:** second copy (`BACKUP_COPY_DIR`), the JSON side files, `output/` and uploads in the set, a restore drill on a scratch copy. M. Needs the owner to choose the second location. (adversary 6)
7. **Sage export batches:** each export stored on the server with who and when, "put back this batch", never marked sent on a failed download. M, migration. (adversary 4)
8. **Demo tags:** records made by simulate routes tagged, blocked from Sage and monday, "purge demo data" for managers, banner while simulation is on. M, migration. (adversary 7)
9. **Sign-in:** logout revokes the refresh token on the server, idle sign-out for managers. M. (adversary 9)

## B. Secretary time saved (no owner data needed)
1. **Proof-of-delivery filing from email:** a delivery paper from Jane, Mountain Movers or a carrier attaches to the shipment and clears the chase row. M. (researcher 4)
2. **A leader's "How are we doing?" page** with six plain numbers, and a **trust page** (last backup, mail read, monday read, Sage file, sign-in problem) in green, amber, red. M. (CEO 1, 10)
3. **A named "what changed since I last looked"** list. S-M. (CEO 6)
4. **Drafts show the full text, real recipient, and why it was drafted** before Send. S. (CEO 7)
5. **Customer status lookup by the customer's PO number or name,** readable to a caller. M. (CEO 8)
6. **Repeat-order finder and past-price lookup** (about 26 vendor POs a month). M. (scholar 8)
7. **Defect, remake and credit log** as fields instead of notes. S. (scholar 5)
8. **Data-quality sweep and engineer workload view** (rows shown twice, stale rows, 5 reviews on one person). S. (scholar 10)
9. **Secretary's day page** from routes that exist; call note saved on the job. M. (researcher 8)
10. **Wording leftovers** ("1 days late", dates, "ball"), the flaky test tag, 200 instead of 404 for no pipeline. S. (researcher 9, docs/AFTER_MEETING.md)

## C. Needs something from Allied
1. **Fix the Sage export files** (sales order, PO, invoice) to Sage's real templates. M. Data: the owner's real exports; `SALES.CSV` (supplied 26 Nov) is being studied now. (researcher 1)
2. **Vendor PO pack as one draft** (PO + vendor's quote + redacted drawing + shipping instructions) and **"ask vendors for a price"** drafts from the RFQ. M each. Data: the shipping-instructions wording, which vendors are US or non-US. (researcher 2, 3)
3. **Unbilled-work queue** (49 jobs), **cash in vs cash out per job**, **old-quote follow-up** (52 quotes without an outcome). M each. Data: what the jobs are worth, who bills, who owns the quotes. (scholar 1, 2, 4)
4. **Vendor directory and editable names** (vendor master 4 vs 15 board names); **staff accounts and emails** so nudges and alerts reach people. S-M. Data: the people and addresses. (scholar 3, CEO 5, researcher 6)
5. **Tariff rates and HTS codes loaded** with date and source, so "Price a quote" shows a landed cost. M. Data: rates for the top ten parts. (CEO 9, scholar 7)
6. **Container tracking by bill of lading and a receiving log.** M. Data: sample forwarder emails with B/L numbers. (scholar 6)
7. **Staged monday job row when a PO is issued.** M. Data: a test board and its column ids. (researcher 5)
8. **A real job to open end to end** with sale, cost and margin on top. Data: one real job entered or imported. (CEO 3)
9. **Customer-portal invoice prep** (Cupa, SAP, accounts payable). L. Waits until the owner names the customers and formats. (researcher 10)
10. **Wear-life and reorder planner per plant.** L. Data: shutdown dates. (scholar 9)

## D. Later: contacts and company page (from the frontend-research session, needs the owner's OK)
Source: side-session-notes/crm-debloat-integrate-polish.md. Not started; build only after waves 0 to 4 and only when the owner says yes.
1. Company page with one merged timeline: `GET /accounts`, `/accounts/{id}`, `/accounts/{id}/timeline`. M, backend plus screen.
2. Mail rows linked to a company by domain or alias, with a "maybe the same" state a person confirms; never a silent merge. M.
3. `POST /leads/{id}/make-customer`. S.
4. Reorder-due per plant on the company page (ties to B6 and C10). S-M.
5. Contacts down to three tabs (Companies, People, Names to Admin), every company name a link, one record header, menu debloat. Frontend only, but it touches the menu and nav, so it needs the owner's explicit OK first (shell files are protected).

## E. Where AI could help (researcher 28 Nov, code audit 29 Nov; the owner said build what we do not have, except #7)
Audit result: there is NO masking today; every prompt goes to Groq raw (only the mail-reply path cleans numbers). So the first item is the masking layer, built right after the round-38 findings and before wave 2: one mask/unmask at the single provider call point (customer and vendor names, emails, phones, PO/SO/invoice/part numbers, money, percentages, payment terms), and refuse to send if a money pattern or known name survives. Every idea runs in shadow mode first (suggestion logged beside what the person did).
- M0 masking layer: NOT BUILT. Next.
- 1 Job-thread summary (needs / blocked / management decides): PARTLY (translate and summarize_call exist; no thread summarizer). Build.
- 2 Vendor and forwarder reader plus reply draft: PARTLY (reads shipped/photos/unclear with grounded dates; no needs_info or proforma class, no reply drafted from stored dates). Build the rest.
- 3 Repeat-part finder: NOT BUILT. Build (local search first; AI only re-ranks on masked text; never auto-fills a price).
- 4 Voice and typed notes to follow-ups: PARTLY (call summary exists; action items are plain strings). Make them {what, owner, due} staged cards.
- 5 Old-quote and status follow-up drafts: PARTLY, no AI (fixed-template chase; delivery reply only). Add AI wording and a customer status reply. Also fix the bug: chase() marks a quote CHASED when the draft is made, before approval.
- 6 Gate 1 differences in words: NOT BUILT (compare returns regions and numbers). Rule-based sentences first.
- 7 Slip early warning from vendor wording: NOT BUILDING (owner's decision).
- 8 Weekly leader narrative and invoice-vs-PO explanation: NOT BUILT (six counts exist with no AI; findings are rule-written). Build from counts only, no money.
AI must never: set or check prices, tariffs, freight, tax or terms; send or approve anything; see unredacted material or have a dimension accepted without the engineer.

## Decisions only the owner can make
- Leave the freight-variance flag passive or switch it off.
- Per-item freight override (today: weight, then value, then equal).
- Dollar-with-original-currency everywhere (CEO 4) against "everything is USD": which one.
- A currency on New order (small in the model, touches pricing and the Sage export).
- A one-time import of vendor contacts.
- Test-data cleanup (job "allied", RFQs 0014 and 0015, SO-TEST-9901).
- Operators seeing PO prices (they draft POs, so today they do).

## Owner's answers (26 Nov), already applied to the list above
- Who invoices: Karissa handles Sage; Allied invoices customers; vendors invoice Allied (Chinese proforma attached at the deposit step). Nothing to build for "who".
- No new vendors. Before a job moves on: approved CAD drawings and the details in the flow map (photos approval comes after the deposit). No separate new-vendor checklist.
- The 52 old quotes: chase or close is a per-quote CHOICE; build it as two buttons with a recorded outcome, never automatic.
- Plants do not share shutdown dates (planner C10 becomes per-plant only); reorder reminders are welcome.
- No forwarder emails with B/L numbers and no HTS codes or duty rates yet: C5 (tariffs) and C6 (container tracking) are blocked until those are found. The 37.5% non-US tariff already in the quote pipeline stands in meanwhile.

## Questions for Allied (still open)
Karissa: value of the 49 unbilled jobs and what counts as delivery confirmed; plant payment terms list. Doug: which outcomes to record for old quotes. Broker or Karissa: HTS codes and duty rates for the top ten parts, and forwarder emails with B/L numbers when they next arrive.

## Questions for Allied (earlier version, kept for reference)
Karissa: value of the 49 unbilled jobs, who invoices, what counts as delivery confirmed; plant payment terms; a few forwarder emails with B/L numbers. Athish: what must come back before approving a new vendor or part. Doug: chase or close the 52 old quotes, which outcomes to record, who owns it; do plants share shutdown dates. Broker: HTS codes and duty rates for the top ten parts.
