"""One guard for everything that leaves Allied for a vendor or a forwarder.

Run when such a draft is made and again at the moment it is approved and sent, whichever route made it:
  * the subject, the body and the names of the attachments must not name the customer (the job's customer and every customer Allied knows);
  * a drawing attached for a vendor must be a verified redacted copy (or an engineer-attested DWG): the same check the redaction firewall makes, here in one place.
A problem is a plain sentence; nothing here sends anything. A customer or internal draft is not touched by this guard (the customer-facing checks live in customer_quote and blind)."""
import re

from app.config import settings
from typing import Any, Dict, List

VENDOR_SIDE = ("vendor", "forwarder")


def _external(to: Any) -> bool:
    """True when the To field holds any address outside Allied's own domain (an unknown address is treated as outside)."""
    import re

    own = str(settings.MAIL_OUR_DOMAINS or "") or str(settings.EMAIL_FROM or "").rpartition("@")[2]
    mine = [d.strip().lower() for d in own.replace(";", ",").split(",") if d.strip()]
    found_ = re.findall(r"[^\s<>,;:()\"']+@([^\s<>,;:()\"']+)", str(to or "").casefold())
    return any(d not in mine for d in found_)


def audience_of(args: Dict[str, Any]) -> str:
    """The stricter of what the draft says and what its address shows: a vendor address makes it a vendor draft whatever it claims, and a draft tied to a job, RFQ or PO that has no audience and goes outside is guarded as a vendor draft."""
    from app.services.coordination import blind

    aud = str(args.get("_audience") or "").strip().lower()
    if aud in VENDOR_SIDE:
        return aud
    try:
        if blind._is_vendor_address(args.get("to")):
            return "vendor"
    except Exception:  # noqa: BLE001
        pass
    if not aud and (args.get("_job_id") or args.get("_rfq_id") or args.get("_po_id")) and _external(args.get("to")):
        return "vendor"
    return aud


def _job_terms(args: Dict[str, Any]) -> List[str]:
    """Everything that identifies this job's customer: name and spellings, contact email and domain, customer PO numbers (the same list the drawing check uses)."""
    from app.services import redaction

    out: List[str] = []
    if args.get("_job_id"):
        try:
            out += redaction.terms_for_job(int(args["_job_id"]))
        except Exception:  # noqa: BLE001
            pass
    return out


def problems(args: Dict[str, Any]) -> List[str]:
    aud = audience_of(args)
    if aud not in VENDOR_SIDE:
        return []
    from app.services import redaction
    from app.services.coordination import blind, jobs

    out: List[str] = []
    files = " ".join(str(a.get("name") or "") for a in (args.get("_attachments") or []) + (args.get("_attach") or []) if isinstance(a, dict))
    text = " ".join([str(args.get("subject") or ""), str(args.get("body") or ""), files])
    names = list(blind.customer_names())
    if args.get("_job_id"):
        try:
            names.append(str(jobs.get(int(args["_job_id"])).get("customer") or ""))
        except Exception:  # noqa: BLE001 - the list of known customers is still checked
            pass
    hits = blind.found(text, [n for n in names if n], min_len=3)
    folded = redaction.fold(text)
    for t in _job_terms(args):
        f = redaction.fold(t)
        if len(f) >= 4 and not f.startswith("allied") and f in folded and t not in hits:
            hits.append(t)
    if hits:
        out.append(f"This email to a {aud} names the customer ({', '.join(sorted(set(hits))[:3])}). A {aud} is never told who the customer is: take the name out.")
    for spec in (args.get("_attach") or []):
        if isinstance(spec, dict) and spec.get("type") in ("design_file", "drawing"):
            why = redaction.vendor_block(spec.get("id"))
            if why:
                out.append(why)
    return out


_PRICE = re.compile(r"\$\s?\d|\d\s?%|\b(?:price|margin|markup)\b[^.\n]{0,30}\d")
_SO = re.compile(r"\b(?:s/o|so|sales\s+order)\s*(?:no\.?|number|#)?\s*[:#-]?\s*\d{4,}", re.I)


def po_problems(body: Any, line_texts: List[str], job_id: Any = None, subject: str = "") -> List[str]:
    """What must not be in a purchase order going to a vendor: the customer's name (and email, domain, PO numbers) anywhere in the email or the PO's line descriptions, a sales order number,
    and a price or margin that is Allied's own. The PO's own quantities, part numbers and its PO number are expected and are not looked at."""
    out = problems({"_audience": "vendor", "subject": subject, "body": "\n".join([str(body or "")] + [str(t or "") for t in line_texts]), "_job_id": job_id})
    text = "\n".join([str(subject or ""), str(body or "")] + [str(t or "") for t in line_texts])
    if _SO.search(text):
        out.append("This purchase order mentions a sales order number. A vendor is never given Allied's order numbers: take it out.")
    if _PRICE.search(str(body or "")) or any(_PRICE.search(str(t or "")) for t in line_texts):
        out.append("This purchase order's wording carries an amount, a percentage or a margin. Take it out: the prices belong only in the PO's own price columns.")
    return out


def enforce_po(body: Any, line_texts: List[str], job_id: Any = None, subject: str = "") -> None:
    found = po_problems(body, line_texts, job_id, subject)
    if found:
        raise ValueError(" ".join(found) + " It was not sent.")


def enforce(args: Dict[str, Any]) -> None:
    """Raises ValueError with the plain sentences when the draft may not go to a vendor or forwarder."""
    found = problems(args)
    if found:
        raise ValueError(" ".join(found))
