# Build list input: what is still worth building (from the monday boards and ALLIED_CONTEXT.md)

*26 Nov 2026. Read-only research input; nothing here changes monday, Sage or data/. Numbers are from the boards as read on 17 Nov 2026 and are Allied's own counts; no customer-identifying detail. Leaves out what is already built: quote pipeline P1 to P5, forwarder handoff, gates, payment tranches, redaction, vendor chase, Sage import. Ranked by money or time saved. Size: S about a few days, M about a week or two, L longer. "Owner data" means Allied must supply something first.*

| # | Build | Why (evidence) | Size | Owner data? |
|---|---|---|---|---|
| 1 | **Unbilled-work queue**: delivered jobs not yet invoiced, oldest first, with vendor-paid status, days since shipped, and a draft of the invoice details for Karissa to approve | 49 jobs "awaiting invoice" (owner confirmed this means not yet billed); about 17 date from POs placed Jan to early June, so 5 to 10 months waiting | M | Yes: what the jobs are worth (Sage invoices) and who bills |
| 2 | **Cash-in vs cash-out per job**: deposit and balance due to the vendor against the plant's terms and expected receipt | Vendors are paid 30/50/20 (China) or 100% (US) while one large plant family is on Net 150 and is about half the order board (132 of 269 items) | M | Yes: customer terms per plant, invoice amounts |
| 3 | **Editable names and vendor directory**: board spellings to company and plant, vendor contact to company, country, payment pattern and usual lead time | Vendor master holds 4 entries but the boards show 15 vendor names and 40+ plants; one vendor contact holds 13 of 31 open jobs (42%); one plant is spelled several ways | S to M | Yes: which names are companies, contacts, US or China |
| 4 | **Old-quote follow-up and outcomes**: list stale quotes by age with chase / won / lost / waiting on budget, reasons required, and a "buys after budget approval in month X" tag | Quote ledger: 52 of 106 quotes "Quote Sent" with no outcome; 20 won of 33 decided (61%); comments show buying waits on capital approval; 5 of 6 open RFQs overdue | M | Yes: the reason list and who chases |
| 5 | **Defect, remake and credit log** as fields on the PO | Notes record wrong parts, remakes, missing hardware, damaged crates and credits ($100s each) in free text, so vendor defect rates cannot be measured | S | No |
| 6 | **Container tracking by bill of lading, plus a receiving log** at the Dallas office (what arrived, condition, photos, re-marking, forward on) | All 17 shipments in the app lack forwarder, container and free-time date, so no port-storage or late alerts can run; free tracking tiers exist; goods often pass through the Dallas office first | M | Yes: sample forwarder emails and bill of lading numbers |
| 7 | **Tariff and HTS watch**: a monthly "has anything changed for the codes we use" list and a broker question list per part | Section 232 was rewritten in April and again in June 2026 and sources disagree on rates; parts mix ceramic, pipe fittings and plate | M | Yes: HTS codes and broker rates |
| 8 | **Repeat-order finder and past-price lookup** from the quote ledger and past POs | Ledger holds 106 priced parts ($371 to $177,011 each); many parts recur (support plates, hammermill screens, ceramic elbows); about 26 vendor POs a month | M | No |
| 9 | **Wear-life and reorder planner per plant**: install date, expected life, next plant outage; suggest reordering one lead time ahead | Research: suppliers win by tying delivery to plant shutdown dates and giving life data; vendor lead times run 20 to 103 days, median real order-to-ship 50 days | L | Yes: installed parts and outage dates per plant |
| 10 | **Read-only data-quality sweep plus engineer workload view**: duplicate PO rows, rows with no ETS, old "fabrication" rows, unowned scans, review queue by person | 2 POs shown twice, 5 old 2025 "fabrication" rows with no ETS, 12 scanned parts waiting, all 5 items in review sit with one person, 371 engineering rows since Apr 2024 | S | No |

**Safe to start without owner data:** 5, 8, 10 (and the read-only half of 1 and 3).

## Questions to unblock these

1. **Karissa:** What are the 49 unbilled jobs worth, who raises each invoice, and what counts as "delivery confirmed" (a customer email, a carrier scan)? *(unblocks 1, 2)*
2. **Karissa:** Which plants are on which payment terms, and can you give a one-page list of vendor names with their company, country and how each is paid? *(unblocks 2, 3)*
3. **Athish:** Which parts do you always inspect or photograph, and for a new vendor or new part what must come back before approval? *(unblocks 5, and the first-article step)*
4. **Doug:** Should the 52 old quotes be chased or closed, what outcomes do you want recorded, and who owns the chase? *(unblocks 4)*
5. **Doug / Athish:** Do plants tell you their shutdown dates, and would a reorder reminder tied to them be welcome or too forward? *(unblocks 9)*
6. **Karissa / broker:** Can we get a few forwarder emails with bill of lading numbers, and the HTS codes and duty rates your broker uses for your top ten parts? *(unblocks 6, 7)*
