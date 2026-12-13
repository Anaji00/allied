"""A few plain sentences for a leader, written from the same six numbers the "How are we doing?" page shows. No AI and no money: every number in the text is one of those
numbers, so the words can never disagree with the page. (A person reads it; nothing changes.)"""
from typing import Any, Dict, List


def _n(count: Any, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def weekly(user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services import leader_pages

    got = leader_pages.numbers(user)
    by = {row["key"]: row.get("value") for row in got["numbers"]}
    parts: List[str] = []
    used: Dict[str, int] = {}

    def add(key: str, one: str, many: str, sentence: str) -> None:
        v = by.get(key)
        if isinstance(v, int):
            used[key] = v
            parts.append(sentence.format(n=_n(v, one, many), v=v))

    add("this_week", "order", "orders", "{n} came in over the last week.")
    add("quotes_waiting", "sent quote is", "sent quotes are", "{n} waiting for an answer (new requests that still need a quote are on Today, not counted here).")
    add("vendors_late", "vendor order is", "vendor orders are", "{n} late or about to miss the date.")
    add("shipments_quiet", "shipment has", "shipments have", "{n} had no news for a while.")
    add("drafts_waiting", "draft is", "drafts are", "{n} waiting for a person's OK.")
    add("payments_due", "vendor payment is", "vendor payments are", "{n} due.")
    attention = sum(v for k, v in used.items() if k in ("quotes_waiting", "vendors_late", "shipments_quiet", "drafts_waiting", "payments_due"))
    text = " ".join(parts) if parts else "The numbers could not be read."
    if parts and attention == 0:
        text += " Nothing needs attention."
    return {"text": text, "numbers_used": used, "as_of": got["as_of"], "note": "Written from the six numbers on the \"How are we doing?\" page; it changes nothing."}
