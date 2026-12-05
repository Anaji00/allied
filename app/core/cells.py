"""One rule for text that goes into a spreadsheet or CSV cell: a cell whose first VISIBLE character is = + - @ (after any spaces, no-break spaces, zero-width characters, byte-order marks or control characters) would be
run as a formula, so it gets a leading apostrophe. Every export in the app uses this, so no writer can forget a case."""
import unicodedata
from typing import Any

_FORMULA_START = ("=", "+", "-", "@")
_INVISIBLE = ("Cf", "Zs", "Zl", "Zp", "Cc")


def formula_safe(value: Any) -> str:
    text = str(value if value is not None else "")
    i = 0
    while i < len(text) and unicodedata.category(text[i]) in _INVISIBLE:
        i += 1
    return "'" + text if text[i:i + 1] in _FORMULA_START and text.strip() != "-" else text
