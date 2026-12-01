"""Everything at Allied is in US dollars (the owner's decision, 2026-11-27): no other currency is accepted on input, and no amount is ever converted. Old stored values stay readable and are never rewritten."""
from typing import Any, Optional

MESSAGE = "Everything at Allied is in US dollars, so a currency other than USD is not accepted ({value})."


def only_usd(value: Any, blank_ok: bool = True) -> Optional[str]:
    """"USD" for USD (any case), None for blank (when allowed), else a ValueError in plain words."""
    text = str(value or "").strip().upper()
    if not text:
        if blank_ok:
            return None
        return "USD"
    if text == "USD":
        return "USD"
    raise ValueError(MESSAGE.format(value=text[:6]))
