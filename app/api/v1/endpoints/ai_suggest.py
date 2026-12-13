"""AI suggestions for the office: replies to vendors, summaries, matches. Every route only SUGGESTS or DRAFTS: nothing is sent, approved, saved as a price or pushed anywhere, and a person decides."""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from app.core.security import require_operator
from app.services import thread_summary
from app.services import ai_compare_words as compare_words
from app.services import ai_narrative as narrative
from app.services import ai_vendor_reply as vendor_reply

router = APIRouter()


@router.get("/weekly-narrative", summary="A few plain sentences for a leader, from the same numbers as the \"How are we doing?\" page; no AI, no money for non-managers, changes nothing")
def weekly_narrative(user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return narrative.weekly(user)


class ThreadSummaryOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    messages: int = 0
    source: str = "none"
    suggestion_id: Optional[Any] = None
    engineer_needs: List[Dict[str, Any]] = []
    blocked: List[Dict[str, Any]] = []
    management_decides: List[Dict[str, Any]] = []
    note: str = ""


@router.get("/thread-summary", summary="What the engineers need, what is blocked and what management must decide, from a job's comments and notes; every point shows its source message; a reading aid, nothing is changed")
def thread_summary_route(item_type: str = Query("job", max_length=24), item_ref: str = Query(..., min_length=1, max_length=64), user: dict = Depends(require_operator)) -> ThreadSummaryOut:
    try:
        return thread_summary.summarize(item_type, item_ref, user)
    except thread_summary.ThreadSummaryError as exc:
        if exc.status == 404:                       # nothing to summarise (no thread yet, or an item with no comments) is an empty answer, not an error
            return ThreadSummaryOut(messages=0, source="none", note=exc.message if "nothing" in exc.message.lower() else "There are no comments or notes on this yet.")
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.post("/drawing-differences", summary="Say in plain sentences what a drawing comparison found ({result: the comparison's own answer, overlay image may be left out}); rules only, a reading aid, the engineer still decides")
def drawing_differences(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    result = body.get("result")
    if not isinstance(result, dict):
        raise HTTPException(status_code=422, detail="Send the comparison result you want described ({result: {...}}).")
    return compare_words.in_words({k: v for k, v in result.items() if k != "overlay_png_base64"})


@router.post("/vendor-reply-draft", summary="Draft a short reply to a vendor from the dates on record ({vendor_job_id, kind?, reply_text?, question?}; kind=chase means they have not answered, ask again); a draft only, no prices, nothing is sent")
def vendor_reply_draft(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        job_id = int(body.get("vendor_job_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Say which vendor order this is about (vendor_job_id).")
    try:
        return vendor_reply.draft(job_id, body.get("kind"), body.get("reply_text"), body.get("question"), user, body.get("use_vendor_id"))
    except vendor_reply.VendorReplyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    except ValueError as exc:                                  # the outbound guard refused the draft (for example it names the customer): say why, in its own words
        raise HTTPException(status_code=422, detail=str(exc) or "That draft was refused.")


@router.post("/mask-preview", summary="Show what a hosted AI would be allowed to see of a text ({text, job?}): the masked text, how many placeholders of each kind, and anything that would still stop it from being sent; never an original value, nothing is sent")
def mask_preview(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    import re

    from app.services.ai.masking import Masker

    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(status_code=422, detail="Send the text you want checked ({text: \"...\"}).")
    if len(text) > 20000:
        raise HTTPException(status_code=422, detail="That text is longer than 20,000 characters. Check it in parts.")
    m = Masker()
    job = body.get("job")
    if job not in (None, ""):
        from app.services import redaction
        from app.services.coordination import jobs

        try:
            job_id = int(jobs.get(job, staff=True)["id"])
        except (LookupError, ValueError):
            raise HTTPException(status_code=404, detail="There is no such job.")
        m.customers = list(dict.fromkeys(m.customers + redaction.terms_for_job(job_id)))      # this job's customer names, aliases, domain and PO numbers are hidden too
    masked = m.mask(text)
    left = m.leftovers(masked)
    counts: Dict[str, int] = {}
    for tok in m.map:
        kind = re.match(r"\[([A-Z]+)_", tok)
        if kind:
            counts[kind.group(1)] = counts.get(kind.group(1), 0) + 1
    return {"masked_text": masked, "placeholders": counts, "placeholder_total": sum(counts.values()), "refused": left, "would_be_sent": not left,
            "note": "This is what a hosted AI would see. The original names and figures are never returned. If something is listed under refused, nothing would be sent to the AI."}


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# The "Draft a reply" button's inline tools (operators and above; viewers get 403). Masking, prompts and the outbound guard all run here, never on the screen.
# A refusal is 422 with the guard's plain sentence in `detail`; nothing is ever sent.
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
def _reply_call(fn, *args) -> Dict[str, Any]:
    from app.services import ai_reply_tools as tools

    try:
        return fn(*args)
    except tools.AiReplyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc) or "Not found.")
    except ValueError as exc:                                  # the outbound guard or an address check, in its own words
        raise HTTPException(status_code=422, detail=str(exc) or "That was refused.")


@router.post("/rewrite", summary="Rewrite a text: {text, op: shorter|friendlier|formal|spelling, audience: customer|vendor|forwarder|internal, job?} -> {text, changed, ai, guard, note}; free Groq through the masking layer; 422 with the guard's sentence if the text or the result breaks a rule; the text comes back unchanged when the AI is not available")
def rewrite(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import ai_reply_tools as tools

    return _reply_call(tools.rewrite, body.get("text"), body.get("op"), body.get("audience"), body.get("job"), user)


@router.post("/reply-add-status", summary="Insert a customer-safe status sentence into a reply: {text, job | order_ref} -> {text, sentence, guard}; built from the order's status word, stage and next date; no vendor, no price, no AI")
def reply_add_status(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import ai_reply_tools as tools

    return _reply_call(tools.add_status, body.get("text"), body.get("job"), body.get("order_ref"), user)


@router.post("/reply-ask-missing", summary="Add questions for what a request does not say yet (dimensions, quantity, material, deadline, drawing): {text, job | rfq_id} -> {text, missing[], guard}; no AI")
def reply_ask_missing(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import ai_reply_tools as tools

    return _reply_call(tools.ask_missing, body.get("text"), body.get("job"), body.get("rfq_id"), user)


@router.post("/reply-draft", summary="Save a reply as a DRAFT waiting for approval: {source: email|rfq|vendor_job, id} -> {drafted, action_id, to, subject, body, version, guard, note}; reuses the existing draft paths; nothing is sent, no draft is rewritten in place")
def reply_draft(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import ai_reply_tools as tools

    return _reply_call(tools.draft, body.get("source"), body.get("id"), user)
