"""Small wording helpers so a sentence never says "1 days"."""
from typing import Any


def days_text(n: Any) -> str:
    """"1 day", "3 days" (a number like 2.0 or 2.4 is rounded to a whole day)."""
    try:
        k = int(round(float(n)))
    except (TypeError, ValueError):
        return f"{n} days"
    return f"{k} day" if k == 1 else f"{k} days"
