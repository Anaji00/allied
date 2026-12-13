"""Ask vendors for a price: one email draft per vendor for a job, with the job's items and the drawings marked for vendors. Nothing is sent: each draft waits in the review queue for a person.

A draft never names the customer (the outbound guard checks it when it is made and again when it is sent), and a drawing must be a verified redacted copy before it can go. The shipping instructions
come from Allied's own template file if there is one (data/templates/vendor_shipping_instructions.txt); until then none are added, and `shipping_template()` says so, so nothing placeholder ever reaches a vendor."""
import re
from typing import Any, Dict, List

from app.config import settings
from app.core.audit import audit_log

_EMAIL = re.compile(r"[^@\s,;<>()\[\]\"']+@[^@\s,;<>()\[\]\"']+\.[^@\s,;<>()\[\]\"']{2,}")
TEMPLATE_NAME = "vendor_shipping_instructions.txt"


DEFAULT_SHIPPING_TEXT = (
    "Please pack the goods for export. Mark every package with our PO number and the part numbers inside it. "
    "Include the packing list with the shipment. Take photos of the finished goods before they ship and send them to us. "
    "Tell us the ready date, and the weights and dimensions of each package, before the pickup is booked. "
    "Ship only with the freight forwarder we name to you. Send all shipping documents to us by email."
)                                                                       # a GENERIC default (no customer, no price, no Allied-specific facts); the owner's own file replaces it


def shipping_template() -> Dict[str, Any]:
    """The shipping-instructions text for vendors: Allied's own file (data/templates/vendor_shipping_instructions.txt) when the owner has put it there, else the generic default above.
    `present` is true whenever there is text to use; `is_default` says it is the generic one, `source` says which."""
    path = settings.DB_DIR / "templates" / TEMPLATE_NAME
    where = f"data/templates/{TEMPLATE_NAME}"
    default = {"present": True, "text": DEFAULT_SHIPPING_TEXT, "where": where, "is_default": True, "source": "default",
               "note": "Generic default wording is used. Put Allied's own wording in the template file to replace it."}
    try:
        text = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    except (OSError, ValueError):                     # a file saved in another encoding (Word "ANSI") cannot be read as text
        return {**default, "unreadable": True, "note": "The shipping-instructions template could not be read (save it as plain text, UTF-8), so the generic default wording is used."}
    if text:
        return {"present": True, "text": text[:4000], "where": where, "is_default": False, "source": "owner_file", "note": ""}
    return default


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


def _no_address(name: str, typed: str, user: Dict[str, Any]) -> Dict[str, Any]:
    """A vendor with no address on the master list. A manager gets the one action that fixes it; anyone else gets `ask_a_manager` (who to ask) and no action, because the server would refuse them (403).
    Either way `needs_email` is true: somebody has to type the address, and only a manager can save it."""
    from app.services import master_vendors, vendor_list_add

    manager = str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")
    listed = master_vendors.get(name)
    vid = (listed or {}).get("vendor_id")
    out: Dict[str, Any] = {"vendor": name, "needs_email": True, "typed_email": (typed if _EMAIL.fullmatch(typed or "") else None),
                           "reason": ("on the vendor list but it has no email address: a manager needs to type one" if vid else "not in the vendor list: a manager needs to add the vendor with its email"),
                           "fix": "add_vendor_contact"}
    if manager:
        out["action"] = ({"label": f"Add an address for {name}", "method": "PATCH", "path": f"/api/v1/records/vendor/{vid}", "body": {"field": "email", "text": ""}, "needs_input": ["text"]} if vid else
                         {"label": f"Add {name} to the vendor list", "method": "POST", "path": "/api/v1/vendor-list/add", "body": {"name": name, "email": ""}, "needs_input": ["email"]})
        out["ask_a_manager"] = None
    else:
        who = vendor_list_add.who_can_add()
        out["ask_a_manager"] = {"label": "Ask a manager to add the vendor" if not vid else "Ask a manager to add the vendor's address", "who": who, "text": f"Only a manager can save a vendor's address. Ask {who}."}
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
    if not all(isinstance(v, dict) for v in vendors):
        raise ValueError("Each vendor is {vendor, email}.")
    job = jobs.get(job_ref, staff=True)
    rfq = {}
    if (job.get("rfq") or {}).get("id"):
        from app.services.coordination import rfqs

        rfq = rfqs.get(int(job["rfq"]["id"]))
    items = _items({"rfq": rfq})
    items_from = "request_items"
    if not items:                                                  # a fresh request may have no item lines yet: use what the customer wrote, as one line the person can see and correct
        text = " ".join(str(rfq.get("summary") or rfq.get("subject") or job.get("title") or "").split())[:300]
        if text:
            items, items_from = [f"  - {text}"], "request_text"
    if not items:
        number = rfq.get("number")
        return {"drafted": [], "drafts": [], "skipped": [], "needs_items": True, "items_from": None, "job": job.get("ref"), "rfq": number,
                "message": "This request has no items yet. Add what is wanted (a description and a quantity for each), then ask again. Nothing was drafted.",
                "add_items": ({"label": "Add the items", "method": "PATCH", "path": f"/api/v1/rfqs/{number}", "body": {"items": [{"description": "", "quantity": 1, "unit": ""}]}} if number else None)}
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
        from app.services import master_vendors

        if master_vendors.is_internal(name):
            skipped.append({"vendor": name, "reason": "that is Allied's own stock and shop services, not a vendor to ask for a price"})
            continue
        on_file = _master_email(name)
        if not on_file:
            skipped.append(_no_address(name, to, user))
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
    return {"job": job["ref"], "drafted": made, "items_from": items_from, "skipped": skipped, "shipping_template": {"present": tpl["present"], "note": tpl["note"]},
            "message": f"{len(made)} draft(s) saved for approval. Nothing was sent." + (f" {len(skipped)} vendor(s) skipped." if skipped else "")}
