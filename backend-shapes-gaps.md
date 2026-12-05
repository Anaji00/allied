# Backend shapes: gap list batch 2 (items 4, 6 and 7), plus batch 1

All read only. Nothing is written to monday, Sage or the database by these. Staff only (OPERATOR and above).

## Item 4: the app's own columns beside board rows (no new route)
`GET /boards/{board_id}` (the existing board view) now returns two additions.

1. A top-level `app_columns` list: the extra read-only columns the app works out for this kind of board, so a screen can add them next to monday's own columns.
2. The values, inside each row's existing `app` object (the row's `app` is `null` when the row is not linked to anything in the app).

```json
{ "...": "everything as before",
  "app_columns": [ { "key": "last_follow_up_at", "title": "Last follow up" } ],
  "items": [ { "id": "123", "name": "...", "values": {}, "app": { "rfq_id": 4, "last_follow_up_at": "2026-11-16T15:00:00+00:00|null" } } ] }
```
By board kind (`role`):
- **rfqs** (Open RFQs): `last_follow_up_at` (ISO time, or null if nobody has chased it).
- **vendors** (2026 Orders): `po_received_on`, `lead_start_on`, `eta_on` (dates `YYYY-MM-DD` or null), `gate1_on` (the day the shop drawing was approved) and `gate2_on` (the day the completion photos were approved). A gate that is pending, rejected or revoked is null; a manager's override counts as passed. Dates are the business-time-zone day.
- **projects** (Engineering Team Board): `customer`, taken from the job that is linked to that monday item (or that job's quote request). It is `null` when the row has no linked job: nothing is guessed.

Not available (no source in the database or the mirror, so skipped; use monday's own column when it has it): **Scan Date** on Engineering rows. Show monday's own "Scan Date" column value.

## Item 6: open vendor questions
`GET /follow-ups/vendor-asks?limit=100` (limit 1 to 500).
```json
{ "total": 2, "count": 2, "note": "...",
  "items": [ { "vendor_job_id": 12, "vendor": "Zibo Works", "po_number": "8991", "description": "liner plates", "asked_at": "2026-11-27T15:00:00+00:00", "days_waiting": 3,
               "vendor_wrote": "the vendor's words, up to 400 characters", "question": "Which finish do you want on the plates?|null", "question_needs_rewording": false,
               "email_id": "...", "alert_id": 77, "next_step": "Draft a reply with POST /ai/vendor-reply-draft ..." } ] }
```
- One row per vendor order, oldest first. Only questions that nobody has handled yet (the alert is not acknowledged or snoozed) and that the plain-word classifier calls `needs_info`. A vendor reply that gave a date is handled as an order update, not listed here.
- To answer: `POST /ai/vendor-reply-draft {vendor_job_id, kind: "needs_info", question}`. It saves a draft for a person; nothing is sent. If `question` is `null` (`question_needs_rewording` true) the vendor's words held an amount, percentage or order number, so ask the person to write the question in their own words (the draft refuses figures).
- `GET` only; it does not draft by itself.

## Item 7: masking preview
`POST /ai/mask-preview` with `{ "text": "...", "job": "JOB-2026-0001 (optional)" }`. Text up to 20,000 characters (422 over that or blank). `job` also hides that job's customer name, aliases, domain and PO numbers (404 if there is no such job).
```json
{ "masked_text": "Please tell [CUSTOMER_1_a3f9c2d1] that [VENDOR_1_a3f9c2d1] will ship [ORDER_1_a3f9c2d1] ...",
  "placeholders": { "CUSTOMER": 1, "VENDOR": 1, "ORDER": 1, "AMOUNT": 1, "EMAIL": 1, "PHONE": 1 }, "placeholder_total": 6,
  "refused": [], "would_be_sent": true, "note": "..." }
```
- `masked_text` is what a hosted AI would see. The original names, amounts, numbers, emails and phone numbers are never in the response (a test checks this).
- `refused` lists, in plain words, anything that would still be in the text after masking (for example "an amount of money"); when it is not empty, `would_be_sent` is false and nothing would go to the AI.
- The marks inside the placeholders are random per call, so two previews of the same text differ in those characters only.
- Nothing is sent and no AI is called.

## Batch 1 (already reported)
- Orders list and order detail: `packing_slip_note` (null when a slip exists, else a plain reason). Show it instead of "None yet".
- `GET /follow-ups/logistics`: each row has `forwarder_email_note` (null when the forwarder's address is on file). `POST /follow-ups/logistics/{id}/draft` accepts a blank `to` and uses the address on file, or answers 422 with the same plain sentence.
- Already existing: `PUT /quote-sheets/{id}` (edit items, freight, note on a draft sheet; an approved sheet is frozen, a manager reopens it with `POST /{id}/reopen {reason}`); `GET /lookup/repeat-orders?customer=&item=` (earlier orders; vendor prices for managers only).

## Batch 3
- **Vendors screen rows:** `GET /vendors` now has `account_id` on every job row and every vendor scorecard row: the company page id (`vendor:<ref>`, same as `/accounts`), or `null` when the vendor is not on the vendor list (then there is no page to link).
- **Quote sheets:** `GET /quote-sheets/{id}` returns `weight` and `freight_override` for every item (both null for people who may not see cost; `freight_typed` says whether the freight was typed by hand). `PUT /quote-sheets/{id} {items}` keeps whatever you send back, so send the items as received: `weight`, `freight_override` and `freight_note` all survive. A typed `freight_override` needs a `freight_note`. Send `freight_override: null` to clear it. Fields left out of an item are dropped from that item.
- **"Have we made this before?"** (`GET /lookup/repeat-orders`): `past_vendor_prices` (managers only) no longer lists purchase-order lines with no price (blank or zero), such as drafts.
- **Ask vendors for a price** (`POST /vendor-price-requests`): a typed `email` is **never** used for a vendor that is not on the vendor list (the address must be the one on file). The skipped row now says `fix: "add_vendor_contact"` and echoes `typed_email`. Offer "Add this vendor" with that address (`POST /vendor-contacts`), then ask again.

## Spec B: make a customer from a lead
`POST /leads/{lead_id}/make-customer` (OPERATOR and above; viewer 403). Body, all optional: `{ "account_id": "customer:C-100", "sage_customer_id": "BQ123", "owner": "karissa@...", "mark_won": false, "force_new": false, "reason": "" }`.
```json
{ "account": { "id": "customer:BQ123", "name": "Brightside Quarry", "kind": "customer" }, "lead": { "id": 7, "status": "Qualified" }, "created": true, "linked_existing": false, "duplicate_candidates": [] }
```
- **New account:** added to the app's master customer list (the same list the catalogue importer keeps; a new account gets the shop's default terms and sales rep). Its id is `sage_customer_id` when given (typed text, format-checked: 1 to 20 letters, numbers, dots, dashes or underscores, stored only, never sent anywhere), else `LEAD-<lead id>`.
- **The lead's contact** becomes a person on the account (vendor-contacts list), with the lead's source and consent note in the notes. The owner, if given, is saved as the account's owner.
- **Duplicates:** when the company name, a listed spelling (alias or family) or the contact's mail domain (never a public provider or Allied's own) matches an existing customer and neither `account_id` nor `force_new` is given, the answer is **409** with `detail: { "message": "...", "duplicate_candidates": [ { "id", "name", "kind", "matched_by": "name|mail domain|listed spelling" } ] }`. Show the candidates, then call again with `account_id` to link, or `force_new` (manager only, with a written `reason`: 403 otherwise).
- **`account_id`** links the lead to that existing customer (`created: false`, `linked_existing: true`); 404 if it does not exist, 422 if it is not `customer:...`.
- **Idempotent:** a second call for the same lead returns the same account with `created: false`.
- **The lead** is never deleted or archived and its status changes only when `mark_won` is true (to Won). The do-not-contact list is never touched. Nothing is sent and nothing is written to Sage or monday. Every call is audited (`LEAD_MADE_CUSTOMER`).
- Errors are plain sentences: 404 (no such or archived lead), 422 (no company on the lead, bad Sage id, bad owner), 409 (duplicate, or the Sage id is already used).

## Spec A: mail to company (needs migration `v5f6b8d0e2a3`, applied at the next rebuild)
New nullable columns on the mail log (`account_id`, `account_match`, `matched_by`, `matched_at`, `linked_by`) and one new table of rejected matches. Nothing existing is changed or filled in; rows are matched when a mail is logged and by the manager's re-run.

**Rules (by rule only):** `matched` = the sender's mail domain belongs to exactly one account (customer or vendor), is not a public provider (gmail, outlook, yahoo and the rest) and is not Allied's own. `maybe` = the domain is shared by several accounts (up to 3 candidates), or the company name or a listed spelling (alias or family) appears as whole words in the sender's name or the subject. `none` = everything else (all public-provider and Allied senders, no sender). A manual link is never changed by the matcher. A sender the person said is not that company is never suggested for it again.

### `GET /mail` (existing): each row in `mail` now also has
```json
{ "account": { "id": "customer:C-100", "name": "Brightside Quarry" } | null,
  "account_match": "matched" | "maybe" | "none", "matched_by": "domain" | "alias" | "manual" | null,
  "candidates": [ { "id": "customer:C-101", "name": "..." } ] }
```
`candidates` is filled (up to 3) only when `account_match` is `maybe`. New filter: `?account_id=customer:C-100` (only mail linked to that company).

### `POST /mail/{id}/link-account` (operator)
Body `{ "account_id": "customer:C-100", "remember": false }` -> the same `{account, account_match, matched_by, candidates}` view of that mail (now `matched` / `manual`). `remember: true` also adds the sender to that company as a known contact, so its mail is matched automatically from now on; that needs a manager (403 otherwise). 404 for an unknown mail or company; 403 for a viewer.

### `POST /mail/{id}/unlink` (operator)
Body `{ "remember_rejection": false }` -> the view (now `none`). With `remember_rejection: true` the matcher never suggests that company (or, for a maybe, those candidates) for this sender again.

### `POST /mail/relink?dry_run=true` (manager)
`dry_run` defaults to **true**. Response `{ "dry_run": true, "matched": n, "maybe": n, "none": n, "skipped_manual": n, "skipped_internal": n, "would_change": n }`. A dry run changes nothing. Run with `dry_run=false` to apply. Manual links and internal mail are skipped.

### Company timeline
`GET /accounts/{id}/timeline` now also lists mail linked to that company (matched or manual). Mail that is only a maybe appears only with `?include_maybe=true` (shown with the sub-line "maybe this company: a person should confirm").

Never: accounts are never created or merged, a maybe is never filed by itself, public-provider mail is never matched, nothing is sent or changed in the mailbox, nothing is written to monday or Sage.

## Sage Sales Journal file vs Allied's real export (checked against the real header and value shapes; no row of it is copied anywhere)
- The staged Sage **quote** file (`GET /quote-sheets/{id}/sage-quote-csv` and `.csv`, **off by default**, banner "sample company only", export only) already matches the real export: the exact 69 column names, order and capitalisation (now locked by `tests/test_sage_sales_journal_header.py`), CRLF, no BOM, M/D/YY dates with no zero padding, 2-decimal numbers with no thousands separator, line `Amount` negative with `Unit Price` and `Quantity` positive, `Accounts Receivable Amount` = minus the sum of the line amounts on every row, A/R account `<Cash Basis>`, `Quote` = TRUE on every row, per-line distributions (tax line 0 first when the customer has a Sales Tax ID, then 1..n; `Number of Distributions` counts the tax line), the constant FALSE/0 columns, Item ID on every product line.
- **Not matchable from this file:** the **sales order** export (`sage_export_service.export_sales_orders`, an 18-column heading with `SO Number`, `GL Account`) is a Sales ORDER journal. The real file is a Sales Journal (invoices and quotes), whose header has no sales-order document type, so it cannot be the sales-order template. Until a real Sales Order Journal export is supplied the sales-order file stays as it is (also export only).
- **Still needs Karissa:** each customer's Sales Tax ID (EXEMPT, 001, 006 or blank) and a taxed customer's rate; the sales rep ID (KR or DH); the Ship Via values to use; the Item IDs and their G/L and tax types beyond PIPE, FAB-WORK and FREIGHT; whether Allied's Sage accepts a Quote=TRUE row on import, a blank Item ID, unpadded versus padded dates, and a doubled inch mark inside a quoted description (test in Sage's sample company only); and the real Sales Order Journal export.

## Paste a list of people into the staff contacts (manager)
`POST /alerts/contacts/paste` with `{ "text": "Dana Buyer <dana@company.com>\nLee Wong, lee@company.com, +12055550100", "commit": false }`. One person per line: a name and one email address, optionally a `+` phone number. Up to 200 lines.
```json
{ "committed": false, "new": [ { "line": 1, "email": "dana@company.com", "name": "Dana Buyer", "phone": null } ],
  "already_listed": [ { "line": 3, "email": "...", "name": "..." } ], "problems": [ { "line": 4, "problem": "No email address on this line." } ], "message": "..." }
```
A preview unless `commit` is true. A commit adds only people who are not on the list yet (role staff, email alerts, not on the daily summary); anyone already listed is never changed. Nothing is sent, and no login account is made (accounts are still created one at a time by an administrator).

## Vendor addresses: the master vendor list is the only source
- `GET /cache/vendors` and the vendor profiles: every vendor on the master list (the file `master_vendors.csv` in the running app's catalogue folder, re-read whenever it changes) is returned. `name`, `address`, `payment_terms`, `phone`, `contact_email` and `po_special_instructions` come ONLY from that list. `contact_email` is `""` when the list has no email for that vendor (show "No address on file"); there is no remembered or hard-coded address anywhere. A vendor on the list but not in the cache has only those fields. The cache's own `category`, `primary_skus`, `lead_time_days`, `moq`, `freight_terms`, `blind_ship_rules` and `contract_discount_pct` are kept for the vendors it knows.
- Draft recipients: price requests, vendor reply drafts and the vendor-asks drafts read the same list. A typed address is never used for a vendor that is not on it.
- **Purchase orders** (`GET /jobs/{ref}/purchase-orders` rows and the PO detail) now have `master_vendor_email` (the list's address, or null) and `vendor_email_mismatch` (true when the address saved on the PO differs from the list's). On a mismatch the email draft is refused with a plain sentence naming both addresses ("Nothing was queued: correct the purchase order or the vendor list first"); neither is used silently. A PO with no saved address uses the list's.

## `GET /boards`: `last_changed_at`
Each board row has `last_changed_at` (ISO time with zone, or `null` when nothing is stored) and `last_changed_from` (which stored fact it came from: "an item was created", "an item's status changed", "monday sent a change", "a change was staged here"; Jobs: "a job was started or changed"). It is the newest of those facts already stored here; nothing is read from monday. Note: "an item's status changed" counts from the first time the app read that board, so a board first read less than 90 days ago cannot show as untouched for 90 days.

## Admin: bring in staff LOGIN accounts from a list (separate from the alerts paste)
`POST /auth/users/import` with `{ "text": "name,email,role\nDana Buyer,dana@x.com,operator", "commit": false }` (a header row is optional; also accepts `Dana Buyer <dana@x.com>, operator`; tab-separated too; up to 100 rows). A manager or an administrator may call it.
```json
{ "committed": false, "new": [ { "line": 2, "name": "Dana Buyer", "email": "dana@x.com", "role": "OPERATOR" } ], "created": [],
  "refused": [ { "line": 3, "name": "...", "email": "...", "role": "...", "why": "This person already has an account. It is never changed here." } ],
  "warnings": [ "This would leave 3 administrators; the owner expects 2 (Athish and Doug). Check each administrator row." ], "admins_after": 3, "passwords_set": false, "message": "..." }
```
A preview unless `commit` is true; a commit creates only the `new` rows. Roles: VIEWER, OPERATOR, MANAGER, ADMIN. A manager may bring in viewers and operators; managers and administrators need an administrator (refused with a sentence otherwise). An existing person or a repeated address is refused, never changed. **No password is shown or stored in plain text:** each new account gets a random password that is hashed and discarded, so nobody can sign in until an administrator sets a first password (`PATCH /auth/users/{email}`). Nothing is emailed or texted. Both this and the alerts paste read lines with the same name-and-email reader (`staff_paste.parse`) but they stay two routes: the alerts paste only lists who gets told (staff contacts), this one makes login accounts.

## `GET /jobs/{ref}`: `fulfilment_path`
`fulfilment_path`: `"US_OFFICE_PARCEL"` | `"US_MOUNTAIN_MOVERS"` | `"CN_FREIGHT_FORWARDER"` | `null`, and `fulfilment_path_note` (null, or a sentence when the job's shipments use different routes and none is shown). Taken from the pipeline recorded on the shipments of the job's purchase orders (a shipment is named for its vendor PO); null when no shipment has one yet. Hide the forwarder, customs and hand-off steps that do not apply to a known path; show everything when it is null.

## Round 51c shapes (quote sheets, gates, payments)
**Quote-sheet item: `origin_note` (input) and `origin_conflict` (output).** An item may carry `origin_note` (string). Output items from compute gain `origin_conflict` (`string | null`) next to `origin` and `origin_source`. When a typed `origin` differs from the vendor's address country: with no `origin_note` of at least 4 characters the vendor's country is used (`origin_source` = "the vendor's address (the typed origin differed)") and `origin_conflict` says "The origin typed on this item (X) differs from the vendor's address (Y), so the vendor's country is used until a manager writes a reason." With a note, the typed origin is kept and `origin_conflict` reads "... kept because: <note>". Saving a sheet that keeps a differing origin is 403 for non-managers. Show `origin_conflict` as a warning under the item when not null; add an "origin note" field that appears only when the origin differs.

**Pick a price (`pick`)**: the hand-set `price` is read strictly. Junk such as "1,5" or "12 dollars" returns 422 `{"detail": "<plain sentence naming the price>"}`; show the detail as is.

**Gates**: `request` and `override` now run one at a time. A second simultaneous request or a decision made by someone else just before gives 409: "This gate has just been decided by someone else; a decision is final unless a manager revokes it." (already decided: 409 "This gate is already approved/rejected; ..."). A manager who drafted the job cannot override: 403 "Nobody approves a gate on a job they drafted."; override without a written reason: 422 "An override needs a written reason (at least a short sentence)." Show `detail` in a toast; no new fields.

**Payments**: an amount must be plain ASCII digits, at most two decimals, more than zero and at most 100,000,000, otherwise 422 with one of: "The amount must be written with plain digits (0-9).", "... can have at most two decimals (cents).", "... must be more than zero.", "... is too large to be believable." Firing the same tranche twice at once fires it once; the second call gets the normal "already fired" answer.
