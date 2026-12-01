# Plan: the per-item quote, from vendor quote to a staged Sage quote

Written 2026-11-23 from the owner's own flow map and answers (see AFTER_MEETING.md, "Owner's flow map"). **A plan only: nothing here is built.** Sage stays export-only: the app stages files, a person imports them. Nothing is sent without a person's OK.

## What the owner said (the rules this follows)

- Allied designs the part; vendors manufacture; about 30% of vendors are American.
- **Tariff:** per part cost, 37.5%, **only for non-US vendors** (none for American vendors). It can change, rarely.
- **Allied tax:** the subtotal is multiplied by **1.064** (adds 6.4%), as on the owner's own handwritten cost sheet (1,441.25 becomes 1,533.49). The owner confirmed this on 2026-11-26; the earlier note "1.064%" meant the multiplier. Can change, rarely.
- **Markup:** three multipliers, **1.8, 2.0, 2.5**, what Allied charges the customer. Athish and Doug choose. Per ITEM, a job has many items.
- **Everything is USD.** No currency conversion.
- **Freight:** Jane's China-to-port freight is part of total cost. **Destination inland freight is not in the quote**: it is added at invoicing, mentioned to the customer beforehand.
- Do **not** build freight-variance flagging. Build better tracking and follow-ups instead.
- Everything arrives by email (vendors, Jane, Mountain Movers).
- Supplier prices and markup stay local: the quote pipeline reads documents with rules only, no AI.

## The formula (per item)

```
part cost        = quantity x vendor unit cost
tariff           = part cost x 37.5%   (non-US vendor), else 0
freight share    = Jane's freight x this item's share (by weight; by value if a weight is missing)
subtotal         = part cost + tariff + freight share
Allied tax       = subtotal x 6.4%   (the subtotal is multiplied by 1.064)
TOTAL COST       = subtotal + Allied tax
options          = TOTAL COST x 1.8,  x 2.0,  x 2.5
```

Worked example: $1,000 part, China, $200 freight: tariff $375, subtotal $1,575, tax $100.80, **total cost $1,675.80**, options **$3,016.44 / $3,351.60 / $4,189.50**. The owner's own sheet (35% tariff then, subtotal $1,441.25 becomes $1,533.49, x1.8 = $2,760.28, x2 = $3,066.98) is reproduced to the cent by a test. Money is Decimal, rounded half up to the cent per item; the sheet total is the sum of the rounded items, so it always adds up. A missing figure (unknown tariff origin, no freight yet) is **shown as unknown and the option is marked not firm**, never treated as zero.

## What already exists and is reused

| Piece | Where |
|---|---|
| Landed-cost sheet, per-line JSON, picked tier, audit, xlsx | `landed_cost.py`, table `landed_cost_sheets`, `/landed-cost/sheets*` |
| Weights and dimensions read from a vendor quote | `landed_cost.parse_cargo`, `/extract/vendor-quote` |
| Freight request draft to Jane, no customer named | `POST /shipments/freight-rfq-draft` |
| RFQ items (description, quantity, revision) | RFQ record, `/extract/rfq-from-email` |
| Vendor country | vendor master address ends "USA" or "China" (`app/data/master_vendors.csv`); no country field |
| Sage 50 sales-order import shape to copy | `sage_export_service.export_sales_orders` |
| PDF letterhead and styles | `order_documents.py` |
| Approver list pattern | `ENGINEER_APPROVERS`, `gates.py` |
| Mountain Movers email reader, forwarder digest | `pipelines.py` |

## What is new, in phases

**Phase 0: inputs only Allied can give (blocks Phase 4, not 1 to 3).**
A sample quote exported from, or imported into, Sage 50 (to learn whether Sage 50 can import a quote at all and its columns); one finished Excel cost sheet; one real reply from Jane with her freight price; the list of vendors with US or non-US; Athish's and Doug's work emails.

**Phase 1: the rules as settings and pure functions. Size: small.**
- Settings: `ALLIED_TAX_PERCENT=1.064`, `NON_US_TARIFF_PERCENT=37.5`, `MARKUP_MULTIPLIERS=1.8,2.0,2.5`, `QUOTE_APPROVERS` (emails).
- Vendor origin: read from the master vendor's address ("USA" is US), with a per-vendor override; an unknown origin gives an unknown tariff, never zero.
- A new `quote_sheet.py`: the formula above, freight split, all Decimal. Heavy tests (rounding, US vs China, missing freight, missing weight, many items summing to the cent).

**Phase 2: reading the inputs with rules. Size: medium (the messiest part).**
- Vendor quote lines: extend the quote reader to read each item's quantity and unit price where printed (today it reads only the total). Every figure is flagged "needs a person to confirm", as with scans.
- Jane's reply: read the freight amount (USD) from her email; flagged for confirmation.
- Pre-fill the sheet from the RFQ's items; a person matches vendor lines to RFQ items by drag or choice.
- If a document cannot be read, the sheet is typed by hand, which is no worse than today.

**Phase 3: the sheet and its approval. Size: medium.**
- Routes (new): create from an RFQ or job, edit lines, preview the freight split, approve, download Excel with the three option columns.
- Per-item pick by Athish or Doug (`QUOTE_APPROVERS`, plus admin); every pick audited; the sheet locks once approved; a change after approval needs a manager's written reason.
- **Who sees it:** cost, tariff, freight and multipliers are visible to approvers, managers and admins only; everyone else gets nothing (null), like order margin today.
- Storage: **reuse `landed_cost_sheets`** (per-line JSON holds the item cost, tariff, freight share, options and the pick; approval lives in the line JSON). **No migration is needed for this phase.** If that proves too cramped, one small migration with nullable columns, rehearsed on a copy first.

**Phase 4: the customer quote and the Sage file. Size: medium, depends on Phase 0.**
- Allied quote PDF: per item, the picked price, quantity and total; the line "Destination inland freight will be added at invoicing and confirmed with you first"; validity and terms; **no vendor, no cost, no multiplier**.
- A draft email to the customer with the PDF; a person sends.
- The **staged Sage quote file** (CSV in the output folder, same care as the sales-order export: preview, then mark exported). If Sage 50 cannot import a quote, the fallback is a paste-ready sheet in the same order as Sage's quote screen: still removes the retyping.
- Quote number and the quote's status feed the existing job stage ("customer quoted").

**Phase 5: tracking and follow-ups (the owner's priority over variance flags). Size: medium.**
- Jane: a "no freight update for N days" nudge on top of the weekly digest.
- Karissa: a **delivered, no proof of delivery** list and a **freight invoice missing** list, each with a draft; when both are on file, one prompt to add the destination inland freight and prepare the invoice (the staging already exists in `freight_close.py`).
- **Thursday rule:** a setting for the sailing weekday and a cutoff; warn before a missed Thursday from the vendor's ready date.
- A draft "please send photos" when the deposit is paid (Gate 2 already approves them).

**Later:** the vendor PO pack as one draft (PO, vendor quote, redacted drawing, shipping-instructions template); monday job staging once a test board is agreed; customer portals (Cupa, SAP) once the owner names which customers and their formats.

## Order of work

1 -> 2 -> 3 can ship without a migration and without waiting for Sage. 4 needs the Sage sample. 5 is independent and can run beside 2 and 3. A first useful release is **1 + 3 with typed costs**: management gets the per-item three-option sheet in minutes, even before any reading is automated.

## Risks and how they are handled

- **Sage 50 may not import quotes.** Decided in Phase 0 before any Sage file work; the paste-ready fallback exists.
- **Vendor quote layouts vary.** Reading is always a suggestion a person confirms; typed entry always works.
- **A wrong origin means a wrong tariff.** Origin comes from the master address plus an override, and an unknown origin is shown as unknown, not zero.
- **Money rounding.** Per-item rounding, totals summed from rounded items, tested.
- **Leaking cost or multipliers.** Role-gated server-side (null, not hidden by the screen), and kept off the customer PDF by test.
- **Real data.** All tests use temporary databases; nothing is written to Sage or monday.

## Questions still open (none block Phase 1)

1. Is the tax base exactly subtotal x 1.01064 (my reading of "added to total cost")? One real finished sheet would confirm.
2. Freight split by weight (default), by value, or per item typed by hand?
3. Do Athish and Doug both approve every item, or either one?
4. Quote number format and validity period on the customer quote?


---

## Status (2026-11-23)

Phases 1 to 5 are built and tested in code (quote formula and settings, readers, quote sheets with picks and approval, customer quote PDF and email draft, Karissa's follow-up list, the Thursday sailing rule). Nothing is live until the next rebuild. What changed from the plan above:
- The quote sheet is stored in the existing `landed_cost_sheets` table: **no migration**.
- Rounding is per item: total cost is rounded to the cent first, then each option is the rounded total cost times the multiplier. The worked example above gives $2,865.17 / $3,183.52 / $3,979.40.
- A US vendor means "the vendor master's address ends in USA". An item can override it.
- Jane's no-update nudge already existed (the quiet-shipment flag), so no new nudge was built.
- Freight-variance flagging (built earlier in `freight_close.py`) is **not** used by the quote pipeline, and no new variance flag was added, as the owner asked.

## What Sage 50 research found (summary of sage50-research.md)

1. **Sage 50 US has no "Quotes" import template.** Quotes import through the **Sales Journal** template with the `Quote` field set to TRUE, plus `Quote #` and `Quote Good Thru Date`. Sage's own help says that if the quote field is left out, the row is imported as a **regular transaction**, which means a real invoice. Whether Sage 50 2024 or 2025 files a TRUE row in the Quotes list is **unconfirmed** until tried in Sage's sample company.
2. Imports create new transactions only. Customers, vendors and items must already exist in Sage.
3. The file's columns must match the template's fields in number and order (set on the Fields tab), so the safe way to get the right layout is a real export from Karissa's own Sage (below).
4. The existing sales-order export (`sage_export_service.py`) has its columns in a different order from Sage's template and lacks required fields (A/R Account, Sales Tax ID, Tax Type); the amount sign is also unconfirmed. See AFTER_MEETING.md, item 21.

## Safety rule for the Sage quote file

The app must **never** produce a file that could post as an invoice by accident.
- **Default output:** the quote PDF and a **paste-ready sheet** in the order of Sage's Quotes screen (Item, Description, Quantity, Unit price, Amount). Nothing to import, nothing that can post.
- **The CSV import variant** exists only behind the setting `SAGE_QUOTE_CSV_ENABLED`, which is **off** by default. When on, the file is built from a template file whose header row the owner replaces with Karissa's real export header; the `Quote` column is hard-coded TRUE (a test fails if it is ever missing or FALSE); the first line of the download and the response say "TEST IN SAGE'S SAMPLE COMPANY ONLY".
- If a header row has no Quote column, the app refuses to produce the CSV.

## How Karissa exports a sample from Sage 50 (plain words)

The owner or Karissa needs to send one real exported file so the layout can be copied exactly. Nothing is changed in Sage by exporting.
1. In Sage 50, open the **File** menu and choose **Select Import/Export**.
2. In the list on the left, choose the program area (for example **Accounts Receivable**), then the template you want (for example **Sales Journal** or **Sales Order Journal**).
3. Click **Export** on the toolbar.
4. On the **Filter** tab, choose a date range if it offers one (for journals): a few days is enough.
5. On the **Fields** tab, leave the fields as they are (do not untick any). The order of these fields is the order the file will have.
6. On the **Options** tab, tick **Include Headings**, then use the arrow button to choose a file name and a folder (for example the Desktop).
7. Click **OK**. Sage writes the file.
8. Send that file (open it in Notepad, not Excel, to check the top line is the column names). Quotes: if there is an existing quote in the company, a quote exported this way is the best sample. If the Sales Journal does not list any quote, say so.
Important: never import a test file into the real company. Try imports in Sage's sample company, or on a copy of the company.
If the list on step 2 has no template for what you need, tell us what the list shows. The in-app help can reuse these steps.

## Open questions after the research

1. What is the first line (header row) of a real Sales Journal export from Karissa's Sage? That becomes the template file (`app/data/sage_templates/sales_journal_quote.csv`), replacing the placeholder.
2. Does Karissa's Sage list a quote exported with the Quote field TRUE? (Sample company test.)
3. Are amounts positive or negative in an exported sales order line? (The sample in `scripts/sage_samples/journal` shows negative amounts for sales order lines.)


## Corrections (2026-11-26)
- **Allied tax is x1.064 (6.4%), not 1.064%.** The handwritten cost sheet in the sample PDF shows it, and the owner confirmed. Setting `ALLIED_TAX_PERCENT` is now `6.4`. Tariff stays 37.5% and the markups stay 1.8 / 2.0 / 2.5 (the sheet used 35% and 2.2, older numbers).


## The real Sage layout (from a real Sales Journal export, 2026-11-26)

The owner supplied a real export of Allied's Sage. Findings (full detail in the shared notes, `sage-sales-csv-findings.md`; no customer rows are copied into the repository):
- The export holds quotes and invoices in one file. A quote is a row group with `Quote` TRUE, `Quote #` equal to `Invoice/CM #` (format `MMDDYYYY-n`, revisions `-R1`), and `Quote Good Thru Date` = date + 30 days.
- The header is **69 columns** (now the shipped template, `app/data/sage_templates/sales_journal_quote.csv`; the owner's own file at `data/sage_templates/` overrides it).
- Line `Amount` is **negative**, `Unit Price` and `Quantity` positive, and `Accounts Receivable Amount` is the positive total (minus the sum of the lines). The A/R account is the text `<Cash Basis>`.
- Every product line has a Sage **item ID** with its G/L account and tax type (PIPE 30000/1, FAB-WORK 30100/2, FREIGHT 40300/1). A customer with an exempt Sales Tax ID gets Sage's first line "NON TAXABLE SALES" (distribution 0, G/L 70000).
- Sage does not double a quote mark inside a description, so a standard reader mis-splits some of Sage's own rows.

What the app does now with the staged file (still **off by default**, `SAGE_QUOTE_CSV_ENABLED`, and for Sage's sample company only): writes that layout exactly (negative amounts, the A/R total, `<Cash Basis>`, the Quote column hard-coded TRUE, item IDs required and looked up in `SAGE_ITEM_MAP`, the NON TAXABLE SALES line for an exempt Sales Tax ID, Date Due from the terms, M/D/YY dates, CRLF line endings), refuses an item with no known Sage item ID, and refuses a taxed customer (a person makes that quote in Sage). Descriptions are made safe: inch marks become "in", other quote marks go, line breaks become spaces. A built-in check (and a test) fails if the Quote flag is ever not TRUE, the A/R total is not minus the lines, or the distribution count is wrong. Still unconfirmed: whether Sage's import accepts a Quote=TRUE row; test in the sample company first.

Quote numbers are now Sage's format `MMDDYYYY-n` (n = that day's order of quote sheets), on the PDF, the email, the paste-ready sheet and the file.

An approver can set a **final price by hand** for an item, with a note (the owner's own sheet shows one), within three times the chosen option; it is audited and used on the quote and the file.
