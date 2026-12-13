# After the meeting

Things found in the last walkthroughs that were judged **not worth changing the day before the meeting**. Each is small. None loses or damages data. Nothing here has been started.

| # | What was seen | What to do | Size |
|---|---|---|---|
| 1 | `GET /api/v1/pipelines/shipment/{id}` answers 404 when a shipment has no pipeline yet, so the browser console shows an error on every shipment opened (the screen copes). | Answer 200 with `{"pipeline": null}`; update the screen to read it. A response change, so the frontend moves with it. | small |
| 2 | The New order dialog cannot price an order in CAD or CNY: the order request has no currency (extra fields are ignored). | Add an optional currency to `/orders/dry-run` and `/orders/process`, defaulting from the customer or vendor; show it in the dialog. Touches pricing, so it needs tests with real examples. | medium |
| 3 | Freight list: "Needs attention" equals "All active" (the quiet flag is set on every shipment that has no forwarder). | Check the flag rule: a shipment with no forwarder yet should not count as quiet. | small |
| 6 | Owner is empty on every vendor job, so nobody is named for a late vendor. | Decide who the default owner is (the PO's creator, or the job's owner) and fill it in when a vendor job is made or imported. A decision first, then code. | small |
| 8 | Packing slip shows "None yet" on all 13 orders although Help says each order gets one. | Check whether slips are made at order time or only on request; then fix either the Help text or the step. | small |
| 9 | Supplier records and drafts disagree on the vendor address (Nibrock: record orders@nibrockwear.com, drafts go to dparker@nibrockinc.com; Zibo: record export@zibosupereal.com, drafts go to helen@zbsupereal.com). | The owner says which address is right; then make the draft recipient come from one source (vendor contact first, then the supplier record). Until then every draft waits for a person's OK, so nothing goes out unseen. Cause found: drafts take the email from the vendor master file (`app/data/master_vendors.csv`, for example dparker@nibrockinc.com), while the supplier record shown on the screen comes from the monday board. | decision, then small |
| 10 | People & alerts: "Who gets told" shows settings-file names (SMTP_USERNAME, FEDEX_CLIENT_ID) to leaders. | Send a plain sentence and the setting names in a separate field the screen can fold. | small |
| 11 | Quiet hours text reads "21:00-7:00 America/Chicago". | Say "9 pm to 7 am Central". | small |
| 12 | Audit filter lists raw kinds ("Test resource", "Sage po csv", "Item ball"). | Give each a plain label. | small |
| 13 | Vendor contacts list is empty, only the admin has an account, and nobody is in "Who gets told", so alerts for Doug and Athish cannot be shown. | Data entry by the owner, not code: add the people and the vendor contacts. | owner |
| 14 | Help says each order gets a packing slip right away; the Packing slips tab shows none (same as item 8). | See item 8. | small |
| 15 | `GET /payments/due` rows carry only po_id, vendor and currency, so the "Vendor payments due" list cannot open the job's payment card in one click. | Add `job_id` and the job ref (the schedule already has the job id) to each row. Read-only, small. | small |
| 16 | Autopilot drafts print raw ISO dates ("The ship date we have for it, 2026-11-16") and staff wording ("escalated", "ball") shows where users read. | Write dates as "Nov 16" in the draft titles and bodies, and say "waiting on" instead of "ball" and "escalated" in anything a user reads. Wording only, but it touches many strings and existing tests, so not the day of the meeting. | small |
| 17 | Frontend wants two read-only lists: `GET /payments/schedules` (every active schedule with paid, remaining and the next step, so payments can be shown by vendor) and `GET /compliance/certs-to-chase` (POs whose lines need a certificate and have none on file, with days waiting and when it was last asked). | Build both as read-only routes with tests. New routes, so after the meeting. | medium |
| 18 | Two different dollar totals for the same orders: the Orders footer uses the live rates (about $147,655.59), the Sage tab text uses `sage_export_service.to_usd`, which reads the fixed settings rates (about $151,993.12). | Make `to_usd` use `fx.cad_to_usd()` / `fx.cny_to_usd()` so both agree. Display text only, but it is a money figure, so it needs a test with both currencies. | small |
| 19 | The vendor drawer still prints raw dates ("Overdue: it was due 2026-11-16"), drafts say "a board item", and names appear as "helen" and "Helen" in different places. | Write dates as "Nov 16", say "a monday item" (or the item's name), and capitalise names one way. Wording only. | small |
| 20 | `tests/test_pipeline_end_to_end.py` fails about 1 run in 140: its random tag (5 hex characters) can be all letters (for example `baddd`), and the scanner correctly refuses a PO number with no digit. A test-data flake, not an app bug. | Make the test's tag always include a digit (for example `uuid.uuid4().hex[:4] + '7'`). One line. | trivial |
| 21 | The Sage sales-order export (`sage_export_service.py`) does not match Sage's real Sales Order Journal layout: columns in a different order and under different names, missing the required A/R account, Sales Tax ID and Tax Type, positive amounts (a real export shows negative line amounts), and no item IDs. The quote file was rebuilt against the real Sales Journal export (69 columns, see QUOTE_PIPELINE_PLAN.md "The real Sage layout"). | The sales-order export needs the same treatment from a real Sales Order Journal export (steps in QUOTE_PIPELINE_PLAN.md). Do not change it until Karissa sends one, then confirm in Sage's sample company. | medium |

Done in the last pass (for the record): repeated "Refresh refused" audit lines collapsed (one per person, address and token per 10 minutes, with a count) and every refused renewal carries an `X-Auth-Code` header; the business date is sent as `since_date`; "Last one failed" only shows when no newer backup exists; raw ISO dates in two sentences now read "Nov 16"; the brief says "of yours".

## Frontend fixes already written, waiting for the first build after the meeting

All are in `frontend/src`, pass type-check and lint, and change wording or add a confirm. None is a blocker.

| # | What | Where |
|---|---|---|
| F1 | The audit trail's raw "Token refresh, Access token renewed" row now sits with the other sign-in events (shown only when "Show sign-in security events" is ticked) and reads "A sign-in was renewed in the background." | `components/admin/audit-view.tsx` |
| F2 | The board row menu's "Archive" is now "Archive this row..." in red, and asks first. | `components/boards/board-table.tsx` |
| F3 | The board bar reads "Changes waiting on this board", so it no longer looks like it disagrees with the header's "across all boards". | `components/boards/board-changes.tsx` |

## Backend text, small

| # | What | What to do |
|---|---|---|
| B1 | Who owes us rows read "(1 days late)". | Say "1 day late" when the number is 1 (same for "days left"). |

---

## Owner's flow map: what is built vs not

Read from the code on 2026-11-23, nothing run. **BUILT** = works end to end with a person's OK. **PARTLY** = some of it, the rest is typed by hand. **NOT BUILT** = nothing in the app.

| # | Owner's step | Status | What exists, and where |
|---|---|---|---|
| 1 | RFQ arrives from the customer | **BUILT** | Mail in, RFQ record, owner and due date (`rfqs`, `/extract/rfq-from-email` reads a pasted email into a filled form, `/create/from-text`). |
| 2 | Allied sends the RFQ to the vendor, with drawings or just a description | **PARTLY** | Drawings can be cleaned of the customer's name and checked by a person before a vendor may have them (`redaction.py`, `/job/{id}/drawings`); vendor chase drafts exist (`autopilot.py`). A plain "RFQ to vendor" email with the cleaned drawings attached as one click is not a single route. |
| 3 | Vendor quote with dimensions and weights | **PARTLY** | `/extract/vendor-quote` reads weights, dimensions, total, lead time and terms from a quote (PDF or text), flagged for a person to check. It does not create a "vendor quote" record that later steps use. |
| 4 | Freight quote from the forwarder (Jane, Scarborough) | **PARTLY** | `POST /shipments/freight-rfq-draft` drafts the request to the forwarder from the quote's weights and dimensions, leaving blanks listed, never naming the customer (`landed_cost.freight_rfq_from_po`). The forwarder's reply is read by hand: nothing reads a quoted freight price back into the cost sheet. |
| 5 | Per-ITEM markup sheet for management | **PARTLY** | `landed_cost.compute` works per line for goods and duty, but **markup tiers are applied to the whole sheet's landed total, not per item** (`price = landed_total x (100 + tier)%`). A job with many items gets one set of tiers, not a price per item. |
|   | Constants: Allied tax 1.064%, tariffs 37.5% | **NOT BUILT as defaults** | Duty comes from a tariff table by product category, HS code and country (`/landed-cost/tariffs`), one rate per row, with a stale warning after 30 days. There is **no "Allied tax" setting and no 1.064% anywhere**, and no single default 37.5% tariff. Both would be two settings (`ALLIED_TAX_PERCENT`, `DEFAULT_TARIFF_PERCENT`) used when a product has no table rate. Markup tiers are configurable (`MARKUP_TIERS`, default 20,30,40). |
| 6 | **Customer quote typed into Sage by hand (the big bottleneck)** | **NOT BUILT** | No staged quote export for Sage exists. `sage_export_service` makes only **sales order** and **purchase order** import files. The Allied quote exists only as a scanned document kind (`allied_quote`) the app recognises. A quote built from the cost sheet and exported as a Sage quote import file is the largest missing piece. |
| 7 | Customer PO arrives; packing list (no pricing) and sales order (pricing) | **BUILT** | PO read in, order processed, sales order and priced file for Sage staged (`generate_sales_orders_csv`), blind packing slip with no prices (`packing_slips`, `/orders/{so}/packing-slip`), customer's PO number on every paper. Still typed into Sage by a person from the staged file. |
| 8 | Allied PO to vendor with the vendor's quote, approved drawings and shipping instructions | **PARTLY** | PO PDF follows Allied's own form, vendor email draft attaches the PO PDF and the approved design files (`purchase_orders.email_draft`). The **vendor's quote is not attached** automatically and there is **no shipping-instructions template** (only blind-shipping notes on orders). |
| 9 | Sales Order Information sheet written by hand | **BUILT** | `GET /jobs/{job}/sales-order/sheet.pdf` fills the internal sheet from what the app knows (`coordination/jobs.py`, `order_documents.sales_order_sheet_pdf`). |
| 10 | Job added in monday | **PARTLY** | Boards are read and changes are staged, never pushed while monday is read-only (`MONDAY_READ_ONLY`). Nothing creates the monday job row for real yet. |
| 11 | Vendor invoice or proforma for the deposit, terms | **BUILT** | Payment terms as steps (30/50/20 and others), a step becomes due on its trigger, a person records the payment, the ledger and a remittance draft follow (`payments.py`, `vendor_payments.py`, `/payments/schedules`, `/payments/due`). The proforma is attached by hand. |
| 12 | Lead time tracking; China ships only Thursdays, missing it = a week | **PARTLY** | The vendor watchdog tracks promised dates, slips, 7-day and 3-day warnings and drafts check-ins (`vendors.py`, `autopilot.py`). **There is no Thursday cutoff rule**: the app does not know a weekly sailing day, so it cannot warn that missing this Thursday costs a week. |
| 13 | Photos approval | **BUILT** (corrected) | Gate 2 is the photo approval: vendor measurement photos are approved by a named engineer before crating, pre-ship payment or carrier pickup (`gates.py`, `engineer_gates`, `/jobs/{id}/gates`). The reminder to the vendor to send photos is a recipe (`recipes.py`). What is missing is only the one-click "ask for photos" draft when the deposit is paid. |
| 14 | Jane gets PO number, vendor and packing list; weekly forwarder updates | **PARTLY** | Commercial invoice and packing list PDFs for the forwarder (`/purchase-orders/{id}/commercial-invoice.pdf`, `packing-list.pdf`); the weekly forwarder digest moves shipment dates after a preview (`pipelines.py`). Sending Jane the three things together as one email is not one click. |
| 15 | Karissa chases proof of delivery and freight invoices; inland freight on the SO; SO to invoice | **PARTLY** | Delivery confirmation adds the freight to the sales order, converts it to an invoice payload staged for Sage and flags freight variance (`freight_close.py`). Chasing proof of delivery and the freight invoice is a manual job: no list of "delivered, no POD" and no draft. |
|   | Customers use Cupa, accounts payable or SAP | **NOT BUILT** | No customer-portal support: nothing uploads or formats an invoice for a customer portal. The app only reads a "SAP code" from drawings. |

### The four specific questions

1. **Per-item or per-sheet markup?** Per sheet. Goods value and duty are per line; the markup tiers are applied once to the total.
2. **Are 1.064% and 37.5% configurable defaults?** No. Neither number exists. Duty is a per-category table; there is no flat Allied tax. Adding two defaults is small.
3. **Thursday cutoff in the watchdog?** No. Dates are checked in calendar days; there is no weekly sailing rule.
4. **Customer-portal invoice support?** None.

### Top 5 gaps, ranked by secretary time saved

1. **Customer quote to Sage (step 6).** The named bottleneck. Build the per-item cost sheet into a quote and a staged Sage quote import file, with the two constants as settings. Saves retyping every quote; biggest single time sink.
2. **Per-item markup sheet (step 5)** feeding gap 1: one price per item, management view, with freight and the two constants included.
3. **Proof-of-delivery and freight-invoice chase list (step 15).** "Delivered, no POD" and "freight invoice missing" lists with a draft to Jane or the carrier; Karissa's weekly chase becomes a list she approves.
4. **One-click "send Jane" and "send vendor PO pack" (steps 8 and 14).** PO with the vendor's quote, approved drawings and a shipping-instructions template as one draft; PO number, vendor and packing list to the forwarder as one draft.
5. **Thursday sailing rule (step 12).** Warn before a missed Thursday (one setting for the sailing weekday and a cutoff). (The photo approval step is already built as Gate 2; an earlier version of this list wrongly said it was not.)

Not on the list for now: customer portals (Cupa, SAP). It needs the customer's own formats and logins, so it starts with the owner naming which customer and which portal.

## Quote pipeline screens (frontend, written, waiting for the rebuild that has the routes)

- Quote sheet card on the job page (create from typed or pasted figures, three prices per item, choose, approve, reopen with a reason, Excel, customer quote PDF, draft email to the customer, quote laid out for Sage): `frontend/src/components/jobs/quote-sheet.tsx`.
- "After delivery" list on Who owes us (no proof of delivery, freight invoice missing, ready to add delivery freight, each with a draft to the forwarder): `frontend/src/components/today/after-delivery.tsx`.

- "Hand it to the forwarder" button in the job page's "Where each vendor order stands" strip (draft with PO number, vendor and packing list; blocked until the engineers approve the photos): `frontend/src/components/jobs/order-journey.tsx`.
- The Sage quote import file (`/sage-quote-csv`) is deliberately not shown in the app: it is off by default and risky if the "quote" flag is lost. People get the customer PDF and the paste-ready sheet.
