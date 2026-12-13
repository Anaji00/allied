# AI routes: response shapes (live since 28 Nov 2026)

All routes need an OPERATOR or higher (viewers get 403). Each one only suggests or drafts; nothing is sent, saved as a price or pushed.
Errors are `{"detail": "<plain sentence>"}` with the status shown. Show the sentence as it is.
Every AI answer must be shown with its source beside it and a short "reading aid" note; a person decides.

## GET /api/v1/ai/thread-summary?item_type=job&item_ref=<ref>
`item_type` defaults to `job`; `item_ref` is required (1 to 64 characters).
```
{
  "messages": 3,                         // comments read; removed ones are not read
  "source": "ai" | "rules" | "none",     // rules = plain word sort, AI was off; none = nothing to read
  "suggestion_id": "..." | null,         // present only when source is "ai"
  "engineer_needs":    [Point],          // each list holds at most 8 points
  "blocked":           [Point],
  "management_decides":[Point],
  "note": "A reading aid, not a record: ... Nothing was posted or changed."   // show it
}
Point = {
  "text": "short sentence, at most 240 characters",
  "source": 1,                           // the number of the message it comes from
  "check_numbers": false,                // true = a number in the point is not in its source message
  "check_words": false,                  // true = many words are not in its source message
  "check_this": false,                   // true if either is true: show a "check this" mark
  "from": {"author": "Athish", "at": "2026-11-20T10:00:00+00:00", "text": "the original message"}   // one tap away
}
```
When `source` is `none`, the three lists are empty and `note` says there are no comments or notes yet.
Status 404 for an unknown item (sentence in `detail`). Points that cite no real message are already dropped.

## POST /api/v1/ai/drawing-differences
Body: `{"result": { ...the drawing comparison's own answer... }}`. `overlay_png_base64` may be left out (it is dropped anyway). No AI is used.
```
{"headline": "one sentence", "lines": ["plain sentences, every number comes from the comparison"]}
```
The last line is always the reading-aid note ("The engineer still approves or returns the drawing..."). Show all lines under the Gate 1 compare, below the overlay, never in place of it.
Status 422 `Send the comparison result you want described ({result: {...}}).` if `result` is not an object.

## Call follow-ups (no new route)
They ride on the existing call routes `POST /api/v1/calls/to-job` and `POST /api/v1/calls/to-job/audio`.
The response already had `summary`; it now also carries `summary.follow_ups`:
```
"summary": {
  "caller": "...", "company": "...", "reason": "...", "callback_needed": true, "urgency": "normal",
  "po_numbers": ["..."], "action_items": ["..."],
  "follow_ups": [ {"what": "Send the revised drawing", "owner": "Athish" | null, "due": "2026-12-02" | null} ]   // [] when none; due is YYYY-MM-DD only if a date was said
}
```
Show `follow_ups` as cards beside the draft note. They are suggestions: the note is posted only by the existing confirm button (`confirm.path`), which must send the draft's version as for every other confirm. A card never creates a task by itself.

## POST /api/v1/ai/vendor-reply-draft  (already built)
Body `{vendor_job_id, kind?, reply_text?, question?}`; `kind` is one of shipped, new_date, slipping, needs_info, photos, proforma, other (worked out from `reply_text` by rule when left out).
Returns `{"drafted": true, "action_id": 123, "kind": "...", "to": "...", "subject": "...", "message": "Draft saved for approval. Nothing was sent."}`.
Status 404 unknown order, 422 for a missing address, an unknown kind, a question holding figures ("Leave those out"), or a guard refusal (its own sentence). A draft is never sent from here.

## GET /api/v1/ai/weekly-narrative  (already built)
Returns `{"text": "...", "numbers_used": [...], "as_of": "...", "note": "..."}`. No AI, no money for non-managers.

## Ask box: screen context, suggested prompts, richer cards (live 5 Dec 2026)
All three are optional for the screen: an old Ask box that sends none of them works exactly as before.

### `context` on `POST /api/v1/assistant/chat` and `/chat/stream` (new, optional)
```
{"messages": [...], "context": {"page": "job", "ref": "J-12", "id": null, "filters": {"status": "late", "vendor": "HELEN"}}}
```
- `page`: `job`, `rfq`, `po`, `vendor_job`, `shipment`, `order`, `lead`, `company`, `inbox`, `today` (a plural or other spelling is mapped; anything else counts as `other`).
- `ref`: the record's reference as shown on the screen (J-12, RFQ-0042, PO-9248). Letters, digits and `. - # /` only, 60 characters at most; anything else is dropped without an error.
- `id`: the numeric id, only when the screen has no reference. `filters`: at most 8 simple values (text up to 60 characters, numbers, true/false).
- Send the page and record the person is looking at on EVERY question, and nothing else (no titles, names or free text: the assistant reads the reference and looks the rest up itself, as the person's role allows).
- It is a hint, never a permission: "chase this" and "what is blocking this?" work without naming the record, but every tool still checks the role and every change is still a draft the person confirms.

### `GET /api/v1/assistant/suggestions?page=job&ref=J-12` (new)
Returns `{"page": "job", "ref": "J-12", "prompts": [{"text": "What is blocking this?", "kind": "read"}, {"text": "Draft the vendor chase", "kind": "draft"}, ...]}`: always exactly three, for this person's role.
Operators and viewers never get a money prompt; a viewer never gets a prompt that makes a draft. Show them as chips under the Ask box; a click puts the text in the box (or sends it), with the same `context`.

### Cards in the chat reply (`cards[]`, kind `proposal`) now also carry
```
"will_do": "Email buyer@... : Ship date",            // the first line of the summary
"will_not": ["Does not send to anyone but the address shown", "Does not change any other record", "Does not pay anything or touch Sage"],
"source": ["Orders", "Allied records (search)"],     // where the facts came from; ["What you told me"] when from nothing looked up
"undo": {"possible": false, "how": "This cannot be taken back once confirmed. Cancel it here if it is not right."},
"editable_fields": ["to", "subject", "body"],       // the fields Edit may change; PATCH the draft with only these, sending its `version`
"delivery": "Draft only: nothing is sent" | "Redirected to ... while testing" | null,   // mail cards only: what really happens on Confirm
"version": "..."                                      // the draft's version: Confirm, Edit and Cancel must send it back
```
Show "will do" and "will not" above the buttons, the source under them, and `undo.how` after a confirm. Buttons are Confirm, Edit (when `editable_fields` is not empty; mail keeps "Edit & Send Draft") and Cancel.
`undo.possible: true` means a person can put it back by hand on the record's page; nothing is rolled back automatically.

### Why is this blocked
"What is blocking this?" is answered by the tool `why_is_this_blocked`: two plain sentences (why, then the one step that clears it and whether this person can do it) plus a card `{kind: "info", title, summary, buttons: [{label, action: "open", href}], locked: bool, next_action}`. It uses each record's `next_action` / `locked_reason`, so the words match the buttons on the screen. A role that may not do the step is told who can, never offered a way round.

## "Draft a reply" inline tools (live 11 Dec 2026)
Four routes under `/api/v1/ai/`, for operators and above (a viewer gets 403, no login 401). All of them run masking, the prompt and the outbound guard on the server. Nothing is ever sent.
**Refusal = HTTP 422 with the guard's plain sentence in `detail`** (a string). Other plain errors: 404 (no such order, job, request, email) and 429 (the free AI engine is busy, or one person used 30 rewrites in a minute; `detail` says wait a few seconds).
Every 200 carries `guard: {"ok": true, "checked": ["no spreadsheet formulas", "no vendor names", "no sales order number"]}` (what was checked for that audience) and a `note` to show under the text.

### POST /ai/rewrite
Body `{text, op: "shorter"|"friendlier"|"formal"|"spelling", audience: "customer"|"vendor"|"forwarder"|"internal" (default customer), job?}`; `text` up to 8,000 characters.
Returns `{text, changed, ai, op, audience, guard, note}`. This is the only route that asks the AI (free Groq, names and figures masked first). The text is checked BEFORE the AI sees it and the result is checked again:
customer text never names a vendor or carries our sales order number; vendor/forwarder text never names the customer (pass `job` to check that job's customer too); no line may start like a spreadsheet formula (`=`, `@`, `+cmd`, `-cmd`); a role that cannot see money never gets an amount the text did not already have.
When the AI is off or the key is blank the answer is still 200: `{text: <your text unchanged>, changed: false, ai: false, note: "The AI is not available right now, so your text is unchanged..."}`. Replace the box's text only when `changed` is true, and offer undo (keep the old text).

### POST /ai/reply-add-status
Body `{text, order_ref | job}` (`order_ref` = the customer's PO number or our order number, as on `/status/customer`). Returns `{text, sentence, ai: false, guard, note}`.
Inserts ONE customer-safe sentence right after the greeting (or at the top): `Update on your order (your PO 4500123): status is received; it is being made. Expected: Dec 20, 2026.` Built from the same fields as `/status/customer` (status word, stage, next date): never a vendor, a price or our sales order number. Asking again replaces the sentence, it is never doubled. No AI is used, so it works with the key blank.
422 when the text itself names a vendor (the guard's sentence), when more than one order matches (the reply lists the customer POs) or when neither `order_ref` nor `job` is sent; 404 for an unknown order or job.

### POST /ai/reply-ask-missing
Body `{text, rfq_id | job}`. Returns `{text, missing: ["dimensions","material",...], ai: false, guard, note}`.
Adds a short block of questions above the sign-off, only for what the request does not say yet: `dimensions`, `quantity`, `material`, `deadline`, `drawing`. `missing: []` and the text unchanged when nothing is missing. Rules only, no AI.

### POST /ai/reply-draft
Body `{source: "email"|"rfq"|"vendor_job", id}`. Returns `{drafted, action_id, to, subject, body, version, source, audience, guard, note}`.
Saves a DRAFT in the approval queue through the existing paths (email: the mail reply rules, or a short acknowledgement; rfq: the RFQ email draft to the customer contact, with the missing-detail questions; vendor_job: the vendor reply from the dates on record). Open it with the existing draft screens; Confirm, Edit and Cancel must send `version` back. A draft is never rewritten in place: asking again makes a new one.
`drafted: false` (still 200) when it cannot be addressed yet: a vendor with no address on file returns `needs_address: true` with the same `action` / `ask_a_manager` objects as `/ai/vendor-reply-draft`; an email on the do-not-contact list returns the reason in `note`. 422 when the guard refuses (its sentence in `detail`) or the RFQ has no contact address.
