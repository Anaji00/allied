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

    aud = str(args.get("_audience") or args.get("audience") or "").strip().lower()          # both spellings: a caller that says "audience" is believed too
    if aud in VENDOR_SIDE:
        return aud
    try:
        if blind._is_vendor_address(args.get("to")):
            return "vendor"
    except Exception:  # noqa: BLE001
        pass
    if not aud and (args.get("_job_id") or args.get("_rfq_id") or args.get("_po_id")) and _external(args.get("to")):
        return "vendor"
    if aud in ("internal", "staff") and _external(args.get("to")):
        return ""                                                                  # "internal" is believed only when every address is Allied's own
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


_DIGIT_LOOKALIKES = ({ord("0"): "o", ord("1"): "i", ord("3"): "e", ord("4"): "a", ord("5"): "s", ord("7"): "t", ord("8"): "b"},
                     {ord("0"): "o", ord("1"): "l", ord("3"): "e", ord("4"): "a", ord("5"): "s", ord("7"): "t", ord("8"): "b"})


_SPACED = re.compile(r"(?<![A-Za-z])(?:[A-Za-z][ .]){2,}[A-Za-z](?![A-Za-z])")


def _with_digit_lookalikes(text: str) -> List[str]:
    """The text as written, and again with digits standing in for letters read as those letters ("0wens C0rning" -> "owens corning"), so a name typed with look-alike digits is still found."""
    base = [text]
    joined = _SPACED.sub(lambda m: re.sub(r"[ .]", "", m.group(0)), text)
    if joined != text:
        base.append(joined)                                                       # "O w e n s" and "O.w.e.n.s" read as "Owens"
    return base + [b.translate(m) for b in base for m in _DIGIT_LOOKALIKES if re.search(r"[A-Za-z][0134578]|[0134578][A-Za-z]", b)]


def vendor_problems(args: Dict[str, Any]) -> List[str]:
    """The other direction: an email to a CUSTOMER (or any outside address that is not a vendor) never names a vendor, by name, alias, address or domain. Allied's own staff are not checked."""
    from app.services import redaction
    from app.services.coordination import blind

    if not _external(args.get("to")):
        return []
    text = " ".join([str(args.get("subject") or ""), str(args.get("body") or "")])
    names = [n for n in blind.vendor_names() if n]
    hits: List[str] = []
    for variant in _with_digit_lookalikes(text):
        for h in blind.found(variant, names, min_len=4):
            if h not in hits:
                hits.append(h)
    folded = redaction.fold(text)
    try:
        for v in blind._matcher().vendors_cache.values():
            for key in (str(v.get("email") or "").strip().lower(),):
                if key and key in text.lower():
                    hits.append(key)
                dom = key.rsplit("@", 1)[-1] if "@" in key else ""
                if dom and len(dom) >= 6 and redaction.fold(dom) in folded and dom not in hits:
                    hits.append(dom)
    except Exception:  # noqa: BLE001
        pass
    if hits:
        return [f"This email names a vendor ({', '.join(sorted(set(hits))[:3])}). A customer is never told who the vendor is: take the name out."]
    return []


def problems(args: Dict[str, Any]) -> List[str]:
    aud = audience_of(args)
    if aud not in VENDOR_SIDE:
        return vendor_problems(args) if aud in ("customer", "") else []
    from app.services import redaction
    from app.services.coordination import blind, jobs

    out: List[str] = []
    try:
        from app.services import contact_book

        mine = set(re.findall(r"[^\s<>,;:()\"']+@[^\s<>,;:()\"']+", str(args.get("to") or "").casefold()))
        if mine and aud in VENDOR_SIDE and {contact_book.mailbox(a) for a in mine} & contact_book.customer_addresses():
            out.append("This vendor email is addressed to a customer's contact. A vendor mail goes only to a vendor's own address.")
    except Exception:  # noqa: BLE001 - the words are still checked
        pass
    files = " ".join(str(a.get("name") or "") for a in (args.get("_attachments") or []) + (args.get("_attach") or []) if isinstance(a, dict))
    text = " ".join([str(args.get("subject") or ""), str(args.get("body") or ""), files])
    names = list(blind.customer_names())
    if args.get("_job_id"):
        try:
            names.append(str(jobs.get(int(args["_job_id"])).get("customer") or ""))
        except Exception:  # noqa: BLE001 - the list of known customers is still checked
            pass
    hits = []
    for variant in _with_digit_lookalikes(text):
        for h in blind.found(variant, [n for n in names if n], min_len=3):
            if h not in hits:
                hits.append(h)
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


_NUM = r"\d{1,3}(?:[,.  ]\d{3})+(?:[.,]\d{1,2})?|\d+[.,]\d{2}"
_CUR = r"(?:usd|cad|eur|gbp|rmb|cny|us\$|dollars?|bucks)"
_NUMWORD = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
_PRICE = re.compile(
    r"\$\s?\d|\d\s?(?:%|percent|per\s?cent|pct)|\b(?:price|margin|markup|mark-up)\b[^.\n]{0,30}\d|\b(?:price|margin|markup)\b"
    r"|\b" + _CUR + r"\s?\d|\d(?:[\d,. ]*\d)?\s?" + _CUR + r"\b"
    r"|\b(?:sell(?:ing)?|customer|unit|each|total|cost|amount|pays?)\b[^.\n]{0,24}?(?:" + _NUM + r")"
    r"|\b\d{1,3}(?:[,.  ]\d{3})+[.,]\d{2}\b|\b\d{4,}[.,]\d{2}\b(?!\s?(?:mm|cm|in|ft|kg|lb|m)\b)"
    r"|\bx\s?\d\.\d+\b|\b" + _NUMWORD + r"\s+(?:hundred|thousand)\b", re.I)
_SO = re.compile(r"\b(?:s\.?\s?/?\s?o\.?|sales[\s-]+order)\s*(?:no\.?|number|#)?\s*[:#-]?\s*\d(?:\s?\d){3,}", re.I)


def _plain(text: Any) -> str:
    import unicodedata

    return unicodedata.normalize("NFKC", str(text or ""))


def po_problems(body: Any, line_texts: List[str], job_id: Any = None, subject: str = "") -> List[str]:
    """What must not be in a purchase order going to a vendor: the customer's name (and email, domain, PO numbers) anywhere in the email or the PO's line descriptions, a sales order number,
    and a price or margin that is Allied's own. The PO's own quantities, part numbers and its PO number are expected and are not looked at."""
    out = problems({"_audience": "vendor", "subject": subject, "body": "\n".join([str(body or "")] + [str(t or "") for t in line_texts]), "_job_id": job_id})
    text = _plain("\n".join([str(subject or ""), str(body or "")] + [str(t or "") for t in line_texts]))
    if _SO.search(text):
        out.append("This purchase order mentions a sales order number. A vendor is never given Allied's order numbers: take it out.")
    if _PRICE.search(_plain(body)) or any(_PRICE.search(_plain(t)) for t in line_texts):
        out.append("This purchase order's wording carries an amount, a percentage or a margin. Take it out: the prices belong only in the PO's own price columns.")
    return out


def enforce_po(body: Any, line_texts: List[str], job_id: Any = None, subject: str = "") -> None:
    found = po_problems(body, line_texts, job_id, subject)
    if found:
        raise ValueError(" ".join(found) + " It was not sent.")


_PLAIN_TO = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")


def plain_address(to: Any) -> str:
    """The one plain address in `to`, or ValueError: a line break, a comma, a semicolon, a second address or a display name is never passed on to the mail service."""
    text = str(to or "")
    if not _PLAIN_TO.fullmatch(text.strip()) or len(text.strip()) > 254:
        raise ValueError("The address must be one plain email address (no line breaks, no second address).")
    return text.strip()


def enforce(args: Dict[str, Any]) -> None:
    """Raises ValueError with the plain sentences when the draft may not go to a vendor or forwarder."""
    if str(args.get("audience") or "").strip().lower() in VENDOR_SIDE and args.get("to") is not None:                      # a price request: the address is checked as well as the words
        plain_address(args.get("to"))
    found = problems(args)
    if found:
        raise ValueError(" ".join(found))
