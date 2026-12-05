# PEOPLE_DRAFT: proposed Allied staff list (DRAFT, owner to confirm)

**Contains personal details (names, work emails). Do NOT commit this file. Delete it after the import.**

*Built 1 Dec 2026 from my earlier read-only notes: the monday boards as shown in the app (17 Nov 2026), and the app's saved copy of monday's people columns (backup database, opened read-only). I did not list monday account users: the monday connector and a signed-in board view were not available this session, so **monday title, guest and disabled status are unknown for everyone**. No accounts created, no invitations or emails sent.*

## Staff table

| Name | Work email (only as shown in monday; blank if not shown) | monday title | Where seen | Proposed app role | Confidence |
|---|---|---|---|---|---|
| Athish Singh | (blank) | (not shown) | Not in a people column. Quote-ledger board is named for him; "Athish to Follow" status on Engineering; named in owner notes as solutions engineer and gate approver | **admin** | clear (owner says admin) |
| Doug Hamlin | (blank) | (not shown) | Not on any board I read. Owner notes: founder and CEO | **admin** | clear (owner says admin) |
| Karissa Rakestraw | (blank) | (not shown) | Not on any monday board. Named as sales rep in the customer master and as office manager in owner notes | **admin** (secretary; owner decision 4 Dec) | clear |
| Paul Wang | paul.wang@alliedweldingsystems.com | (not shown) | Engineering Team Board, Engineer column (monday people data; 112 milestones in the backup); a note says Paul approved vendor photos | operator | clear |
| Taras Zhurakovskyi | taras.zhurakovskyi@alliedweldingsystems.com | (not shown) | Engineering Team Board, Engineer column (65 milestones) | operator | clear |
| J. Shane Flaherty ("Shane Flaherty" on the board) | j.shane.flaherty@alliedweldingsystems.com | (not shown) | Engineering Team Board, Engineer column (48 milestones); holds all 5 items "Sent for Review" | operator | clear |
| Quan Tran | quan.tran@alliedweldingsystems.com | (not shown) | Engineering Team Board, Engineer column (45); Daily Work Schedule comment "Quan needs to update" | operator | clear |
| Allen Steeves | allensteeves@alliedweldingsystems.com | (not shown) | Engineering Team Board, Engineer column (42) | operator | clear |
| Erin Smith | erin.smith@alliedweldingsystems.com | (not shown) | Engineering Team Board, Engineer column (38) | operator | clear |
| Shawn Bettencourt | shawn.bettencourt@alliedweldingsystems.com | (not shown) | Engineering Team Board, Engineer column (14) | operator | clear |

Emails come from the app's copy of monday's Person column data (backup of 17 Nov), not from a monday account listing.

## Not staff, or unresolved

- **Jane:** the only trace is a status label `SEND TO JANE` on the 2025 and 2026 Orders boards. No row uses it and no board shows a person named Jane. The coordinator says Jane is a forwarder contact, so she is **not staff** and not in the import. Nothing in my notes confirms who she is.
- **Two engineers who work in Mandarin and Vietnamese:** they are among the seven engineers above, but **monday does not say which two**. The owner or the engineers must say; do not guess. The app's language setting should be set per person by them.
- **Names in notes, not identifiable as staff:** "Michael" (a vendor contact quoted in a 2026 Orders note), "Ben" (a task "Email Ben" on Daily Work Schedule). Left out.
- **"Eli" in the repo's walkthrough** is a demo name; ignore.
- **Vendor and customer first names** on the boards (HELEN, BURT, GRACE, NANCY, DUKE, etc.) are vendor contacts, not staff. See vendor_contacts_proposed.csv.
- Other columns: Open RFQs, 2025 Orders, 2026 Orders and Daily Work Schedule have **no people/owner column**, so they show no staff names except in notes.
- Engineering board "Engineer" holds one or two people per row (a drafter and a checker); there is no separate reviewer column.

## CSV for the Admin import (name,email,role)

Blank emails are kept blank. Do not guess them.

```csv
name,email,role
Athish Singh,alessionaji1+athish@gmail.com,admin
Doug Hamlin,alessionaji1+doug@gmail.com,admin
Karissa Rakestraw,,admin
Paul Wang,paul.wang@alliedweldingsystems.com,operator
Taras Zhurakovskyi,taras.zhurakovskyi@alliedweldingsystems.com,operator
J. Shane Flaherty,j.shane.flaherty@alliedweldingsystems.com,operator
Quan Tran,quan.tran@alliedweldingsystems.com,operator
Allen Steeves,allensteeves@alliedweldingsystems.com,operator
Erin Smith,erin.smith@alliedweldingsystems.com,operator
Shawn Bettencourt,shawn.bettencourt@alliedweldingsystems.com,operator
```

Notes for the import: Karissa is a secretary and the owner made her an administrator (4 Dec): that is three administrators, so the import warns; admin sees all money and can approve overrides, set passwords and add accounts. Athish and Doug need emails before they can sign in. No one else is proposed as manager, because monday does not say anyone is.
