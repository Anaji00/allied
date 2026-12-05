# Handoff: allied3 (from Gemini to Claude)

Written 4 December 2026 (final update). Holds no secrets and no customer data. No real data, `.env`, `data/`, `output/`, monday boards, Sage files, Alembic migrations, or Docker containers were modified. Nothing was committed or pushed. *(Note: the owner explicitly approved the shell/nav/layout UI edits listed below.)*

---

## 1. What Gemini Built & Verified (4 Dec 2026)

### A. Backend Security, Gate/Redaction, Vendor-Master & Git-Push-to-monday
1. **Blind-ship guard on `send_vendor_price_request` & look-alike regex**
   - `app/services/assistant/tools.py`: `send_vendor_price_request` enforces `outbound_guard.enforce({**args, "audience": "vendor"})` before `outbound_email_service.send(...)`.
   - `app/services/assistant/agent.py`: `_propose` and `edit_action` enforce `outbound_guard.enforce(...)` for `send_vendor_price_request` (and `send_email`).
   - `app/services/outbound_guard.py`: fixed stray space in `_with_digit_lookalikes` regex (`[013457 8]` -> `[0134578]`).
2. **Mask external MCP tool calls**
   - `app/services/assistant/mcp.py`: `_make_tool` masks string arguments via `Masker().safe(...)` when `settings.AI_MASKING_ENABLED` is on (and `server.get("masking", True)`), and unmasks returned text.
3. **Gates, Redaction & Vendor Payments**
   - `app/api/v1/endpoints/payments.py`: `job_redactions` returns `"can_verify": redaction.may_verify(user)`; added `and not drafted` to `can_override` in `_decorate`.
   - `app/services/gates.py` & `app/services/payments.py`: `gates.revoke` passes `po_id=out.get("po_id")` to `payments.unfire_for_job`, scoping Gate 2 revoke to that PO instead of all POs on the job.
   - `app/services/vendor_payments.py`: aligned `_check_file` error wording with `_belongs`.
4. **Vendor-master reload, UTF-8 BOM & Setup checks**
   - `app/services/coordination/blind.py` (`_matcher`) & `app/services/contacts.py` (`_vendors`): call `check_and_reload_if_stale()` before reading `vendors_cache`.
   - `app/services/quote_sheet.py`: switched `MASTER_VENDORS_PATH` reads to `encoding="utf-8-sig"`.
   - `app/services/setup_check.py`: added `engineer_approvers` (`needed`), `nudge_senders` (`recommended`), and `forwarder_domains` (`recommended`) to `checklist()`.
5. **Git-Push-to-monday Staging API**
   - `app/services/monday_push.py` & `app/api/v1/endpoints/monday_push.py`: added `unskip()` (`POST /changes/{id}/unskip`) and `edit_staged()` (`PATCH /changes/{id}`) for editing staged row/comment/create/move payloads before pushing (`MONDAY_READ_ONLY` remains untouched).

### B. Frontend UX, Layman Polish, Live Browser Bug Fixes & Text Presentation
1. **Live Browser Crash & Bug Fixes**
   - `frontend/src/components/boards/boards-view.tsx` & `board-table.tsx`: fixed live Kanban crash (`TypeError: e.trim is not a function`) via `String(... ?? '').trim()`; opened Kanban (`Board view`) and `Calendar` to `OPERATOR`; replaced 1-option `"More views…"` dropdown with a direct `Timeline` tab.
   - `frontend/src/components/orders/orders-view.tsx`: prefixed non-USD totals (`CAD $… · CNY $… · $…`), restored `Order emails`/`Supplier bills`/`Vendor terms` in `TabsWithMore`, removed duplicate `"Needs a person"` pill and `"Compare two drawings"` button, omitted empty `Margin` column for non-managers, showed vendor names (`s.name`) in filter, widened `Customer` (`max-w-56`), and added **Clear search & filters** to filtered empty states.
   - `frontend/src/components/jobs/quote-sheet.tsx`: relabeled manual price override to `"Total line price..."`, null-guarded `options` (`?? []`) to fix operator crash, replaced silent `if (list.error) return null` with an inline retry state, and added visible inline next-step guidance beside **Approve the sheet**.
   - `frontend/src/components/jobs/po-card.tsx`: disabled PO **Approve** when `!designApproved`.
   - `frontend/src/components/jobs/redaction-panel.tsx`: gated Verify on `q.data?.can_verify ?? hasRole('MANAGER')` (unblocking `ENGINEER_APPROVERS`), and preserved source filename/extension (`cleaned_${f.name}`) on download.
   - `frontend/src/components/jobs/gates-payments.tsx`: surfaced skipped/failed `out.effects` as a warning toast in `RecordPayment`; removed raw `ENGINEER_APPROVERS` env var and replaced `"remittance"`/`"ledger"` jargon.
2. **Navigation, Chrome, Mobile & Bilingual Overhaul**
   - `frontend/src/components/shell/secretary-tabs.tsx`: stopped duplicating the 7-item sidebar on Today, Email, Orders, and Contacts; renders only `Shipping | Sales` on those two routes (localized).
   - `frontend/src/components/shell/page-hint.tsx`: hid `PageHint` at `2xl:` so it stops repeating `TopBar`'s description on every page.
   - `frontend/src/lib/nav.ts`: added `/logistics` (`Shipping`) to `NAV_ALL` so `/logistics` shows `"Shipping"` instead of `"Allied Operations"` in the header.
   - `frontend/src/components/jobs/jobs-entry.tsx`: preserved `?q=` and `&new=true` query params on `/jobs` redirects.
   - `frontend/src/components/shell/phone-tab-bar.tsx`, `frontend/src/components/inbox/today-header.tsx`, `frontend/src/lib/language.ts`: completed EN/VI/ZH translations across sidebar, phone bottom bar, and Today greeting/date.
   - `frontend/src/app/globals.css`, `frontend/src/components/data/tone-badge.tsx`, `frontend/src/components/data/states.tsx`, `frontend/src/components/assistant/assistant.module.css`: raised `ToneBadge` to `text-xs`/`min-h-6`, darkened `--muted-foreground` and `--warn` above WCAG AA (>5.5:1), extended 44px touch targets to `header`/`nav`, docked mobile Assistant FAB to the left edge (`44px`), and mapped HTTP 401/403/5xx errors in `ErrorState` to plain-English recovery advice.
3. **Screen-Specific Layman Improvements**
   - `frontend/src/components/jobs/job-page.tsx`: 4 task tabs (`Overview & Discussion`, `Engineering & Files`, `Purchasing & Costing`, `Shipping & Docs`), `fulfilment_path` badge & domestic progressive disclosure, moved 5 header strips into Overview, renamed `"Emails written for this job"` -> `"Drafts & waiting changes"`.
   - `frontend/src/components/today/today-hub.tsx`, `chase-hub.tsx`, `today-view.tsx`: removed duplicate `Mail` and `Money` tabs, showed `PaymentsDue` empty state when nothing is owed, replaced red `onBlur` tap-twice Send button with calm `Confirm send` / `Cancel`.
   - `frontend/src/components/admin/monday-changes.tsx`: plain-English labels (`Waiting to send`, `Changed on monday`, `Didn't send`), checkboxes + **Select all** for cherry-pick push, inline **Edit**, **Put back** (`unskip`), **Keep my edit** (`rebase`), and layman guidance header/empty states.
   - `frontend/src/components/contacts/company-page.tsx` & `contacts-list.tsx`: clickable plant sub-accounts (`/jobs?q=<plant>`), `mailto:`/`tel:` links, formatted raw DB status enums with `words()`, `"N machine(s)"`, and `"Show more"` pagination past 100 contacts.
   - `frontend/src/components/secretary/reply-dialog.tsx` & `mail-queue.tsx`: inline `subject`/`body` editing + **Save changes** in `ReplyDialog`; removed dead `#reply-helper` anchor.
   - `frontend/src/components/admin/admin-home.tsx`, `leads/leads-home.tsx`, `tools/ai-tools.tsx`: plain-English labels (`Sales & follow-ups`, `Repeat orders & open quotes`, `More tools`, `This can take up to a minute.`), removed duplicate `/admin/automations` card.

### C. Deployment Guide
- Created `deploy/VERCEL_TAILSCALE_GUIDE.md` documenting **public frontend on Vercel Hobby** (`Root Directory: frontend`, `NEXT_PUBLIC_API_URL` rewrite already supported in `frontend/next.config.mjs`) + **Tailscale Funnel** on port `8000` + **private tailnet-only `tailscale serve`** on port `8443` (with pre-flight production security checklist).

---

## 2. Verification Run
- `python -m py_compile` on all 14 modified Python files: **passed (exit 0)**.
- `npx tsc --noEmit` in `frontend/`: **passed (0 errors)** after final edit.
- `python -m pytest -q tests/test_round4.py`: **10 passed**.
- `python -m pytest -q tests/test_monday_push.py`: **14 passed**.
- `python -m pytest -q tests/test_adversary_round51b.py tests/test_adversary_round51c.py`: **335 passed** (0 failures, 0 xfails).
- `alembic heads`: single linear head **`v5f6b8d0e2a3 (head)`**.
- `.dockerignore`: verified `!app/` allowlists `app/core/cells.py`.

---

## 3. Working Tree Ownership (`git status -s` as of 4 Dec)

**Modified/Added by Gemini:**
- Backend (14): `app/api/v1/endpoints/monday_push.py`, `app/api/v1/endpoints/payments.py`, `app/services/assistant/agent.py`, `app/services/assistant/mcp.py`, `app/services/assistant/tools.py`, `app/services/contacts.py`, `app/services/coordination/blind.py`, `app/services/gates.py`, `app/services/monday_push.py`, `app/services/outbound_guard.py`, `app/services/payments.py`, `app/services/quote_sheet.py`, `app/services/setup_check.py`, `app/services/vendor_payments.py`
- Frontend (27): `globals.css`, `admin-home.tsx`, `monday-changes.tsx`, `assistant.module.css`, `board-table.tsx`, `boards-view.tsx`, `company-page.tsx`, `contacts-list.tsx`, `states.tsx`, `tone-badge.tsx`, `today-header.tsx`, `gates-payments.tsx`, `job-page.tsx`, `jobs-entry.tsx`, `po-card.tsx`, `quote-sheet.tsx`, `redaction-panel.tsx`, `leads-home.tsx`, `orders-view.tsx`, `mail-queue.tsx`, `reply-dialog.tsx`, `page-hint.tsx`, `phone-tab-bar.tsx`, `secretary-tabs.tsx`, `chase-hub.tsx`, `today-hub.tsx`, `today-view.tsx`, `ai-tools.tsx`, `language.ts`, `nav.ts`
- Docs (2 untracked): `HANDOFF_CLAUDE.md`, `deploy/VERCEL_TAILSCALE_GUIDE.md`

**From prior Claude 51b/51c session (untouched by Gemini, except shared edits in `gates.py`, `payments.py`, `quote_sheet.py`, `quote-sheet.tsx`):**
- `app/models/orders.py`, `app/services/backups.py`, `app/services/book.py`, `app/services/coordination/activity.py`, `app/services/customer_quote.py`, `app/services/exports.py`, `app/services/landed_cost.py`, `app/services/quote_sheets.py`, `app/services/reconciliation_service.py`, `app/services/redaction.py`, `app/services/sage_export_service.py`, `backend-shapes-gaps.md`, `tests/test_adversary_round51b.py`, `tests/test_adversary_round51c.py`, `tests/test_import_paperwork_round1.py`
- Untracked: `app/core/cells.py` (keep), `tests/_patch_g.py` (check/remove scratch script before commit).

---

## 4. Remaining `@pytest.mark.xfail` Inventory (8 Total) & Known Flake
- **Accepted/Mitigated (2):** `ADV16-T1`, `ADV17-T3`.
- **AI Binary/External (3):** `ADV39` / `ADV40-I2` (MCP path now masked; raw voice audio in `speech.py:71` still unmasked), `ADV40-I1` (`AI_SEND_IMAGES` defaults `True`).
- **Actionable (3):** `ADV29-T2` (split PDF text-layer names), `ADV41-D2` (drawing-compare report route trusts caller-posted verdict), `ADV50-P1` (`/alerts/contacts/paste` 200k silent truncation).
- **Flaky test root cause (`tests/test_autopilot.py:162`):** uses `timedelta(days=5)` (calendar days), which drops below the working-days threshold whenever the 5-day window spans a weekend. Fix: use `timedelta(days=8)` or freeze `clock.now()`.

---

## 5. Suggested Next Steps for Claude
1. **Quick wins before release**: Fix `ADV50-P1`, fix `test_autopilot.py:162` weekend flake, remove stray `tests/_patch_g.py`, and add adversary regression tests for Gemini's backend fixes (`send_vendor_price_request` guard, MCP masking, PO-scoped Gate 2 revoke, `can_override` drafter check, `can_verify`, `monday_push` `unskip`/`edit_staged`).
2. **After next backup-first Docker rebuild**: Run a second read-only browser verification pass on `http://localhost:3010` (confirming `/boards?view=kanban` no longer crashes, `/orders` currency prefixes, single `Money` tab on `/inbox`, `/logistics` header, and 4-tab `JobPage`).
3. **Production deployment**: Follow `deploy/VERCEL_TAILSCALE_GUIDE.md` once real `.env` secrets and `APP_ENV=production` are set.
