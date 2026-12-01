"""A short reply to a vendor, written from what Allied has on record (the dates on the vendor job), never from the model and never with a price.
The kind of the vendor's message comes from the reader (shipped, new_date, slipping, needs_info, photos, proforma) or, with no AI, from plain word rules.
The result is a DRAFT waiting for a person; it names no customer and no sales order number."""
import re
from datetime import date
from typing import Any, Dict, Optional

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import VendorJobDB

KINDS = ("shipped", "new_date", "slipping", "needs_info", "photos", "proforma", "other")


class VendorReplyError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


_RULES = (
    ("proforma", re.compile(r"(?i)\bpro[- ]?forma\b|\bdeposit invoice\b|\bpayment (?:request|details)\b|\bwire\b|付款|形式发票|预付")),
    ("photos", re.compile(r"(?i)\bphotos?\b|\bpictures?\b|\bimages? attached\b|照片|图片|hình ảnh")),
    ("shipped", re.compile(r"(?i)\b(?:has|have|was|were|already)\s+shipped\b|\bshipped (?:out|today|yesterday)\b|\bsailed\b|已发货|已经发货")),
    ("slipping", re.compile(r"(?i)\bdelay(?:ed|s)?\b|\bpush(?:ed|ing)? (?:out|back)\b|\bwaiting (?:for|on)\b|\bpostpone|\bbehind schedule\b|\bnot ready\b|延迟|推迟|晚")),
    ("needs_info", re.compile(r"(?i)\bplease (?:confirm|send|provide|advise|clarify)\b|\bcan you (?:confirm|send|provide)\b|\bneed(?:s)? (?:your|the|a)\b|\bwhich\b[^?]{0,200}\?|\?\s*$|请确认|请提供")),
    ("new_date", re.compile(r"(?i)\bwill ship\b|\bship(?:s|ping)? (?:on|by|in)\b|\b(?:ready|ready to ship) (?:on|by)\b|\bETD\b|\bETA\b|\b\d{1,2}[/-]\d{1,2}\b|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}\b")),
)


def classify(text: Any) -> str:
    """The kind of a vendor's message by plain word rules (the order of the rules matters: a proforma beats a date). 'other' when nothing fits."""
    t = str(text or "")[:5000]                                  # a long paste is read only as far as this
    for kind, pat in _RULES:
        if pat.search(t):
            return kind
    return "other"


def _has_figures(text: Any) -> bool:
    """True when the text holds an amount, percentage, payment terms, order number, long number or email: things that must not go to a vendor in a free-text question."""
    from app.services.ai.masking import Masker

    s = str(text or "")
    return Masker(customers=[], vendors=[]).mask(s) != s


def _plain_date(value: Any) -> Optional[str]:
    try:
        d = date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def _job(db, job_id: int) -> VendorJobDB:
    j = db.get(VendorJobDB, int(job_id))
    if j is None:
        raise VendorReplyError(404, "There is no such vendor order.")
    return j


def _vendor_email(name: str) -> str:
    from app.services import master_vendors

    return master_vendors.email_for(name)


def compose(kind: str, job: Dict[str, Any], question: Optional[str] = None) -> Dict[str, str]:
    """Subject and body from the record. Only dates already on the vendor job are used; a missing fact is written as [TO CONFIRM] so a person fills it."""
    po = job.get("po_number") or ""
    ref = f"PO {po}" if po else "our order"
    promised = _plain_date(job.get("promised_on"))
    original = _plain_date(job.get("promised_original"))
    lines = ["Hello,", ""]
    if kind == "shipped":
        lines.append(f"Thank you for letting us know {ref} has shipped. Please send the shipping documents and tracking details when you have them.")
    elif kind == "new_date":
        lines.append(f"Thank you for the update on {ref}. We have your ship date as {promised or '[TO CONFIRM: the date]'}. Please tell us right away if that changes.")
    elif kind == "slipping":
        was = f" Our record shows {original} as the first date and {promised} as the current one." if (original and promised and original != promised) else (f" Our record shows {promised} as the current date." if promised else "")
        lines.append(f"Thank you for telling us about the delay on {ref}.{was} Please give us the date you can really ship, and tell us if anything from our side would help.")
    elif kind == "needs_info":
        q = " ".join(str(question or "").split())[:200]
        lines.append(f"Thank you for your question about {ref}." + (f' You asked: "{q}".' if q else ""))
        lines.append("[TO CONFIRM: our answer]")
    elif kind == "photos":
        lines.append(f"Thank you for the photos for {ref}. Our engineer will review them and we will come back to you.")
    elif kind == "proforma":
        lines.append(f"We received the proforma invoice for {ref}. Our office will review the terms and come back to you.")
    else:
        lines.append(f"Thank you for your message about {ref}. We will look at it and reply.")
    lines += ["", "Thank you,", "Allied Welding Systems"]
    return {"subject": f"Re: {ref}", "body": "\n".join(lines)}


def draft(job_id: int, kind: Optional[str], reply_text: Optional[str], question: Optional[str], user: Dict[str, Any]) -> Dict[str, Any]:
    """Stage the reply as a draft for a person (nothing is sent). The kind is the reader's, or worked out from the vendor's text by rule."""
    from app.services.assistant import agent
    from app.services.assistant.tools import TOOLS

    chosen = str(kind or "").strip().lower() or classify(reply_text)
    if chosen not in KINDS:
        raise VendorReplyError(422, "Say what kind of reply this is: " + ", ".join(KINDS) + ".")
    if question and _has_figures(question):
        raise VendorReplyError(422, "The question mentions an amount, a percentage or an order number. Leave those out: this goes to the vendor.")
    with SessionLocal() as db:
        j = _job(db, job_id)
        data = {"po_number": j.po_number, "promised_on": j.promised_on, "promised_original": j.promised_original, "vendor": j.vendor}
    to = _vendor_email(data["vendor"])
    if not to:
        raise VendorReplyError(422, "There is no email address for this vendor in the vendor list. Add it first.")
    mail = compose(chosen, data, question)
    action = agent._propose(TOOLS["send_email"], {"to": to, "subject": mail["subject"], "body": mail["body"], "_audience": "vendor"}, user)
    audit_log(action="VENDOR_REPLY_DRAFTED", resource_type="VENDOR_JOB", resource_id=str(job_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=chosen)
    return {"drafted": True, "action_id": action["id"], "kind": chosen, "to": to, "subject": mail["subject"], "message": "Draft saved for approval. Nothing was sent."}
