"""Ask vendors for a price: one email draft per vendor for a job, with the job's items and the drawings marked for vendors. Nothing is sent: each draft waits in the review queue for a person.

A draft never names the customer (the outbound guard checks it when it is made and again when it is sent), and a drawing must be a verified redacted copy before it can go. The shipping instructions
come from Allied's own template file if there is one (data/templates/vendor_shipping_instructions.txt); until then none are added, and `shipping_template()` says so, so nothing placeholder ever reaches a vendor."""
import re
from typing import Any, Dict, List

from app.config import settings
from app.core.audit import audit_log

_EMAIL = re.compile(r"[^@\s,;<>()\[\]\"']+@[^@\s,;<>()\[\]\"']+\.[^@\s,;<>()\[\]\"']{2,}")
TEMPLATE_NAME = "vendor_shipping_instructions.txt"


def shipping_template() -> Dict[str, Any]:
    """Allied's shipping-instructions text for vendors, if the owner has put the file there."""
    path = settings.DB_DIR / "templates" / TEMPLATE_NAME
    try:
        text = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    except (OSError, ValueError):                     # a file saved in another encoding (Word "ANSI") cannot be read as text
        return {"present": False, "text": "", "where": f"data/templates/{TEMPLATE_NAME}", "unreadable": True,
                "note": "The shipping-instructions template could not be read (save it as plain text, UTF-8). Vendor drafts go without that paragraph until then."}
    return {"present": bool(text), "text": text[:4000], "where": f"data/templates/{TEMPLATE_NAME}",
            "note": "" if text else "No shipping-instructions template yet: vendor drafts go without that paragraph until Allied's wording is added."}


def _master_email(name: str) -> str:
    """The email on file for this vendor in the vendor master (the same whole name, any case or spacing), or ''."""
    from app.services import master_vendors

    return master_vendors.email_for(name)


def _items(job: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for ln in ((job.get("rfq") or {}).get("items") or []):
        if isinstance(ln, dict):
            desc = " ".join(str(ln.get("description") or ln.get("item") or ln.get("name") or "").split())
            qty = str(ln.get("quantity") or ln.get("qty") or "").strip()
            if desc:
                out.append(f"  - {qty + ' x ' if qty else ''}{desc}"[:300])
        elif isinstance(ln, str) and ln.strip():
            out.append(f"  - {' '.join(ln.split())[:300]}")
    return out


def drafts(job_ref: Any, vendors: List[Dict[str, Any]], note: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """One 'please quote' draft per vendor: [{vendor, email}]. A vendor with no good email is listed as skipped; the rest are still drafted."""
    from app.services.assistant import agent
    from app.services.assistant.tools import TOOLS
    from app.services.coordination import jobs

    if not isinstance(vendors, list) or not vendors:
        raise ValueError("Say which vendors to ask: a list of {vendor, email}.")
    if len(vendors) > 10:
        raise ValueError("Ask at most 10 vendors at a time.")
    job = jobs.get(job_ref, staff=True)
    rfq = {}
    if (job.get("rfq") or {}).get("id"):
        from app.services.coordination import rfqs

        rfq = rfqs.get(int(job["rfq"]["id"]))
    items = _items({"rfq": rfq})
    if not items:
        raise ValueError("This job has no items to ask a price for. Add the items to the request first.")
    files = [f for f in job["design"]["files"] if f.get("design")]
    extra = " ".join(str(note or "").split())[:500]
    from app.services.ai_vendor_reply import _has_figures

    if _has_figures(extra):
        raise ValueError("Leave amounts, percentages, order or PO numbers and email addresses out of the note: a vendor is never told those. Say it in words.")
    tpl = shipping_template()
    made: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    seen = set()
    for v in vendors:
        name = " ".join(str((v or {}).get("vendor") or "").split())[:120]
        to = str((v or {}).get("email") or "").strip()
        if not name:
            skipped.append({"vendor": None, "reason": "no vendor name"})
            continue
        on_file = _master_email(name)
        if not on_file:
            skipped.append({"vendor": name, "reason": "not in the vendor list: add the vendor (with its email) first", "fix": "add_vendor_contact", "typed_email": (to if _EMAIL.fullmatch(to) else None)})   # a typed address is never used for a vendor that is not on file: the screen offers to add the vendor with it
            continue
        if to and to.lower() != on_file.lower():
            skipped.append({"vendor": name, "reason": "that is not the address on file for this vendor"})
            continue
        to = on_file
        if not _EMAIL.fullmatch(to) or to.lower() in seen:
            skipped.append({"vendor": name, "reason": "no usable email address" if not _EMAIL.fullmatch(to) else "listed twice"})
            continue
        seen.add(to.lower())
        lines = [f"Hello {name},", "", "Allied Welding Systems would like a price and lead time for the following:", ""] + items + [""]
        if files:
            lines += ["The drawings are attached. Please quote to the drawing revision shown on them.", ""]
        if extra:
            lines += [extra, ""]
        lines += ["Please include in your reply: unit price, total, lead time, and what freight you would add to the port or to us.", ""]
        if tpl["present"]:
            lines += ["SHIPPING INSTRUCTIONS:", tpl["text"], ""]
        lines += ["Thank you,", "Allied Welding Systems"]
        args = {"to": to, "subject": f"Request for quote - Allied Welding Systems {job['ref']}", "body": "\n".join(lines), "_audience": "vendor", "_job_id": job["id"],
                "_attach": [{"type": "design_file", "id": f["id"], "name": f["name"]} for f in files]}
        try:
            card = agent._propose(TOOLS["send_email"], args, user)
        except ValueError as exc:          # the guard refused: a drawing is not verified yet, or the note names the customer
            skipped.append({"vendor": name, "reason": str(exc)[:300]})
            continue
        made.append({"vendor": name, "to": to, "action_id": card["id"], "version": card.get("version"), "attachments": [f["name"] for f in files]})
    audit_log(action="VENDOR_PRICE_REQUEST_DRAFTED", resource_type="JOB", resource_id=job["ref"], actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{len(made)} drafts, {len(skipped)} skipped")
    return {"job": job["ref"], "drafted": made, "skipped": skipped, "shipping_template": {"present": tpl["present"], "note": tpl["note"]},
            "message": f"{len(made)} draft(s) saved for approval. Nothing was sent." + (f" {len(skipped)} vendor(s) skipped." if skipped else "")}
