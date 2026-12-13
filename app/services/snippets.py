"""Reply snippets: the managers' ready-made replies (the mail templates) filled from a job, a company or a vendor and queued as a DRAFT. Nothing is sent.
A customer draft never carries a vendor name and a vendor draft never carries the customer: those merge fields come out blank, and the usual blind and outbound checks still run."""
import string
from datetime import date
from typing import Any, Dict

from app.services import actions, mail_reply

AUDIENCES = ("customer", "vendor")


class SnippetError(ValueError):
    pass


def listing() -> Dict[str, Any]:
    rows = mail_reply.list_templates()
    return {"count": len(rows), "snippets": [{"key": r["key"], "title": r["title"], "situation": r["situation"], "subject": r["subject"], "merge_fields": r["merge_fields"]} for r in rows],
            "kinds": ["job", "rfq", "po"]}


def _facts(kind: str, ref: str, audience: str) -> Dict[str, str]:
    from app.core.database import SessionLocal
    from app.models.db_models import JobDB, PurchaseOrderDB, RfqDB

    f = {"customer": "", "vendor": "", "po": "", "job": "", "date": date.today().strftime("%B %d, %Y").replace(" 0", " "), "first_name": "", "signature": "Allied Welding Systems"}
    with SessionLocal() as db:
        if kind == "job":
            j = db.query(JobDB).filter(JobDB.ref == ref).first()
            if j is None:
                raise LookupError(f"No job {ref}.")
            f["job"], f["customer"] = j.ref, j.customer or ""
        elif kind == "rfq":
            r = db.query(RfqDB).filter(RfqDB.number == ref.upper()).first()
            if r is None:
                raise LookupError(f"No request {ref}.")
            f["customer"] = r.customer or ""
            f["job"] = r.number
        elif kind == "po":
            p = db.query(PurchaseOrderDB).filter(PurchaseOrderDB.po_number == ref).first()
            if p is None and ref.isascii() and ref.isdigit() and int(ref) < 10**9:
                p = db.get(PurchaseOrderDB, int(ref))
            if p is None:
                raise LookupError(f"No purchase order {ref}.")
            j = db.get(JobDB, p.job_id)
            f["vendor"], f["po"], f["job"] = p.vendor or "", p.po_number or "", (j.ref if j else "")
            f["customer"] = j.customer or "" if j else ""
        elif kind == "company":
            f["customer" if audience == "customer" else "vendor"] = ref
        else:
            raise SnippetError("Fill from a job, rfq, po or company.")
    if audience == "customer":
        f["vendor"] = ""
        if kind == "po":
            f["po"] = ""                                                   # our PO number to a vendor is for the vendor only
    else:
        f["customer"] = ""
    return f


def draft(key: str, kind: str, ref: str, audience: str, user: Dict[str, Any], to: str = "") -> Dict[str, Any]:
    if audience not in AUDIENCES:
        raise SnippetError("The audience is customer or vendor.")
    t = next((x for x in mail_reply.list_templates() if x["key"] == key), None)
    if t is None:
        raise LookupError("No such snippet.")
    facts = _facts(kind, str(ref), audience)
    fill = lambda s: string.Formatter().vformat(s, (), facts).replace("  ", " ")      # noqa: E731
    subject, body = fill(t["subject"]).strip(" -,:"), fill(t["body"]).strip()
    if not subject:
        subject = t.get("title") or "Update from Allied Welding Systems"
    link_kind, link_ref = {"job": ("job", ref), "rfq": ("rfq", ref), "po": ("po", ref)}.get(kind, ("", ""))
    if not link_kind:
        raise SnippetError("For a company, give a job, rfq or po to attach the draft to (the address comes from it).")
    out = actions.email_draft(link_kind, link_ref, user, to=to, subject=subject, body=body, audience=audience, include_summary=False)
    return {**out, "snippet": key, "filled": {k: bool(v) for k, v in facts.items() if k in ("customer", "vendor", "po", "job")}}
