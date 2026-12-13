"""Every email the mailbox reader has seen, and what was done with each."""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel

from app.core.security import require_manager, require_operator, require_viewer
from app.services import mail_accounts, mail_log, mail_reply
from app.services.mailbox_poller import mailbox_poller

router = APIRouter()


@router.get("", summary="Emails read: what each was and what the system did, newest first")
def list_mail(category: Optional[str] = Query(None, max_length=32), needs_action: Optional[bool] = None,
              q: Optional[str] = Query(None, max_length=100), direction: Optional[str] = Query(None, max_length=16),
              days: int = Query(30, ge=1, le=365), limit: int = Query(200, ge=1, le=1000),
              tag: Optional[str] = Query(None, max_length=32), include_quiet: bool = False,
              mine: bool = Query(False, description="Only mail the signed-in person is on (sender, To or Cc)"),
              account_id: str = Query("", max_length=120, description="Only mail linked to this company page (customer:C-100, vendor:V-1)"), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    """Quiet mail (newsletters, auto-replies, bounces, invites, notifications, sent mail and the
    first-start backlog) is left out unless include_quiet, or asked for by category."""
    out = mail_log.list_mail(category, needs_action, q, direction, days, limit, tag, include_quiet, user.get("email", "") if mine else "", account_id)
    try:
        from app.services import mail_to_job

        rel = mail_to_job.related_many([r["id"] for r in out.get("mail", []) if isinstance(r, dict) and isinstance(r.get("id"), int)])
        for r in out.get("mail", []):
            if isinstance(r, dict):
                r["related"] = rel.get(r.get("id"), {"job_id": None, "job_ref": None, "rfq_id": None, "rfq_number": None})
    except Exception:  # noqa: BLE001 - the list works without the ids
        pass
    return {**out, "reader": mailbox_poller.status()}


@router.get("/status", summary="Is the mailbox connected? {connected, reason, polling}: one plain sentence for the Email screen")
def mail_status(_user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.config import settings

    st = mailbox_poller.status()
    if not settings.IMAP_HOST:
        reason, connected = "Not connected yet: the mailbox is not set up.", False
    elif not (settings.IMAP_USERNAME and settings.IMAP_PASSWORD):
        reason, connected = "Not connected yet: the mailbox login is missing.", False
    elif not st.get("enabled"):
        reason, connected = "Not connected yet: reading the mailbox is switched off.", False
    elif not st.get("running"):
        reason, connected = "The mailbox is set up but is not being read right now.", False
    else:
        reason, connected = "Connected: " + str(st.get("detail") or "the mailbox is being read."), True
    return {"connected": connected, "reason": reason, "polling": {"running": bool(st.get("running")), "every_seconds": st.get("poll_seconds"), "folders": st.get("folders")}}


class AccountRef(BaseModel):
    id: str
    name: str


class MailAccountView(BaseModel):
    account: Optional[AccountRef] = None
    account_match: str                       # matched | maybe | none
    matched_by: Optional[str] = None         # domain | alias | manual
    candidates: List[AccountRef] = []


class LinkBody(BaseModel):
    account_id: str
    remember: bool = False                   # also add this sender to the company so its mail is matched automatically (a manager)


class UnlinkBody(BaseModel):
    remember_rejection: bool = False         # never suggest this company for this sender again


class RelinkResult(BaseModel):
    dry_run: bool
    matched: int
    maybe: int
    none: int
    skipped_manual: int
    skipped_internal: int
    would_change: int


def _acct_call(fn, *a):
    try:
        return fn(*a)
    except mail_accounts.MailAccountError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.post("/relink", response_model=RelinkResult, summary="Run the company matcher over the mail log (a manager). dry_run=true (the default) changes nothing and returns the counts; a manual link is never changed")
def relink(dry_run: bool = Query(True), _user: dict = Depends(require_manager)) -> Dict[str, Any]:
    return mail_accounts.relink(dry_run)


@router.post("/{mail_id}/link-account", response_model=MailAccountView, summary="Say which company this email belongs to ({account_id, remember?}); remember=true also adds the sender to that company (a manager). Nothing is sent or changed in the mailbox")
def link_account(body: LinkBody, mail_id: int = Path(..., ge=1, le=2**31 - 1), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return _acct_call(mail_accounts.link, mail_id, body.account_id, body.remember, user)


@router.post("/{mail_id}/unlink", response_model=MailAccountView, summary="Take this email off its company page ({remember_rejection?}); with remember_rejection the matcher never suggests that company for this sender again")
def unlink_account(mail_id: int = Path(..., ge=1, le=2**31 - 1), body: UnlinkBody = UnlinkBody(), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return _acct_call(mail_accounts.unlink, mail_id, body.remember_rejection, user)


@router.post("/{mail_id}/handled", summary="Mark an email that needed a person as dealt with")
def handled(mail_id: int, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return mail_log.mark_handled(mail_id, user)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


class DraftReplyBody(BaseModel):
    use_ai: bool = False


@router.post("/{mail_id}/draft-reply", summary="A reply draft for this email: a rule template first, the AI second (only if you opted in), else a plain template. It waits in the approval queue; nothing is sent")
def draft_reply(mail_id: int, body: DraftReplyBody = DraftReplyBody(), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        out = mail_reply.draft_reply(mail_id, user, body.use_ai)
        try:
            from app.services import mail_to_job

            out["related"] = mail_to_job.related_many([mail_id]).get(mail_id)
        except Exception:  # noqa: BLE001
            pass
        return out
    except mail_reply.ReplyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("/templates", summary="The reply templates managers keep, with the merge fields they may use")
def get_templates(_user: dict = Depends(require_operator)) -> Any:
    return mail_reply.list_templates()


@router.put("/templates/{key}", summary="Add or change a reply template (a manager); merge fields: customer, vendor, po, job, date, first_name, signature")
def put_template(key: str, body: Dict[str, Any] = Body(...), user: dict = Depends(require_manager)) -> Dict[str, Any]:
    try:
        return mail_reply.put_template(key, body, user)
    except mail_reply.ReplyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.delete("/templates/{key}", summary="Remove a reply template (a manager)")
def delete_template(key: str, _user: dict = Depends(require_manager)) -> Dict[str, Any]:
    mail_reply.delete_template(key)
    return {"removed": True, "key": key}


settings_router = APIRouter()


@settings_router.get("", summary="My mail-AI settings (everything is off until I turn it on)")
def get_mail_settings(user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return mail_reply.get_settings(user.get("email", ""))


@settings_router.put("", summary="Save my mail-AI settings: ai_opt_in, auto_draft, style_note (500 characters), exclude_senders, exclude_words")
def put_mail_settings(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return mail_reply.put_settings(user.get("email", ""), body)
    except mail_reply.ReplyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("/{mail_id}/job-link", summary="Which job or company this mail probably belongs to, with confidence and why. A suggestion only: nothing is linked until a person confirms")
def mail_job_suggestion(mail_id: int, _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import mail_to_job

    try:
        return mail_to_job.suggest(mail_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


class JobLinkConfirm(BaseModel):
    job: Optional[str] = None
    company: Optional[str] = None


@router.post("/{mail_id}/job-link/confirm", summary="A person confirms (or corrects) the job and company for this mail")
def mail_job_confirm(mail_id: int, body: JobLinkConfirm, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import mail_to_job

    try:
        return mail_to_job.confirm(mail_id, body.job, body.company, user)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
