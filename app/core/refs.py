"""One way to read a reference a link carries (a sales order number, an RFQ number, a PO number, a draft purchase order's id), shared by /book, /search and the link builders."""
import re
import unicodedata
from typing import Optional

_PREFIX = re.compile(r"^(?:so|sales\s*order)\s*[-#:.]?\s*", re.I)


def norm_ref(value: object, so: bool = True) -> str:
    """A reference compared exactly: lower case, surrounding spaces and dashes taken off, and (only for a sales order, `so=True`) any number of leading "SO-" / "SO " / "SO#" prefixes. Punctuation INSIDE is
    kept, so "12.930" is not "12930" and PO "X-79576" is not PO "X79576". Empty when nothing is left ("", "SO-", "-")."""
    t = str(value or "").strip()
    if t and not re.fullmatch(r"[A-Za-z0-9 \-_./#:\u2013\u2014]+", t):
        return ""                                    # anything outside plain ASCII letters, digits and - _ . / is not a reference (never cleaned into one)
    t = t.replace("\u2013", "-").replace("\u2014", "-")
    while so:
        s2 = _PREFIX.sub("", t, count=1)
        if s2 == t:
            break
        t = s2
    return t.strip(" -_./#:").casefold()


def draft_id(value: object) -> Optional[int]:
    """The id in a draft purchase order's link form `draft-<id>`; None for any other form."""
    m = re.fullmatch(r"\s*draft-(\d{1,12})\s*", str(value or ""), re.I)
    return int(m.group(1)) if m else None


def draft_ref(po_id: object) -> str:
    return f"draft-{po_id}"


_OK = re.compile(r"^[A-Za-z0-9 \-_./#:]+$")


def check_ref(value: object) -> str:
    """A reference a link carries, checked as it arrives: after NFKC (and en/em dashes read as "-") it may only hold letters, digits, space and - _ . / . Anything else (a trailing "%", an accent, Arabic-Indic
    or Cyrillic look-alikes) is refused rather than quietly deleted, so a odd spelling never opens a real record. Returns the cleaned text; raises ValueError with a plain sentence."""
    t = unicodedata.normalize("NFKC", str(value or "")).replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-").strip()
    if t and not _OK.match(t):
        raise ValueError("A reference is letters, numbers and dashes only.")
    return t


def id_form(value: object) -> Optional[int]:
    """The id in a purchase order record's link form `id-<id>`; None for any other form."""
    m = re.fullmatch(r"\s*id-(\d{1,12})\s*", str(value or ""), re.I)
    return int(m.group(1)) if m else None


def po_form(value: object) -> Optional[str]:
    """The PO number in `po-<number>` (a purchase order found by its NUMBER only); None for any other form."""
    m = re.fullmatch(r"\s*po-(.+?)\s*", str(value or ""), re.I)
    return m.group(1) if m else None
