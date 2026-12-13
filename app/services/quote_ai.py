"""Help for the quote sheet from the vendor's and the forwarder's own words. Three things, none of which saves or sends anything:
1. read_vendor_quote: an editable PROPOSAL of the vendor quote's lines, freight, currency and lead time. The rules reader runs first; the free-tier model (Groq) reads it too when AI is on, and only
   through the masking provider (names, numbers and amounts are placeholders while it reads; they are put back here). Each line says where it came from. Nothing is saved: a person edits it and applies it.
2. forwarder_request: a DRAFT to the freight forwarder with the items' weights and the origin: no prices, no customer, no vendor name. A person approves it; nothing is sent.
3. Apply buttons for the sheet (freight and item defaults) are returned as actions for a person to press; this module never edits the sheet."""
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.config import settings
from app.core.audit import audit_log
from app.services import quote_inputs
from app.services.quote_sheet import NEEDS_CONFIRM


class QuoteAiError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


class _Line(BaseModel):
    description: str = Field(description="The item as the vendor describes it")
    quantity: str = Field(description="How many, digits only, copied exactly as written")
    unit_price: Optional[str] = Field(None, description="Price of one, copied exactly as written (placeholders such as [AMOUNT_1_ab12cd34] are copied as they are)")
    amount: Optional[str] = Field(None, description="Line amount, copied exactly as written (placeholders copied as they are)")
    weight_kg: Optional[str] = Field(None, description="Weight of one piece in kg, only if stated")
    origin_country: Optional[str] = Field(None, description="Country the item is made in, only if stated")


class VendorQuoteRead(BaseModel):
    items: List[_Line] = Field(default_factory=list)
    freight: Optional[str] = Field(None, description="Freight the vendor adds, copied as written, only if stated")
    currency: Optional[str] = Field(None, description="Three-letter currency code, only if stated")
    lead_time: Optional[str] = Field(None, description="Lead time as written, only if stated")
    total: Optional[str] = Field(None, description="The quote's total as written, only if stated")


_SYSTEM = ("You read a vendor's quotation and copy out what it says. Never guess or calculate a figure: copy it exactly as written, including any bracketed placeholder. "
           "Leave a field empty when the document does not state it. Every line item of the quotation is one entry in items; do not list totals, freight or tax as items.")


def _dec(v: Any) -> Optional[Decimal]:
    """The first plain number in a text ("$3,120.00" or "3,120.00\n2" both read 3120.00); None when there is none."""
    import re

    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(v or ""))
    try:
        return Decimal(m.group(0).replace(",", "")) if m else None
    except InvalidOperation:
        return None


def _ai_lines(text: str, user: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The model's reading (masked), or None with the reason when AI is off or unavailable."""
    if settings.AI_LOCAL_ONLY:
        return {"unavailable": "AI is switched off here (AI_LOCAL_ONLY), so only the rules read the text."}
    from app.services.ai import features
    from app.services.ai.providers import AIUnavailableError

    fenced, rule = features.fence(text[:12000])
    try:
        result, _sid = features._run("quote_read", "Vendor quote read", lambda p: p.structured(_SYSTEM + rule, fenced, VendorQuoteRead), input={"chars": len(text)},
                                     confidence=None, needs_review=True, actor=user.get("email", "system"))
    except AIUnavailableError as exc:
        return {"unavailable": str(exc)[:200] or "The AI could not be used just now."}
    except Exception as exc:  # noqa: BLE001 - a model trouble never blocks the rules' answer
        return {"unavailable": f"The AI could not read it ({type(exc).__name__})."}
    return {"read": result}


def read_vendor_quote(text: str, user: Dict[str, Any], sheet_id: Optional[int] = None) -> Dict[str, Any]:
    """An editable proposal from the pasted text. Never saved."""
    text = str(text or "")
    if not text.strip():
        raise QuoteAiError("Paste the vendor's quote text.")
    rules = quote_inputs.read_vendor_lines(text)
    freight = quote_inputs.read_freight(text)
    ai = _ai_lines(text, user)
    lines: List[Dict[str, Any]] = []
    source = "Read by the rules from the pasted text. Check every figure against the document."
    if ai and ai.get("read") is not None:
        r: VendorQuoteRead = ai["read"]
        for it in r.items[:100]:
            q, up, am = _dec(it.quantity), _dec(it.unit_price), _dec(it.amount)
            notes = []
            if q is None or q <= 0:
                notes.append("The quantity could not be read as a number.")
            if up is None and am is not None and q:
                up, notes = am / q, notes + ["The unit price was worked out from the amount."]
            if up is None:
                notes.append("No price could be read for this line.")
            if up is not None and am is not None and q and abs(q * up - am) > Decimal("0.02"):
                notes.append("The amount is not quantity x unit price.")
            lines.append({"description": " ".join(str(it.description).split())[:300], "quantity": f"{q:f}" if q is not None else str(it.quantity)[:20], "unit_cost": f"{up:f}" if up is not None else None,
                          "amount": f"{am:f}" if am is not None else None, "weight": it.weight_kg or None, "origin": (it.origin_country or None), "check": NEEDS_CONFIRM, "notes": notes, "read_by": "ai"})
        agree = {x["description"].casefold()[:20] for x in rules["lines"]}
        for ln in lines:
            ln["also_found_by_rules"] = ln["description"].casefold()[:20] in agree
        source = ("Read by the free AI (Groq) from the pasted text, with names, numbers and amounts hidden while it read; the figures were put back here. "
                  "Every figure needs a person's check against the document.")
    else:
        for x in rules["lines"]:
            lines.append({**x, "unit_cost": x["unit_cost"], "weight": None, "origin": None, "read_by": "rules"})
        if ai and ai.get("unavailable"):
            source += " " + ai["unavailable"]
    fr = freight.get("amount") if isinstance(freight, dict) else None
    out: Dict[str, Any] = {"proposal": True, "saved": False, "editable": True, "source": source, "lines": lines,
                           "freight": (ai["read"].freight if ai and ai.get("read") is not None and ai["read"].freight else fr), "currency": (ai["read"].currency if ai and ai.get("read") is not None else None),
                           "lead_time": (ai["read"].lead_time if ai and ai.get("read") is not None else None), "rules_check": {"lines": len(rules["lines"]), "warnings": rules["warnings"], "total": rules["total"]},
                           "freight_candidates": freight.get("candidates") if isinstance(freight, dict) else None, "check": NEEDS_CONFIRM if lines else None,
                           "message": "This is a proposal. Nothing was saved. Edit it, then apply it to the sheet."}
    if sheet_id:
        out["apply"] = {"label": "Put these items and the freight on the sheet", "method": "PATCH", "path": f"/api/v1/quote-sheets/{sheet_id}", "needs": "the person edits the proposal, then sends items and freight",
                        "role": "OPERATOR"}
    audit_log(action="QUOTE_READ_PROPOSED", resource_type="QUOTE_SHEET", resource_id=str(sheet_id or ""), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{len(lines)} line(s), by {'ai' if (ai and ai.get('read') is not None) else 'rules'}")
    return out


import unicodedata as _ud

_MONEY_WORDS = ("usd", "dollar", "buck", "budget", "markup", "margin", "tariff", "price", "cost", "pricing", "paid", "pay", "euro", "rmb", "yuan", "cny", "eur", "gbp", "cents", "profit", "rate card", "discount")


def _fold_text(value: Any) -> str:
    """NFKC (full-width letters become plain), invisible and control characters removed, spaces collapsed."""
    t = _ud.normalize("NFKC", str(value or ""))
    t = "".join(ch for ch in t if _ud.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn") or ch in " \t\n")
    return " ".join(t.split())


_GENERIC_NAME_WORDS = {"corporation", "company", "industries", "industrial", "supply", "systems", "welding", "international", "limited", "group", "holdings", "composites", "products", "services", "metals",
                       "manufacturing", "enterprises", "solutions", "equipment", "technologies", "materials", "ceramic", "ceramics", "steel", "plate", "mining", "marine", "america", "american", "global", "allied"}


def _name_word_in(text: str, names: List[str]) -> bool:
    """A distinctive word of a customer's or vendor's name (Starr, Zibo, Nibrock) used on its own."""
    import re

    words = {w.casefold() for n in names for w in re.findall(r"[A-Za-z]{5,}", str(n or ""))} - _GENERIC_NAME_WORDS
    return any(w in words for w in re.findall(r"[A-Za-z]{5,}", text.casefold()))


_CONFUSABLE = str.maketrans({"а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ѕ": "s", "ј": "j", "һ": "h", "ԁ": "d", "ԛ": "q", "ԝ": "w", "к": "k", "м": "m", "н": "h",
                             "т": "t", "в": "b", "ι": "i", "ο": "o", "α": "a", "ε": "e", "ν": "v", "υ": "u", "ρ": "p", "κ": "k", "τ": "t", "β": "b", "χ": "x", "η": "n", "ω": "w", "ɡ": "g", "ı": "i",
                             "0": "o", "1": "l", "3": "e", "$": "s", "5": "s"})


def _skeleton(value: Any) -> str:
    """Lower-case ASCII letters only: accents removed, look-alike Cyrillic/Greek/small-cap/modifier letters turned into their Latin twin, digits that stand in for letters turned into letters, and everything between letters
    (spaces, dots, dashes, zero-width marks) dropped. A name hidden in any of those ways shows up as the plain name."""
    t = _ud.normalize("NFKD", _fold_text(value)).casefold()
    t = "".join(ch for ch in t if not _ud.combining(ch)).translate(_CONFUSABLE)
    return "".join(ch for ch in t if "a" <= ch <= "z")


_BORING_LABELS = {"com", "net", "org", "biz", "info", "www", "mail", "email", "smtp", "mx", "test", "example", "invalid", "localhost", "inc", "llc", "ltd", "corp", "demo", "the", "and", "group"}
_FREE_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com", "me.com", "aol.com", "qq.com", "163.com", "126.com", "proton.me", "protonmail.com", "msn.com"}


def _customer_keys(names: Any) -> set:
    """The bare-letter forms of each name and of each distinctive word (4+ letters) of it."""
    import re

    keys = set()
    for n in names:
        whole = _skeleton(n)
        if len(whole) >= 4:
            keys.add(whole)
        for w in re.findall(r"[^\W\d_]{4,}", _fold_text(n)):
            k = _skeleton(w)
            if len(k) >= 4 and k not in _GENERIC_NAME_WORDS:
                keys.add(k)
    return keys


def _name_keys() -> set:
    """What a hidden customer or vendor name looks like once reduced to bare letters: each whole name, each distinctive word of it (4+ letters), and the name part of every known customer/vendor email domain."""
    import re

    from app.services import contact_book
    from app.services.coordination import blind

    keys = set()
    for n in list(blind.customer_names()) + list(blind.vendor_names()):
        whole = _skeleton(n)
        if len(whole) >= 4:
            keys.add(whole)
        for w in re.findall(r"[^\W\d_]{4,}", _fold_text(n)):
            k = _skeleton(w)
            if len(k) >= 4 and k not in _GENERIC_NAME_WORDS:
                keys.add(k)
    for addr in set(contact_book.vendor_addresses()) | set(contact_book.customer_addresses()):
        dom = addr.rsplit("@", 1)[-1]
        if dom in _FREE_MAIL:
            continue
        for label in dom.split("."):
            for part in {label, *label.split("-")}:
                k = _skeleton(part)
                if len(k) >= 4 and k not in _BORING_LABELS and k not in _GENERIC_NAME_WORDS:
                    keys.add(k)
    return keys


_CURRENCY = {"usd", "dollar", "dollars", "buck", "bucks", "euro", "euros", "eur", "gbp", "rmb", "yuan", "cny", "cents", "cent", "quid", "rupee", "rupees", "peso", "pesos", "franc", "francs", "franken", "dolar", "dolares",
             "grand", "lakh", "crore", "hundred", "thousand", "million", "billion", "percent", "pct"}
_NOTE_WORDS = set("""a an and or the to from for by via at on in of with without please thanks thank you we our us it is are be can could would need needs needed require required ready available
 ship ships shipping shipment shipments pickup pick up deliver delivery door dock port ports airport sea air ocean road rail truck ltl ftl fcl lcl container containers pallet pallets crate crates box boxes carton cartons
 skid skids bundle bundles weight weights dimension dimensions size sizes gross net about approx approximately around around max maximum min minimum date dates before after between until
 week weeks day days business working cut off hs code customs clearance liftgate loading unloading fragile heavy stackable non hazardous no not yes only also all any
 pcs pc piece pieces unit units set sets kg kgs g lb lbs oz t ton tons tonne tonnes cm mm m ft in inch inches l cbm
 exw fob cif cfr ddp dap fca fas incoterm incoterms freight forwarder quote quotation request transit time covers cover include including included
 mon tue wed thu fri sat sun monday tuesday wednesday thursday friday saturday sunday jan feb mar apr may jun jul aug sep sept oct nov dec january february march april june july august september october november december
 north south east west united states usa us canada mexico china europe asia first second third last next this that these those will would should may must if when where which what who how
 contact call tell let know us thanks regards hello hi dear
 palletised palletized pallet packed packing packaged packaging crated crating wooden wood loose stretch wrapped strapped banded temperature controlled insured insurance residential commercial appointment collect collection
 origin destination factory warehouse terminal depot yard consolidated consolidation partial full load loads part parts lot lots order orders item items goods cargo kgs lbs stack stacked flat upright tail lift forklift
 eta etd quote quoted quoting reply send sent email asap soon today tomorrow morning afternoon early late flexible tentative confirmed""".split())
_NOTE_PUNCT = set(".,;:()-/!'\"")
_LETTERS_BETWEEN_DIGITS = None


_UNITS = set("kg kgs g lb lbs oz t ton tons tonne tonnes cm mm m ft in inch inches l cbm pcs pc piece pieces unit units pallet pallets crate crates box boxes carton cartons skid skids bundle bundles set sets day days week weeks".split())


def _real_date(y: int, m: int, d: int) -> bool:
    from datetime import date, timedelta

    try:
        x = date(y, m, d)
    except ValueError:
        return False
    today = date.today()
    return today - timedelta(days=366) <= x <= today + timedelta(days=731)


def _contact_words() -> set:
    """Words of every person and company in the contact book (4+ letters), so a name cannot ride in as a "place"."""
    import re

    from app.core.database import SessionLocal
    from app.models.db_models import VendorContactDB

    out = set()
    try:
        with SessionLocal() as db:
            for c in db.query(VendorContactDB.name, VendorContactDB.company).limit(20000):
                out |= {w.casefold() for v in c for w in re.findall(r"[A-Za-z]{4,}", str(v or ""))}
    except Exception:  # noqa: BLE001 - the contact book is a help here, the place list is the gate
        pass
    return out - _GENERIC_NAME_WORDS


def _safe_note(value: Any, what: str, limit: int) -> str:
    """A free note to a forwarder says only what shipping needs: sizes, weights, quantities, real dates, and ports or cities from the place list (app/services/places.py). It is checked against a short list of allowed
    words, so a price in any language, a spelled-out number, a bare number, a name, an address, a link or an encoded blob has nowhere to go. Raises QuoteAiError with a plain message."""
    import re

    from app.services import places

    bad = QuoteAiError(f"{what} can only have sizes, weights, quantities, dates and places. Keep the note to sizes, weights, dates and places, and leave out prices, names, emails, phone numbers and links.")
    not_listed = QuoteAiError("Name the port or city from the list, or leave it out: the forwarder will ask.")
    if isinstance(value, str) and any(ord(ch) > 127 and _ud.category(ch) not in ("Cf", "Mn") for ch in value):
        raise bad                                                           # look-alike or foreign letters, full-width forms and the like
    t = _fold_text(value)[:limit]
    if not t:
        return ""
    raw = t
    _skeleton_hit(raw, what)

    def _iso(m):
        return " DATE " if _real_date(int(m.group(1)), int(m.group(2)), int(m.group(3))) else " \u0001 "

    t = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", _iso, t)                    # a REAL date in a sane window is allowed; a date-shaped price is not
    if "\u0001" in t:
        raise bad

    def _dm(m):
        import calendar

        a, b = int(m.group(1)), int(m.group(2))
        ok = lambda d, mo: 1 <= mo <= 12 and 1 <= d <= calendar.monthrange(2028, mo)[1]          # a real calendar day (29 Feb allowed)
        return " DATE " if (ok(a, b) or ok(b, a)) and not m.group(3) else " \u0001 "

    t = re.sub(r"\b(\d{1,2})/(\d{1,2})(/\d{2,4})?\b", _dm, t)               # day/month as a pair; anything else of that shape is refused
    if "\u0001" in t:
        raise bad
    if t.count(" DATE ") > 3:
        raise bad                                                           # a few dates only: many would spell out a figure
    t = re.sub(r"(?<=\d)\s*[xX*]\s*(?=\d)", " by ", t)                    # 120 x 80 x 100 cm
    nums = re.findall(r"\d+(?:[.,]\d+)*", t.replace(" DATE ", " "))
    chains = re.findall(r"\d+(?:[.,]\d+)*(?:\s+by\s+\d+(?:[.,]\d+)*)*", t.replace(" DATE ", " "))
    if len(nums) > 6 or len(chains) > 4 or any(c.count(" by ") > 2 for c in chains):
        raise bad                                                           # at most 6 numbers, 4 measures, 3 terms in a dimension chain
    if re.search(r"\d[\s.,/-]+\d", t.replace(" DATE ", " ")):
        raise bad                                                           # numbers side by side look like a phone number
    toks = re.findall(r"[A-Za-z]+|\d+(?:[.,]\d+)*|\S", t)
    contacts = _contact_words()
    prev_num = False
    for i, tok in enumerate(toks):
        if tok[0].isdigit():
            if re.fullmatch(r"\d{1,4}(?:[.,]\d)?", tok) is None:
                raise bad
            if len(re.sub(r"\D.*", "", tok)) >= 3:                          # a 3 or 4 digit number must be a measure: its unit follows (120 by 80 by 100 cm), and nothing price-like leads into it
                if i and toks[i - 1].isalpha() and toks[i - 1].casefold() not in ("about", "approx", "approximately", "around", "weight", "gross", "net", "size", "dimensions", "dimension", "length", "width", "height", "of", "is", "are", "by", "at") and toks[i - 1].casefold() not in _UNITS:
                    raise bad
                j = i + 1
                while j + 1 < len(toks) and toks[j].casefold() == "by" and toks[j + 1][0].isdigit():
                    j += 2
                if j >= len(toks) or toks[j].casefold() not in _UNITS:
                    raise bad
            prev_num = True
            continue
        if tok.isalpha():
            low = tok.casefold()
            if low in contacts and not places.is_place_word(low):
                raise bad
            if low in ("total", "each", "per") and i and toks[i - 1].casefold() in _UNITS:
                prev_num = False
                continue                                                    # "1200 kg total", "800 kg each": only straight after a unit
            if low in ("by", "date") or low in _NOTE_WORDS and (len(low) > 1 or (prev_num and low in ("m", "g", "t", "l"))) and low not in _CURRENCY:
                prev_num = False
                continue
            if low in _CURRENCY or low in ("k", "m") and not prev_num or any(w.replace(" ", "") in low for w in _MONEY_WORDS):
                raise bad
            if places.is_place_word(low) and len(low) >= 2:
                prev_num = False
                continue
            if len(tok) >= 3 and (tok.isupper() and len(tok) <= 5 or tok[0].isupper() and tok[1:].islower()) and len(tok) <= 20:
                raise not_listed                                           # a capitalised word that is not a listed place or port code
            raise bad
        if tok in _NOTE_PUNCT or tok == "DATE":
            prev_num = False
            continue
        raise bad
    return " ".join(raw.split())


def _skeleton_hit(text: str, what: str) -> None:
    """A customer's or a vendor's name (or its web or email domain) hidden by spacing, dots, look-alike letters, a plural or a missing space."""
    sk = _skeleton(text)
    if any(k in sk for k in _name_keys()):
        raise QuoteAiError(f"{what} has a customer's or a vendor's name. A forwarder is told only what is shipping, its weight and where from: take that out.")


def _safe_text(value: Any, what: str, limit: int, words: bool) -> str:
    """The firewall for item descriptions that go to a forwarder (words=False), and for the free note (words=True, which uses the allowed-words check). No amount, currency, spelled-out amount, email address, phone
    number, long number, or the name of a customer or a vendor, however it is spaced or disguised. Raises QuoteAiError."""
    import re

    from app.services.coordination import blind

    if words:
        return _safe_note(value, what, limit)
    t = _fold_text(value)[:limit]
    if not t:
        return ""
    digits = re.sub(r"\D", "", t)
    problems = []
    if re.search(r"[$€£¥]|@|\b\d{1,3}(?:,\d{3})+\b|\d+\.\d{2}(?!\d)", t) or re.search(r"[A-Za-z0-9._%+-]+\s*(?:@|\(at\)|\[at\]|\bat\b)\s*[A-Za-z0-9-]+\s*(?:\.|\(dot\)|\[dot\]|\bdot\b)\s*[a-z]{2,}", t, re.I):
        problems.append("an amount or an email address")
    if re.search(r"\d{4,}", re.sub(r"(?<=\d)[\s,.-](?=\d)", "", t)) or len(digits) >= 7 and re.search(r"\d[\d\s().+-]{5,}\d", t):
        problems.append("a long number or a phone number")
    toks = set(re.findall(r"[a-z]+", _ud.normalize("NFKD", t).casefold().translate(_CONFUSABLE)))
    if toks & _CURRENCY or re.search(r"[\u3400-\u9fff\u3040-\u30ff\u0600-\u06ff\u0400-\u04ff]\s*(?:元|円|ドル|美元|块|₽|руб)", t) or re.search(r"\d\s*[千万億]", t):
        problems.append("an amount in words")
    names = list(blind.customer_names()) + list(blind.vendor_names())
    if blind.found(t, names) or _name_word_in(t, names) or any(k in _skeleton(t) for k in _name_keys()):
        problems.append("a customer's or a vendor's name")
    if problems:
        raise QuoteAiError(f"{what} has {', '.join(problems)}. A forwarder is told only what is shipping, its weight and where from: take that out.")
    return t


def _forwarder_address(to: Any) -> str:
    """ONE plain external forwarder address. Never a vendor's or a customer's (the mailbox, its dotted or +tagged forms, or ANY address at the same domain, a parent or a sub domain), an accounts address, or Allied's own."""
    from app.services import contact_book, master_vendors
    from app.config import settings as _s

    if not isinstance(to, str):
        raise QuoteAiError("Give the forwarder's email address as a plain address (name@company.com).")
    addr = _fold_text(to)
    if not contact_book.valid_address(addr):
        raise QuoteAiError("Give the forwarder's email address as a plain address (name@company.com).")
    mb = contact_book.mailbox(addr)
    local, _, domain = mb.partition("@")
    own = str(getattr(_s, "EMAIL_FROM", "") or "").rsplit("@", 1)[-1].casefold()
    if master_vendors.is_internal({"email": mb}) or domain == "alliedweldingsystems.com" or domain.endswith(".alliedweldingsystems.com") or (own and (domain == own or domain.endswith("." + own))):
        raise QuoteAiError("That is one of Allied's own addresses, not a freight forwarder's.")

    def _flat(m: str) -> str:
        loc, _, dom = m.partition("@")
        return (loc.replace(".", "") if dom in ("gmail.com", "googlemail.com") else loc) + "@" + dom

    def _same_company(m: str) -> bool:
        d = m.rsplit("@", 1)[-1]
        return d not in _FREE_MAIL and domain not in _FREE_MAIL and (d == domain or domain.endswith("." + d) or d.endswith("." + domain))

    for kind, known in (("vendor", contact_book.vendor_addresses()), ("customer", contact_book.customer_addresses())):
        if mb in known or _flat(mb) in {_flat(k) for k in known} or any(_same_company(k) for k in known):
            raise QuoteAiError(f"That address belongs to a {kind} (or to someone at the same company). Freight is asked of the forwarder, never of a {kind}.")
    if domain not in _FREE_MAIL and any(k in _skeleton(domain.rsplit(".", 1)[0]) for k in _name_keys()):
        raise QuoteAiError("That address is at a customer's or a vendor's company. Freight is asked of the forwarder, never of them.")
    return addr


def forwarder_request(sheet_id: int, to: Any, user: Dict[str, Any], note: Any = "") -> Dict[str, Any]:
    """A DRAFT to the freight forwarder asking for a freight price, with each item's weight. No price, no customer, no vendor name. Waits for a person's approval; nothing is sent."""
    import re

    from app.models.db_models import LandedCostSheetDB
    from app.core.database import SessionLocal
    from app.services.assistant import agent
    from app.services.assistant.tools import TOOLS
    from app.services.coordination import blind

    with SessionLocal() as db:
        row = db.get(LandedCostSheetDB, sheet_id)
        body = row.lines if row is not None else None
        if not isinstance(body, dict) or body.get("kind") != "quote_sheet":
            raise QuoteAiError("No such quote sheet.", 404)
        items = [i for i in body.get("items", []) if isinstance(i, dict)]
        job_id, rfq_id = row.job_id, row.rfq_id
    addr = _forwarder_address(to)
    text = _safe_text(note, "The note", 400, words=True)
    lines, missing, total_kg = [], [], Decimal(0)
    for n, it in enumerate(items, 1):
        qty, w = _dec(it.get("quantity")), _dec(it.get("weight"))
        desc = " ".join(str(it.get("description") or "").split())[:120]
        if not desc:
            continue
        desc = _safe_text(desc, f"Item {n}'s description", 120, words=False)
        if w is None or w <= 0:
            missing.append(n)
            lines.append(f"{n}. {desc}: {qty or '?'} pcs, weight not known yet")
        else:
            total_kg += w * (qty or 1)
            lines.append(f"{n}. {desc}: {qty or '?'} pcs, {w:f} kg each")
    if not lines:
        raise QuoteAiError("The sheet has no items to ask freight for.")
    origins = sorted({str(i.get("origin") or "").strip() for i in items if str(i.get("origin") or "").strip() and str(i.get("origin")).strip().upper() not in ("US", "USA")})
    text_lines = ["Hello,", "", "Could you please quote the freight for the following goods?", ""] + lines + [""]
    text_lines.append(f"Total weight about {total_kg.quantize(Decimal('0.1')):f} kg." if total_kg else "Weights are not all known yet; we will send them as soon as we have them.")
    text_lines.append("Coming from: " + (", ".join(origins) if origins else "the vendor (origin to follow)") + ". Going to: Allied Welding Systems, United States.")
    if text:
        text_lines += ["", text]
    text_lines += ["", "Please include in your reply: the freight amount, the transit time, and what the quote covers (port, customs, inland).", "", "Thank you,", "Allied Welding Systems"]
    names = list(blind.customer_names())
    body_text = "\n".join(text_lines)
    if any(n and n.casefold() in body_text.casefold() for n in names):
        raise QuoteAiError("The draft would name a customer. Take the name out of the item descriptions first.")
    args = {"to": addr, "subject": "Freight quote request - Allied Welding Systems", "body": body_text, "_audience": "forwarder"}
    try:
        action = agent._propose(TOOLS["send_email"], args, user)
    except ValueError as exc:
        raise QuoteAiError(str(exc) or "That draft was refused.")
    audit_log(action="FORWARDER_REQUEST_DRAFTED", resource_type="QUOTE_SHEET", resource_id=str(sheet_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"to {addr[:80]}, {len(lines)} item(s)")
    return {"drafted": True, "action_id": action["id"], "to": addr, "subject": args["subject"], "total_weight_kg": f"{total_kg:f}" if total_kg else None, "items_without_weight": missing,
            "message": "Draft saved for a manager's approval. Nothing was sent." + (f" Items {', '.join(map(str, missing))} have no weight yet." if missing else "")}


_ITEM = __import__("re").compile(r"(?im)^\s*(?:item\s*\d+\s*[-:.]?\s*|[-*]\s*|\d+[.)]\s+)?(\d{1,5})\s*(?:x|pcs?|pieces?|ea|each|units?|sets?)\b\.?\s*[-:]?\s*(.{4,200})$")


def read_request(text: str, attachments: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """What a customer's request says it wants, read by RULES only (never a guess). Three shapes arrive: an email with a PDF (its text lists items), an email that is only an inquiry, and drawings with a plain
    explanation. Item lines (a quantity and a description) are suggested, each for a person to confirm. When there is nothing to read, it says so and tells the person to type the items in; a vendor
    request can still be drafted from the request's own words."""
    parts = [str(text or "")[:20000]]
    names: List[str] = []
    for a in (attachments if isinstance(attachments, list) else [])[:10]:
        if isinstance(a, dict):
            names.append(str(a.get("name") or "")[:120])
            parts.append(str(a.get("text") or "")[:20000])
    whole = "\n".join(parts)
    items = []
    for m in _ITEM.finditer(whole):
        qty, desc = int(m.group(1)), " ".join(m.group(2).split())
        if qty > 0 and sum(ch.isalpha() for ch in desc) >= 4:
            items.append({"quantity": str(qty), "description": desc[:300], "check": NEEDS_CONFIRM})
    drawings = [n for n in names if n.lower().rsplit(".", 1)[-1] in ("dwg", "dxf", "pdf", "step", "stp", "png", "jpg", "jpeg")]
    shape = "email_with_list" if items and any(a for a in names) else "email_with_items" if items else "drawings_with_explanation" if drawings else "bare_inquiry"
    out: Dict[str, Any] = {"shape": shape, "items": items[:100], "drawings": drawings, "saved": False}
    if items:
        out["message"] = f"{len(items)} item line(s) were read. Check each against the request."
    else:
        out["nothing_to_read"] = True
        out["message"] = ("Nothing to read here: the drawings are not text, so type the items in from them. The words can still start a vendor request." if drawings
                          else "Nothing to read here: there is no item list in this request. Type the items in.")
        out["can_draft_vendor_request"] = True
    audit_log(action="REQUEST_READ", resource_type="RFQ", resource_id="", actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{shape}, {len(items)} item(s)")
    return out
