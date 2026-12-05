"""What a hosted AI may see. Before any text goes to Groq (or any hosted model), the names, numbers and amounts that identify Allied's customers,
vendors and prices are swapped for placeholders ([CUSTOMER_1_a3f9], [AMOUNT_2_a3f9]); the answer is put back together locally. The model never learns who
the customer is, what a part costs, or what the payment terms are, and it can still write a sentence that makes sense ("send [CUSTOMER_1_a3f9] the date").

Rules:
- A name is found the way the blind-shipment check finds it: ignoring case, accents, look-alike letters, invisible characters and punctuation.
- Every placeholder carries a random four-character mark made fresh for each call. Text typed by a person or planted in an email can not know it, so only a
  placeholder WE made in this call is ever put back, however the typed one is disguised.
- Any number with four or more digits is hidden (a year next to a month or in a date stays), money in every common written shape, percentages, payment terms,
  order, tracking, heat and part numbers, emails, phones, street addresses, ZIP codes, and the customer's contact people.
- After masking, a SEPARATE stricter check looks at the result; if it finds anything that looks like a name, amount or identifier, nothing is sent
  (AIUnavailableError with a plain sentence). That check shares no patterns with the masker, so what the masker misses it can still stop.
- Images and audio cannot be masked; they follow the caller's own checks (see AI_SEND_IMAGES).
This module sends nothing and stores nothing; the map between placeholder and original lives for one call only."""
import logging
import re
import secrets
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger("allied_bridge")

_KINDS = ("CUSTOMER", "VENDOR", "EMAIL", "PHONE", "AMOUNT", "PERCENT", "TERMS", "ORDER", "PART", "ADDRESS", "PERSON")
_KIND_RE = "|".join(_KINDS)
_FORGED = re.compile(r"\[\s*(?:" + _KIND_RE + r")_\d+(?:_[0-9a-z]{2,8})?\s*\]", re.I)            # a placeholder-looking thing in the INPUT
_OURS = re.compile(r"\[(" + _KIND_RE + r")_(\d+)_([0-9a-f]{8})\]", re.I)                 # a 32-bit mark: guessing it takes billions of tries

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_NUMWORD = (r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|"
            r"sixty|seventy|eighty|ninety|hundred|thousand|million|billion|and|a)")
_SEP = r"[ .,   ']"

_EMAIL = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\w.])(?:\+\d[\d\s().-]{7,}\d|(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4})(?![\w])")
_ZIP = re.compile(r"\b[A-Z]{2}[ ,]+\d{5}(?:-\d{4})?\b")
_STREET = re.compile(r"(?i)\b\d{1,6}\s+(?:[A-Za-z0-9.'-]+\s+){0,4}(?:street|st|avenue|ave|road|rd|highway|hwy|boulevard|blvd|drive|dr|lane|ln|way|court|ct|parkway|pkwy|suite|ste)\b\.?")
_JSON_AMOUNT = re.compile(r"(?i)\"[^\"]*(?:cost|price|revenue|expense|margin|total|amount|balance|deposit|fee|freight|tax|worth|paid)[^\"]*\"\s*:\s*(-?\d[\d.]*)")
_MONEY_WORD = re.compile(r"(?i)(?<![a-z])(?:price|cost|costs|total|amount|deposit|balance|fee|fees|charge|charges|freight|markup|margin|quote[ds]?\s+at|worth|paid|owe[sd]?)\"?"
                         r"(?:[\s:=\"'-]{0,4}|(?:\s+(?:is|was|of|at|about|around|roughly|approx\.?|approximately|nearly|almost|over|under|only)){1,2}\s+)[$€£¥]?\s*(\d[\d,]*(?:\.\d+)?)")   # only the number is hidden
_MONEY = re.compile(
    r"(?i)(?:[$€£¥]\s*\d[\d.,\s]*\d(?:\s*(?:k|m|mio|million|thousand)\b)?|[$€£¥]\s*\d"
    r"|\b(?:usd|cad|cny|rmb|eur|gbp|us\$)\s*(?:\d[\d.,\s]*\d|\d)"
    r"|\d[\d.,\s]*\s*(?:usd|cad|cny|rmb|eur|gbp|dollars|bucks)\b"
    r"|(?<![\w.])\d+(?:[.,]\d+)?\s?(?:k|m|mio|million|thousand|hundred)\b(?:\s*(?:usd|cad|eur|cny|rmb|gbp|dollars|bucks))?"
    r"|(?<![\d])\d{1,3}(?:" + _SEP + r"\d{3})+(?:[.,]\d{1,2})?(?![\d])"
    r"|(?<![\d.,])\d+[.,]\d{2}(?![\d.,]))")
_NUMWORDS_MONEY = re.compile(r"(?i)\b(?:" + _NUMWORD + r"[\s-]+){1,6}(?:hundred|thousand|million|billion|dollars?|bucks|usd)\b")
_BIGNUM = re.compile(r"(?<![\w.-])\d{4,}(?![\w-])")
_NW = _NUMWORD + r"(?:[\s-]+" + _NUMWORD + r"){0,3}"
_PERCENT = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?\s?%|(?i:\b(?:\d+(?:[.,]\d+)?|" + _NW + r")[\s-]*(?:percent|per\s?cent|pct)\b)")           # "37%", "37 percent", "thirty-seven per cent"
_TERMS = re.compile(r"(?i)\bnet\s*\d+(?:\s*days)?\b|\b\d{1,3}(?:\s*/\s*\d{1,3}){1,3}\b"            # "Net 150", "30/50/20" (a split of 100 only: "11/24" is a date and stays readable)
                    r"|\bnet\s+" + _NW + r"\b|\b(?:\d+|" + _NW + r")\s+days?\s+net\b"                      # "net thirty", "thirty days net"
                    r"|\b(?:half|a third|one third|a quarter|one quarter|two thirds|three quarters)\s+(?:up\s?front|deposit|down|now|in advance|on order)\b"
                    r"|\b(?:deposit|up\s?front|down payment)\b[^.\n]{0,20}\b(?:half|third|quarter)\b")
_SIGNOFF = re.compile(r"(?im)^[ \t>]*(?:regards|best regards|kind regards|warm regards|thanks|thank you|many thanks|sincerely|cheers|best|from|to|cc|bcc|sent by|signed)[ \t]*[,:]?[ \t]*\n?[ \t]*"
                      r"([A-Z][a-z'’-]+(?:[ \t]+[A-Z][a-z'’-]+){1,2})\b")                                          # a person who signs or is named in a header line, even if not in the master list
_ORDER = re.compile(r"(?i)\b(?:po|p\.o\.|so|s\.o\.|rfq|quote|invoice|inv|order|orders|sales order|purchase order|bol|awb|container|tracking)\s*(?:no\.?|number|num|#)?\s*[-#:]?\s*#?\s*"
                    r"([a-z]{0,3}(?:\d{3,}(?:\s\d{2,})*|\d{1,6}[-./]\d{1,6}(?:[-./]\d{1,6})*)[\w-]*(?:\s*(?:,|and|&|/|or)\s*[a-z]{0,3}\d{3,}[\w-]*)*)")      # only the numbers are hidden, the word stays; "orders 45009 and 45010" hides both
_TRACKING = re.compile(r"\b1Z[0-9A-Z]{16}\b")
_HEAT = re.compile(r"(?i)\b(?:heat|lot|batch|coil|serial|mtr|cert)\s*(?:no\.?|number|num|#)?\s*[:#]?\s*((?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{3,})\b")
_PART = re.compile(r"\b(?=[A-Z0-9-]*[A-Z])(?=[A-Z0-9-]*\d)[A-Z0-9]{2,}(?:-[A-Z0-9]+)+\b|\b[A-Z]{1,4}\d{3,}[A-Z0-9]*\b")
# order matters: structured identifiers first, then amounts, then the broad four-digit net
_PATTERNS = (("PERSON", _SIGNOFF), ("PHONE", _PHONE), ("ORDER", _ORDER), ("ORDER", _TRACKING), ("PART", _HEAT), ("TERMS", _TERMS), ("PERCENT", _PERCENT), ("ADDRESS", _ZIP), ("ADDRESS", _STREET),
             ("AMOUNT", _JSON_AMOUNT), ("AMOUNT", _NUMWORDS_MONEY), ("AMOUNT", _MONEY), ("PART", _PART), ("AMOUNT", _BIGNUM), ("AMOUNT", _MONEY_WORD))
_OWN = {"allied", "welding", "systems", "allied welding systems"}
_LEGAL = {"limited", "corporation", "company", "partners", "holdings", "enterprises", "incorporated"}


def _year_in_context(text: str, start: int, end: int) -> bool:
    """A four-digit number that is a year: 1990 to 2039, next to a month name, or inside a date (11/24/2026, 2026-11-24)."""
    s = text[start:end]
    if not (len(s) == 4 and s.isdigit() and 1990 <= int(s) <= 2039):
        return False
    before, after = text[max(0, start - 12):start], text[end:end + 4]
    return bool(re.search(_MONTH + r"\s*\d{0,2},?\s*$", before, re.I) or re.search(r"[/-]\s*$", before) or re.match(r"[/-]\d", after)) or bool(re.search(r"(?i)\b(?:in|since|year|rev)\s*$", before))


def _fold_map(text: str) -> Tuple[str, List[int]]:
    """The text folded for matching (lower case, accents gone, look-alike letters as Latin, invisible characters dropped, every run of punctuation one
    space), and for each folded character the index it came from in the original."""
    from app.services.coordination.jobs import _GREEK_CAPITALS, _LOOKALIKE

    out: List[str] = []
    idx: List[int] = []
    for i, ch in enumerate(str(text)):
        for c in unicodedata.normalize("NFKD", ch.translate(_GREEK_CAPITALS)).casefold():
            if unicodedata.category(c) == "Cf" or unicodedata.combining(c):
                continue
            c = _LOOKALIKE.get(c, c)
            if c.isalnum():
                out.append(c)
                idx.append(i)
            elif not out or out[-1] != " ":
                out.append(" ")
                idx.append(i)
    return "".join(out), idx


def _names_and_aliases() -> Tuple[List[str], List[str]]:
    """(customers, vendors), each with the aliases the entity matcher knows for them and, for customers, their contact people."""
    from app.core.container import get_entity_matcher
    from app.services.coordination import blind

    customers, vendors = list(blind.customer_names()), list(blind.vendor_names())
    try:
        m = get_entity_matcher()
        for c in m.customers_cache.values():
            contact = str(c.get("contact_name") or "").strip()
            if contact:
                customers.append(contact)
        c_ids = {str(k).upper() for k in m.customers_cache}
        v_ids = {str(k).upper() for k in m.vendors_cache}
        c_names = {n.upper() for n in customers}
        v_names = {n.upper() for n in vendors}
        for alias, target in (m.alias_dict or {}).items():
            t = str(target).upper()
            if t in c_ids or t in c_names:
                customers.append(str(alias))
            elif t in v_ids or t in v_names:
                vendors.append(str(alias))
    except Exception:  # noqa: BLE001 - aliases are a help; the names themselves are still masked
        logger.warning("masking: could not read the alias list", exc_info=True)
    return sorted(set(n for n in customers if n)), sorted(set(n for n in vendors if n))


class Masker:
    """One call's masking: mask() before sending, unmask() on what comes back. Not shared between calls."""

    def __init__(self, customers: Optional[Iterable[str]] = None, vendors: Optional[Iterable[str]] = None):
        if customers is None or vendors is None:
            c, v = _names_and_aliases()
            customers = c if customers is None else customers
            vendors = v if vendors is None else vendors
        self.customers = [str(n) for n in customers if str(n or "").strip()]
        self.vendors = [str(n) for n in vendors if str(n or "").strip()]
        self.salt = secrets.token_hex(4)                          # eight hex characters, new for every call
        self.map: Dict[str, str] = {}
        self._by_value: Dict[Tuple[str, str], str] = {}
        self._counts: Dict[str, int] = {}

    # -------------------------------------------------------------- placeholders
    def _token(self, kind: str, original: str) -> str:
        key = (kind, original)
        if key in self._by_value:
            return self._by_value[key]
        n = self._counts.get(kind, 0) + 1
        self._counts[kind] = n
        tok = f"[{kind}_{n}_{self.salt}]"
        self._by_value[key] = tok
        self.map[tok.upper()] = original
        return tok

    @staticmethod
    def _defuse(text: str) -> str:
        """A placeholder-looking thing already in the text becomes parentheses. (It could not be put back anyway: it lacks this call's mark.)"""
        return _FORGED.sub(lambda m: "(" + m.group(0).strip("[] ") + ")", text)

    # -------------------------------------------------------------- names
    def _name_spans(self, text: str, names: List[str]) -> List[Tuple[int, int, str]]:
        from app.services.coordination import blind

        spans: List[Tuple[int, int, str]] = []
        folded, idx = _fold_map(text)
        squashed = folded.replace(" ", "")
        sq_idx = [idx[i] for i, c in enumerate(folded) if c != " "]
        for name in names:
            if blind._fold(name) in _OWN:
                continue
            spans.extend(fuzzy_spans(folded, idx, name))                          # a misspelling or sound-alike of the name
            variants = list(blind._variants(name))
            words = blind._fold(name).split()
            if len(words) >= 2:
                for w in words:
                    if len(w) >= 5 and w not in blind._STOP_FIRST and w not in _OWN and w not in _LEGAL:
                        variants.append((w, 0))                    # any distinctive word of a name alone ("Starr") still points to the customer
            for variant, floor in variants:
                flat = variant.replace(" ", "")
                need = floor if (floor and floor < 4) else 4
                if not variant or variant in _OWN or len(flat) < need:
                    continue
                pat = re.compile(r"(?<![a-z0-9])" + re.escape(variant) + r"(?![a-z0-9])")
                for m in pat.finditer(folded):
                    spans.append((idx[m.start()], idx[m.end() - 1] + 1, name))
                if len(flat) >= 8:                                              # a long name written with its letters spread out
                    start = 0
                    while True:
                        k = squashed.find(flat, start)
                        if k < 0:
                            break
                        spans.append((sq_idx[k], sq_idx[k + len(flat) - 1] + 1, name))
                        start = k + len(flat)
        return spans

    def _replace_spans(self, text: str, spans: List[Tuple[int, int, str]], kind: str) -> str:
        tokens = self._token_spans(text)
        spans = [s for s in spans if not any(s[0] < b and a < s[1] for a, b in tokens)]
        if not spans:
            return text
        spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
        merged: List[List[Any]] = []
        for a, b, name in spans:
            if merged and a <= merged[-1][1]:
                if b > merged[-1][1]:
                    merged[-1][1] = b
                continue
            merged.append([a, b, name])
        out, last = [], 0
        for a, b, name in merged:
            out.append(text[last:a])
            out.append(self._token(kind, text[a:b]))
            last = b
        out.append(text[last:])
        return "".join(out)

    @staticmethod
    def _hit(kind: str, pat, m, text: str) -> Optional[Tuple[int, int]]:
        """The part of a match to hide, or None when it is not what the pattern is for (a date that looks like a payment split, a year)."""
        if kind == "TERMS" and "/" in m.group(0) and not m.group(0).lower().startswith("net"):
            if sum(int(x) for x in re.findall(r"\d+", m.group(0))) != 100:
                return None
        span = (m.start(1), m.end(1)) if pat.groups else (m.start(), m.end())
        if pat is _BIGNUM and _year_in_context(text, span[0], span[1]):
            return None
        return span

    @staticmethod
    def _token_spans(text: str) -> List[Tuple[int, int]]:
        return [(m.start(), m.end()) for m in _TOKEN_INSIDE.finditer(text)]

    def _sub(self, kind: str, pat, text: str) -> str:
        out, last = [], 0
        tokens = self._token_spans(text)                         # a placeholder we already made (its mark can hold digits) is never masked again, even in part
        for m in pat.finditer(text):
            span = self._hit(kind, pat, m, text)
            if span is None or span[0] < last or any(span[0] < b and a < span[1] for a, b in tokens):
                continue
            out += [text[last:span[0]], self._token(kind, text[span[0]:span[1]])]
            last = span[1]
        out.append(text[last:])
        return "".join(out)

    # -------------------------------------------------------------- public
    def mask(self, text: Any) -> str:
        t = self._defuse(str(text or ""))
        t = self._sub("EMAIL", _EMAIL, t)                                        # emails first: a vendor's address holds its name
        t = self._replace_spans(t, self._name_spans(t, self.customers), "CUSTOMER")
        t = self._replace_spans(t, self._name_spans(t, self.vendors), "VENDOR")
        for kind, pat in _PATTERNS:
            t = self._sub(kind, pat, t)
        return t

    def unmask(self, text: Any) -> Any:
        if not isinstance(text, str):
            return text
        return _OURS.sub(lambda m: self.map.get(m.group(0).upper(), m.group(0)), text)

    def unmask_value(self, value: Any) -> Any:
        """Every string inside a dict, list or tuple, put back."""
        if isinstance(value, str):
            return self.unmask(value)
        if isinstance(value, dict):
            return {k: self.unmask_value(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.unmask_value(v) for v in value]
        if isinstance(value, tuple):
            return tuple(self.unmask_value(v) for v in value)
        return value

    def leftovers(self, masked: str) -> List[str]:
        """What is STILL in already-masked text and should not be. Written separately from mask(): a known name, an email, a phone number, a run of four or more digits
        (a year in a date excepted), a decimal comma, a number with k or m, number words with a magnitude, a currency sign, a percentage, payment terms, a ZIP code."""
        from app.services.coordination import blind

        left: List[str] = []
        probe = _OURS.sub(" ", masked)
        folded, fidx = _fold_map(probe)
        for label, names in (("a customer name", self.customers), ("a vendor name", self.vendors)):
            if blind.found(probe, names):
                left.append(label)
            elif any(fuzzy_spans(folded, fidx, n, loose=True) for n in names):
                left.append(label + " (written a little differently, so it may be misspelt)")
        checks = (
            ("an email address", lambda s: re.search(r"[\w.+-]+\s?@\s?[\w-]+\.\w{2,}", s)),
            ("a phone number", lambda s: re.search(r"\+\d[\d\s().-]{7,}\d|\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}", s)),
            ("a long number", lambda s: any(not _year_in_context(s, m.start(), m.end()) for m in re.finditer(r"(?<![\w-])\d{4,}(?![\w-])", s))),
            ("an amount of money", lambda s: re.search(r"[$€£¥]|\d[.,]\d{2}(?!\d)|\d\s?(?:k|m|mio|million|thousand)\b|(?:\d|\b" + _NUMWORD + r")[\s-]+(?:hundred|thousand|million|billion)\b"
                                                       r"|\d\s?(?:usd|cad|eur|cny|rmb|gbp)\b|\b(?:usd|cad|eur|cny|rmb|gbp)\s?\d", s, re.I)),
            ("a percentage", lambda s: re.search(r"\d\s?%", s) or re.search(r"(?i)(?:\d|\b" + _NUMWORD + r")[\s-]*(?:percent|per\s?cent|pct)\b", s)),
            ("payment terms", lambda s: re.search(r"(?i)\bnet\s*(?:\d|" + _NUMWORD + r")|\b(?:\d|" + _NUMWORD + r")\s+days?\s+net\b|\b(?:half|third|quarter)\s+(?:up\s?front|deposit|down|in advance)\b", s)
                              or any(sum(int(x) for x in re.findall(r"\d+", m.group(0))) == 100 for m in re.finditer(r"\b\d{1,3}(?:\s*/\s*\d{1,3}){1,3}\b", s))),
            ("a ZIP code", lambda s: re.search(r"\b[A-Z]{2}[ ,]+\d{5}\b", s)),
            ("an order number", lambda s: re.search(r"(?i)\b(?:po|p\.o\.|so|s\.o\.|rfq|quote|invoice|order|orders)\b\s*(?:no\.?|number|#)?\s*[-#:]?\s*[a-z]{0,3}\d(?:[-./]?\d){2,}", s)),
        )
        for label, test in checks:
            try:
                if test(probe):
                    left.append(label)
            except Exception:  # noqa: BLE001 - a check that cannot run counts as a failed check
                left.append(label)
        return list(dict.fromkeys(left))

    def safe(self, text: Any) -> str:
        """The masked text, or AIUnavailableError when something that should be hidden is still in it."""
        from app.services.ai.providers import AIUnavailableError

        masked = self.mask(text)
        left = self.leftovers(masked)
        if left:
            raise AIUnavailableError("Not sent to the AI: the text still holds " + ", ".join(left) + " after masking. Nothing left Allied.")
        return masked


# ---------------------------------------------------------------------------------------------- misspelt and sound-alike names
_SUFFIX = {"inc", "ltd", "llc", "co", "corp", "company", "corporation", "limited", "gmbh", "sa", "plc", "lp", "incorporated", "holdings", "group"}
_PHON = {**{c: "B" for c in "bpfv"}, **{c: "K" for c in "cgjkqsxz"}, **{c: "D" for c in "dt"}, "l": "L", "m": "M", "n": "M", "r": "R"}


def _skeleton(s: str) -> str:
    """A rough sound key: the consonants in groups that sound alike (b/p/f/v, c/g/j/k/q/s/x/z, d/t, m/n), vowels and h/w/y dropped, repeats collapsed. "Nye brock", "Nibrok" and "Nibrock" share one."""
    out: List[str] = []
    for ch in s:
        k = _PHON.get(ch)
        if k and (not out or out[-1] != k):
            out.append(k)
    return "".join(out)


def _edit(a: str, b: str, limit: int) -> int:
    """Edit distance, stopping early once it is over `limit` (returns limit + 1)."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def fuzzy_spans(folded: str, idx: List[int], name: str, loose: bool = False) -> List[Tuple[int, int, str]]:
    """Places in the folded text where a name is written a little wrong: one or two letters off (scaled by the name's length), the words run together or split, letters spread out, or a sound-alike.
    Names under 6 letters are matched exactly only (a near match of a short name is mostly an ordinary word). `loose` is the looser test the independent check uses to BLOCK what is only a near match."""
    from app.services.coordination import blind

    words = [w for w in blind._fold(name).split() if w not in _SUFFIX] or blind._fold(name).split()
    core = "".join(words)
    if len(core) < 6 or core in _OWN:
        return []
    tol = (1 if len(core) < 10 else 2) + (1 if loose else 0)
    sound = _skeleton(core)
    has_digit_name = any(ch.isdigit() for ch in core)
    tokens = [(m.group(), m.start(), m.end()) for m in re.finditer(r"[a-z0-9]+", folded)]
    found: List[Tuple[int, int, str]] = []
    n = len(words)
    for i in range(len(tokens)):
        for k in range(max(1, n - 1), n + 3):
            if i + k > len(tokens):
                break
            win = tokens[i:i + k]
            if not has_digit_name and any(any(ch.isdigit() for ch in w[0]) for w in win):
                continue                                                    # a number next to a name is never a part of the name ("Bo Smith 4,200": the 4 is the price's)
            s = "".join(w[0] for w in win)
            if s == core and k == n:
                continue                                                    # written exactly: the exact matcher already has it
            d = _edit(s, core, tol + 3)
            if d <= tol or (len(sound) >= 4 and _skeleton(s) == sound and d <= min(3 if len(core) >= 10 else 2, max(2, -(-35 * len(core) // 100))) + (2 if loose else 0)):
                found.append((idx[win[0][1]], idx[win[-1][2] - 1] + 1, name))
        if all(len(w[0]) == 1 and (has_digit_name or not w[0].isdigit()) for w in tokens[i:i + 2]):      # letters spread out: "N I B R O C K"
            j = i
            while j < len(tokens) and len(tokens[j][0]) == 1 and (has_digit_name or not tokens[j][0].isdigit()) and j - i < len(core) + 2:
                j += 1
            if j - i >= 4 and _edit("".join(w[0] for w in tokens[i:j]), core, tol) <= tol:
                found.append((idx[tokens[i][1]], idx[tokens[j - 1][2] - 1] + 1, name))
    return found



_TOKEN_INSIDE = re.compile(r"\[(?:" + _KIND_RE + r")_\d+_[0-9a-f]{8}\]", re.I)         # never mask inside a placeholder we already made
