"""Mail-to-job suggestion: which job or company a mail probably belongs to, with confidence and why. Rules first. Never links on its own: a person confirms."""
import re
from typing import Any, Dict, List, Optional

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import AiSuggestionDB, JobDB, MailLogDB, PurchaseOrderDB, RfqDB

FEATURE = "mail_job_link"
_JOB = re.compile(r"\bJOB-\d{4}-\d{3,5}\b", re.I)
_RFQ = re.compile(r"\bRFQ-\d{4}-\d{3,5}\b", re.I)


def _domain(addr: str) -> str:
    return addr.rsplit("@", 1)[-1].strip().casefold() if "@" in addr else ""


def _job_of_rfq(db, number: str) -> Optional[JobDB]:
    r = db.query(RfqDB).filter(RfqDB.number == number.upper()).first()
    return db.query(JobDB).filter(JobDB.rfq_id == r.id).first() if r else None


def confirmed(db, mail: MailLogDB) -> Optional[AiSuggestionDB]:
    return db.query(AiSuggestionDB).filter(AiSuggestionDB.feature == FEATURE, AiSuggestionDB.reference == mail.message_id[:128], AiSuggestionDB.status == "INFO").first()


def suggest(mail_id: int) -> Dict[str, Any]:
    with SessionLocal() as db:
        m = db.get(MailLogDB, mail_id)
        if m is None:
            raise LookupError("No such mail.")
        done = confirmed(db, m)
        if done is not None:
            d = done.input or {}
            return {"mail_id": mail_id, "confirmed": True, "job": d.get("job"), "company": d.get("company"), "by": d.get("by"), "suggested_job": None, "suggested_company": None, "confidence": 1.0,
                    "why": ["a person confirmed this link"], "auto_linked": False}
        text = f"{m.subject or ''}\n{m.summary or ''}"
        why: List[str] = []
        job: Optional[JobDB] = None
        conf = 0.0
        hit = _JOB.search(text)
        if hit:
            job = db.query(JobDB).filter(JobDB.ref == hit.group(0).upper()).first()
            if job:
                why.append(f"the mail names {job.ref}")
                conf = 0.95
        if job is None and (hit := _RFQ.search(text)):
            job = _job_of_rfq(db, hit.group(0))
            if job:
                why.append(f"the mail names {hit.group(0).upper()}, which became {job.ref}")
                conf = 0.9
        if job is None:
            for p in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.po_number.isnot(None)).order_by(PurchaseOrderDB.id.desc()).limit(500):
                if p.po_number and re.search(r"(?<![A-Za-z0-9])" + re.escape(p.po_number) + r"(?![A-Za-z0-9])", text):
                    job = db.get(JobDB, p.job_id)
                    why.append(f"the mail names PO {p.po_number}")
                    conf = 0.85
                    break
        if job is None and m.thread_key:
            sib = (db.query(AiSuggestionDB).join(MailLogDB, MailLogDB.message_id == AiSuggestionDB.reference).filter(AiSuggestionDB.feature == FEATURE, AiSuggestionDB.status == "INFO",
                                                                                                                       MailLogDB.thread_key == m.thread_key, MailLogDB.id != m.id).first())
            if sib is not None and (sib.input or {}).get("job"):
                job = db.query(JobDB).filter(JobDB.ref == sib.input["job"]).first()
                if job:
                    why.append("another mail in this conversation was confirmed to this job")
                    conf = 0.8
        company = None
        sender = (m.sender or "").strip().casefold()
        if job is None and sender:
            r = db.query(RfqDB).filter(RfqDB.retired_at.is_(None)).filter(RfqDB.contact_email.isnot(None)).all()
            exact = [x for x in r if (x.contact_email or "").strip().casefold() == sender]
            same_domain = [x for x in r if _domain(x.contact_email or "") == _domain(sender) and _domain(sender)]
            pool = exact or same_domain
            customers = {x.customer for x in pool if x.customer}
            if len(customers) == 1:
                company = next(iter(customers))
                jobs = [db.query(JobDB).filter(JobDB.rfq_id == x.id, JobDB.closed_at.is_(None)).first() for x in pool]
                jobs = [j for j in jobs if j]
                why.append(("this address is the quote contact of " if exact else "this address is at the same company as ") + company)
                conf = 0.6 if exact else 0.4
                if len(jobs) == 1:
                    job, conf = jobs[0], conf + 0.1
                    why.append(f"it has one open job, {job.ref}")
        if job is not None and company is None:
            company = job.customer
        return {"mail_id": mail_id, "confirmed": False, "suggested_job": job.ref if job else None, "suggested_company": company, "confidence": round(conf, 2), "why": why or ["nothing in the mail points to a job"],
                "auto_linked": False, "confirm": {"label": "Link it", "method": "POST", "path": f"/api/v1/mail/{mail_id}/job-link/confirm", "body": {"job": job.ref if job else None, "company": company}}}


def confirm(mail_id: int, job: Optional[str], company: Optional[str], user: Dict[str, Any]) -> Dict[str, Any]:
    from datetime import datetime, timezone

    job, company = (job or "").strip().upper() or None, (company or "").strip() or None
    if not job and not company:
        raise ValueError("Say which job or company this mail belongs to.")
    with SessionLocal() as db:
        m = db.get(MailLogDB, mail_id)
        if m is None:
            raise LookupError("No such mail.")
        if job and db.query(JobDB).filter(JobDB.ref == job).first() is None:
            raise LookupError(f"No job {job}.")
        old = confirmed(db, m)
        if old is not None:
            old.status = "SUPERSEDED"
        db.add(AiSuggestionDB(feature=FEATURE, status="INFO", title=f"Mail linked to {job or company}", reference=m.message_id[:128], provider="manual", needs_review=False,
                              input={"job": job, "company": company, "by": user.get("email", ""), "at": datetime.now(timezone.utc).isoformat()}, created_by=user.get("email", "")))
        m.linked_by = user.get("email", "")
        db.commit()
    audit_log(action="MAIL_JOB_LINKED", resource_type="MAIL", resource_id=str(mail_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{job or ''} {company or ''}"[:200])
    return {"mail_id": mail_id, "job": job, "company": company, "message": "Linked. It was confirmed by a person."}


_NO_RELATED = {"job_id": None, "job_ref": None, "rfq_id": None, "rfq_number": None}


def _known_sender(db: Any, sender: Any, job: Any) -> bool:
    """A mail that names a job ref is tied to that job only when its sender is someone that job knows: Allied staff, the quote contact (or a colleague at the same company) of its request, or a vendor on one of its
    purchase orders. A stranger can type any job number into a subject, so a stranger's mail is not linked (a person can still link it by hand)."""
    from app.services import contact_book

    if job is None or not sender:
        return False
    addr = re.sub(r".*<([^>]+)>.*", r"\1", str(sender)).strip().casefold()
    dom = _domain(addr)
    if not dom:
        return False
    if dom == "alliedweldingsystems.com" or dom.endswith(".alliedweldingsystems.com"):
        return True
    if job.rfq_id:
        r = db.get(RfqDB, job.rfq_id)
        if r is not None and r.contact_email and (contact_book.mailbox(r.contact_email) == contact_book.mailbox(addr) or (_domain(r.contact_email) == dom and dom not in {"gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com"})):
            return True
    return any(_from_vendor(db, addr, p.vendor) for p in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == job.id))


def _from_vendor(db: Any, sender: Any, vendor: Any) -> bool:
    """True when the sender's mailbox is one of this vendor's (the vendor list, or a person saved under the vendor's company)."""
    from app.models.db_models import VendorContactDB
    from app.services import contact_book, master_vendors

    if not vendor or not sender:
        return False
    mb = contact_book.mailbox(re.sub(r".*<([^>]+)>.*", r"\1", str(sender)))
    if mb == contact_book.mailbox(master_vendors.email_for(vendor)):
        return True
    key = contact_book.norm(vendor)
    return any(contact_book.mailbox(c.email) == mb for c in db.query(VendorContactDB).filter(VendorContactDB.email.isnot(None)).limit(20000) if contact_book.norm(c.company) == key)


def related_many(mail_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    """For each mail, the job and request it is KNOWN to belong to: a person confirmed the link, or the mail itself names the job, the request or one of our PO numbers. Anything softer (a sender's
    domain, a conversation) is left null: ids are for opening the right record, never a guess. Staff only; no money."""
    out: Dict[int, Dict[str, Any]] = {i: dict(_NO_RELATED) for i in mail_ids}
    if not mail_ids:
        return out
    with SessionLocal() as db:
        mails = db.query(MailLogDB).filter(MailLogDB.id.in_(list(mail_ids))).all()
        pos = {p.po_number: p.job_id for p in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.po_number.isnot(None)).order_by(PurchaseOrderDB.id.desc()).limit(2000)}
        po_vendor = {p.po_number: p.vendor for p in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.po_number.isnot(None)).order_by(PurchaseOrderDB.id.desc()).limit(2000)}
        po_re = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(re.escape(n) for n in list(pos)[:2000]) + r")(?![A-Za-z0-9])") if pos else None
        for m in mails:
            job = None
            done = confirmed(db, m)
            if done is not None and (done.input or {}).get("job"):
                job = db.query(JobDB).filter(JobDB.ref == str(done.input["job"])).first()
            text = f"{m.subject or ''}\n{m.summary or ''}"
            if job is None and (hit := _JOB.search(text)):
                job = db.query(JobDB).filter(JobDB.ref == hit.group(0).upper()).first()
                if not _known_sender(db, m.sender, job):
                    job = None                                                    # a stranger's mail that merely names the job: not linked
            rfq = None
            if job is None and (hit := _RFQ.search(text)):
                rfq = db.query(RfqDB).filter(RfqDB.number == hit.group(0).upper()).first()
                job = db.query(JobDB).filter(JobDB.rfq_id == rfq.id).first() if rfq else None
                if not _known_sender(db, m.sender, job):
                    rfq = job = None
            if job is None and po_re is not None and (hit := po_re.search(text)) and _from_vendor(db, m.sender, po_vendor.get(hit.group(1))):
                job = db.get(JobDB, pos[hit.group(1)])                                # our PO number links a mail only when the PO's own vendor wrote it: another sender's number may just collide
            if job is not None and rfq is None and job.rfq_id:
                rfq = db.get(RfqDB, job.rfq_id)
            out[m.id] = {"job_id": job.id if job else None, "job_ref": job.ref if job else None, "rfq_id": rfq.id if rfq else None, "rfq_number": rfq.number if rfq else None}
    return out
