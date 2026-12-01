# Backend shapes: company pages (`/api/v1/accounts`)

Read only. Staff only (OPERATOR and above; a VIEWER gets 403, no token gets 401). Costs, margins and prices (`amount`, `total`, `margin_pct`) are **null unless the caller is a MANAGER or ADMIN**; `can_see_money` on the detail says which you got. Nothing here writes, sends or changes anything.

A company id is `kind:ref`:
- `customer:<ref>` is the customer id from the master list (the same `ref` as `GET /contacts?kind=customer`).
- `vendor:<ref>` is the vendor id from the master list.
- `carrier:<slug>` is a forwarder or carrier, as a lowercase slug of its name, for example `carrier:pacific-bridge`.
Always take the `id` from the list response; do not build it by hand. An unknown id, an id with no colon, or an unknown kind returns 404 with a plain sentence.

The company is matched to jobs, quotes, orders and mail by the same company lookup the rest of the app uses (listed spellings and families first, then the normalised name). There is no second matcher.

## `account_id` on `/contacts` rows
Every row of `GET /contacts?kind=customer|vendor|carrier` now has `account_id`: the same `kind:ref` id as `/accounts` (`customer:C-100`, `vendor:V-1`, `carrier:pacific-bridge`), or `null` when the row has no reference to build one from. Open the company page with `GET /accounts/{account_id}`; do not match by name.

## GET /accounts?kind=&q=&limit=200
`kind` is `customer`, `vendor` or `carrier` (blank = all three; anything else is 422). `q` filters by name, email, phone or contact. `limit` 1 to 1000.

```json
{ "total": 12, "count": 12,
  "items": [ { "id": "customer:C-100", "kind": "customer", "name": "Owens Corning Edmonton", "email": "buyer@oc.com|null", "phone": "555-0100|null", "contact": "Dana Buyer|null",
               "open_orders": 2, "open_jobs": 1, "open_quotes": 3, "last_order_at": "2026-11-20T15:00:00+00:00|null", "link": "/accounts/customer:C-100" } ] }
```
`open_jobs` and `open_quotes` are counted for customers only (0 for vendors and carriers). Sorted by name.

## GET /accounts/{id}
```json
{ "id": "customer:C-100", "kind": "customer", "name": "...", "email": "...|null", "phone": "...|null", "last_order_at": "...|null", "open_orders": 2, "can_see_money": false,
  "people": [ { "name": "Dana Buyer|null", "email": "dana@...|null", "phone": "...|null", "purpose": "quotes|shipping|invoices|null", "sources": ["master list", "vendor contacts", "quote request", "quote contact", "shipping contact"] } ],
  "open_jobs": [ { "ref": "JOB-2026-0001", "title": "...", "sales_order_number": "70123|null", "created_at": "...", "amount": "5000.00|null", "link": "/jobs/JOB-2026-0001" } ],
  "open_quotes": [ { "number": "RFQ-...", "subject": "...", "status": "QUOTE_SENT", "received_at": "...", "quoted_at": "...|null", "quote_number": "Q-1|null", "amount": "1234.50|null", "owner": "email|null", "link": "/rfqs/RFQ-..." } ],
  "open_orders_list": [ { "sales_order_number": "70123", "customer_po_number": "PO-9", "status": "PROCESSING", "created_at": "...", "amount": "5000.00|null", "margin_pct": "40.0|null", "link": "/orders/70123" } ],
  "open_purchase_orders": [],
  "open_shipments": [ { "id": 7, "reference": "PO 1234", "container_no": "...|null", "status": "BOOKED", "forwarder": "...|null", "eta": "2026-12-01|null", "link": "/shipments" } ],
  "plants": [ { "plant": "North Plant", "equipment": 4, "due_soon": 1, "soonest_days": 10 } ] }
```
- **Customer:** `people`, `open_jobs`, `open_quotes`, `open_orders_list`, `open_shipments` (shipments named for a vendor PO on the customer's jobs) and `plants` are filled. `plants` come from the equipment register (the same one the reorder reminders read); `due_soon` counts parts due within 45 days or already past; `soonest_days` can be negative or null; `plants` is `[]` when there is no register.
- **Vendor:** `people`, `open_purchase_orders` (`[{po_number, status, job_ref, sent_at, total|null, link}]`, only open POs), `open_jobs` (their open vendor jobs: `{ref, title, po_number, status, promised_on, eta_on, link}`) and `open_quotes` (quote requests asked of this vendor, `amount` always null) are filled. `plants` is `[]`.
- **Carrier:** `people` and `open_shipments` (shipments not yet delivered, where the company is the forwarder or carrier).
- Empty lists are always `[]`, never missing.

## GET /accounts/{id}/timeline?limit=50&kinds=
`limit` 1 to 200. `kinds` is an optional comma list: `email,job,quote,order,shipment,note,call,reorder`.
```json
{ "id": "customer:C-100", "name": "...", "total": 31, "count": 31, "note": "...",
  "events": [ { "at": "2026-11-30T03:57:00+00:00|null", "kind": "email|job|quote|order|shipment|note|call|reorder", "title": "Quote Q-1 sent", "sub": "short text", "ref": "RFQ-...|null",
                "link": "/rfqs/RFQ-...|null", "amount": "1234.50|null", "upcoming": false } ] }
```
- Newest first. `reorder` events have `at: null` and `upcoming: true`: they sit at the top ("2 part(s) due for replacement at North Plant", with the soonest days in `sub`). A vendor's promised ship dates are also `upcoming` when in the future.
- What each kind is: `email` = mail in or out whose sender or recipient is exactly one of the company's known addresses (the people listed on the page; Allied's own staff addresses are never counted as the company's). A different address at the same domain is not assumed to be the company, so add the person as a contact to see their mail; `job` = job started or closed (vendor: promised ship dates); `quote` = request received, quote sent, closed; `order` = customer order, or a vendor purchase order; `shipment`; `note` = comments on the company's quotes, orders, vendor jobs or shipments; `call` = call summaries whose title or reference names the company.
- `amount` is the quote or order value, managers only.

## Not included (say so if you need it)
- No write routes: editing a company stays on `PATCH /records/{customer|vendor}/{ref}` and the vendor-contacts routes.
- No migration was needed. A customer's plants are only as good as the equipment register; there is no separate plants table.
