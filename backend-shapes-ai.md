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
