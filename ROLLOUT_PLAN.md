# Rollout plan: the first two weeks with the six real staff

Written 5 Dec 2026 by the frontend-research session. Research and planning only: no code or data changed, nothing committed. No names, emails or phone numbers are in this file (roles only).
Built from `ROADMAP_NEXT.md`, `ROADMAP_RUN2.md`, `SYSTEM_WALKTHROUGH.md`, `docs/ALLIED_CONTEXT.md`, `docs/MEETING_QA.md`, `BUILD_LIST.md` and the settings in `app/config.py`.
Rules for the whole rollout: monday stays read-only (`MONDAY_READ_ONLY`), Sage stays export-only, every outward email is a draft a person approves, nothing is tested on the real database by an agent.

## 1. What must be loaded before day one

| Data | Where it comes from | How it gets in | Who | Owner decision |
|---|---|---|---|---|
| Staff accounts (6) | The owner's list: name, work email, role | Admin > People & alerts > "Bring in people from a list" (route `/auth/users/import`); everyone changes the first password at first sign-in | Admin | Each person's role (viewer, operator, manager, admin); at least two admins |
| Who approves the engineering checks (Gate 1 and Gate 2) | One setting, `ENGINEER_APPROVERS`; the owner has said one named engineer | Set once, listed in Admin > People & alerts | Admin | Who, and who takes over when they are away |
| Engineer list (who owns which drawing) | monday's people column on the Engineering board, read by the app | Automatic once monday is connected read-only | Admin | None |
| Customers, vendors, parts | Sage exports | Orders & Sage > Sage tab > "Bring in from Sage": the app previews ("N new, N changed, N skipped"), a manager presses Save; also "Update lists" for the master lists | Secretary prepares, manager saves | Which Sage reports to export; **vendor addresses: the master list is the only source** (decided) |
| Vendors that will not start without a deposit | The owner's knowledge | A vendor field (backend ask open); until it is built, a note on the vendor | Manager | Which vendors (start with the Chinese suppliers) |
| How each customer wants its invoice (email, portal, SAP) | The secretary's knowledge | A per-customer field (backend ask open); until then a note on the company page | Secretary | The list of customers and what each uses |
| Open jobs and orders | monday boards (read) and Sage open orders (read-only mirrors that flag duplicates) | Do NOT bulk-create. Bring in only the 5 to 10 jobs still in flight, by "Open the job" from their quote request; new work starts in the app | Secretary and manager | Which in-flight jobs to bring in |
| Number floors | The last PO and SO numbers in Sage | `PO_NUMBER_FLOOR` and `SO_NUMBER_FLOOR` set above them (both 0 today) | Admin with the person who keeps Sage | The numbers |
| Limits and senders | The owner | `PO_APPROVAL_LIMIT` (dollars), `NUDGE_SENDERS`, `LEADERSHIP_EMAILS` | Admin | The amounts and who |
| Shared mailbox | The company's mail provider | Mailbox settings; `EMAIL_SEND_ENABLED` stays OFF until the first approved draft is sent on purpose | Admin | Which provider each person uses (earlier notes disagree) |
| AI | Groq free tier | Masking is on; turn on Zero Data Retention in Groq's console | Admin | Accept the remaining risk or turn AI off (`AI_LOCAL_ONLY` means AI off) |
| Backups | The office computer | `BACKUP_COPY_DIR` on another disk or share; one restore drill before day one | Admin | Where the second copy lives; who restores |
| Production mode | The install | `APP_ENV=production` with a real admin password (the app refuses to start otherwise) | Admin | None |
| Clean-up | Test records from demos (test jobs, test orders) | Remove them from the live copy by hand, never by script on real data | Admin | Yes: which records |

## 2. Twenty-minute training scripts (only what is built)

**Engineer (20 min)**
1. 0-3: Sign in, Today, the first-day checklist. "Today is your list."
2. 3-8: Open a job > Engineering and Files: files, comments, @mention a colleague, read a comment in your own language.
3. 8-12: Compare drawings: upload two versions, read the plain-words differences.
4. 12-16: If you are the approver: the Gate 1 and Gate 2 screens, approve or send back with a reason; Gate 2 photos on your phone with the camera button.
5. 16-20: Phone: bottom bar, Search, Help. "If a button does not make sense, tap the question mark."

**Secretary (20 min)**
1. 0-3: Today and the day card: mail to answer, who owes us, after delivery, old quotes.
2. 3-8: Email: "Needs a reply", "Draft a reply", edit, "Waiting for your OK", send (second click, 10 seconds to undo).
3. 8-12: Orders & Sage: the list, "Where is my order?" search by the customer's PO, the Sage tab: preview, "Download and mark as sent to Sage", "Put back".
4. 12-16: Old quotes: Chase, Close, Keep; reorder reminders; delivery papers.
5. 16-20: The quote sheet: read a vendor quote, three prices, customer quote draft.

**Manager or admin (20 min)**
1. 0-4: Approvals: the design before a PO, then the PO; the dollar limit and who can approve above it.
2. 4-9: Boards: staged changes ("N waiting"), read the diff, why nothing goes to monday yet.
3. 9-13: People and alerts, notifications per person, automations Off / Ask me first / Automatic with the preview.
4. 13-17: "How are we doing" and the trust page (backup, mail, monday, Sage file); the audit trail.
5. 17-20: What to do when something looks wrong: stop, write it down, tell the admin.

## 3. Cutover: what stays, what moves, what runs in parallel

| Area | Week 1 (parallel) | Week 2 (the app leads) |
|---|---|---|
| monday | Staff keep working in monday. The app reads it (read-only) and shows a saved-copy time. | Same. Writes stay off. A test board comes before any write is switched on (owner decision). |
| Sage | Staff still enter orders and quotes in Sage by hand. The app makes the import files; a manager compares them with what was typed. | After a trial import into a Sage sample company, new orders go in from the app's files. Karissa's "convert to invoice" stays manual in Sage. |
| Email | The app reads the shared mailbox; replies are drafts; staff may still reply by hand. | Replies start as drafts from the Email screen. |
| Quotes | Make the sheet for every new request, and compare with the hand sheet. | The sheet is the quote; the hand sheet stops. |
| Chase lists | Used beside the usual follow-ups. | Replace the usual follow-ups. |
Stop and roll back (go back to monday plus Sage only, EMAIL_SEND_ENABLED off, put back any Sage file) if any of these happens: a wrong price or total on a customer quote; a draft sent to the wrong address; a Sage import creates a wrong or duplicate order; anything is sent without an approval; two or more people cannot sign in for an hour; the backup fails twice in a row; monday errors for more than a day; the app and Sage disagree on more than two orders in a day.

## 4. What to watch daily in week one

| Watch | How | Owner |
|---|---|---|
| Questions and confusion | A shared note where staff write "I did not understand..." | Manager reads it daily; fixes wording |
| Errors | System page, "not ready yet" messages, audit trail | Admin |
| monday throttling and freshness | Trust page: "read N minutes ago"; monday error counts | Admin |
| Backups | Trust page: last backup and second copy | Admin |
| Late jobs and drafts older than a day | Today: Late, Waiting for your OK | Secretary and manager |
| Sage files | Each file imported or put back the same day | Secretary, manager checks |
| AI not ready or wrong text | The AI status chip; any draft someone had to rewrite | Manager |
| Sign-in problems | People and alerts | Admin |

## 5. The ten likeliest confusions and the built-in fix
1. "Approved, not sent": the PO is approved but the email still waits. Fix: the job journey says so; Today lists it under Waiting for your OK.
2. "Click again to send": fear of the second click. Fix: it is the guard; the 10-second undo is shown.
3. Sage download marks orders sent: staff download to look. Fix: the button says so; Put back; per-file history after the backend change.
4. Where do I look for what needs me? Fix: Today is one list; the day card lists the rest.
5. What "practice mode" means. Fix: say on the chip that nothing is written into Sage (add this text).
6. "Changes waiting" vs "sent to monday". Fix: the saved-copy strip and the bar say nothing is sent while monday is read-only.
7. Why Approve is greyed. Fix: the reason is shown (design must be approved first); extend the same reason to manager-only buttons.
8. Vendor, supplier, forwarder. Fix: one word each in the screens; Help has a words list.
9. Where are comments? Fix: on each job and order; the old Conversations page redirects.
10. AI "not ready". Fix: a status chip and a fallback to templates; the AI is optional.

## 6. How we work now (one page for the staff)
Start your day on **Today**. It is one list of what needs you. Each line has one button.
**Email** shows the mail that needs an answer. Press **Draft a reply**. Nothing goes out until you press Send, then press it again to confirm. You have ten seconds to undo.
**Jobs** hold everything about one piece of work: the files, the comments, the purchase orders, the shipment and what to do next. Open a job from the quote request.
**Orders & Sage** is for orders and the Sage files. Download the file, import it into Sage, and tick it as imported. If a download did not arrive, press **Put back**.
**Contacts** has one page for each company with everything that happened.
Quotes with no answer are in **Today**. Choose **Chase**, **Close** or **Keep** for each. The app never chases by itself.
**monday** stays as it is. The app reads it and shows a saved copy with the time. It does not change monday.
**Sage** stays your books. The app prepares files; it never writes into Sage.
If a button does not make sense, tap the **?** at the top. If something looks wrong, stop, write down what you saw, and tell the admin. You cannot break anything by looking.
