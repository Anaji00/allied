"""Open vendor questions: vendors who wrote back with a question (not a date), waiting for Allied's answer. READ ONLY.

When a vendor answers a follow-up with no clear date, `coordination.replies.handle` raises an alert for the reviewers whose key is `vendor-reply:<vendor job id>:<email id>` and whose body quotes the vendor's
words. That alert is the stored question. This reads those alerts that are still open, keeps the ones the existing rule-based classifier (`ai_vendor_reply.classify`) calls `needs_info`, and returns one row per
vendor order so the screen can offer "Draft a reply" (`POST /ai/vendor-reply-draft` with the vendor_job_id and the question). It never drafts, sends or changes anything itself."""
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.core.database import SessionLocal
from app.models.db_models import NotificationDB, VendorJobDB
from app.services import ai_vendor_reply as vr

_KEY = re.compile(r"vendor-reply:(\d{1,12}):(.+)$")                 # a job id that is not a sane number is not a vendor job: the key is skipped
_QUOTE = re.compile(r"\"([^\"]{3,})\"", re.S)


def _question(text: str) -> Optional[str]:
    """The vendor's own question: the last sentence of their words that ends in a question mark, else the first 200 characters. None when it holds figures (an amount, a percentage, an order number),
    because a reply draft refuses those: the screen then asks the person to write the question in their own words."""
    parts = re.split(r"(?<=[?.!])\s+", " ".join(text.split()))
    qs = [p for p in parts if p.endswith("?")]
    q = (qs[-1] if qs else " ".join(text.split())[:200]).strip()[:200]
    return None if (not q or vr._has_figures(q)) else q


def open_asks(limit: int = 100) -> Dict[str, Any]:
    rows: Dict[int, Dict[str, Any]] = {}
    with SessionLocal() as db:
        now = datetime.now(timezone.utc)
        q = db.query(NotificationDB).filter(NotificationDB.dedup_key.like("%vendor-reply:%"), NotificationDB.acknowledged_at.is_(None)).order_by(NotificationDB.id.desc()).limit(2000)
        for n in q:
            m = _KEY.search(n.dedup_key or "")
            if not m or "unmatched" in (n.dedup_key or ""):
                continue
            snoozed = n.snoozed_until is not None and (n.snoozed_until if n.snoozed_until.tzinfo else n.snoozed_until.replace(tzinfo=timezone.utc)) > now
            if snoozed:
                continue
            job_id = int(m.group(1))
            if job_id in rows:                                         # the newest question per vendor order
                continue
            said = _QUOTE.search(n.body or "")
            words = said.group(1) if said else ""
            if vr.classify(words) != "needs_info":
                continue
            job = db.get(VendorJobDB, job_id)
            if job is None:
                continue
            asked = n.created_at if n.created_at.tzinfo else n.created_at.replace(tzinfo=timezone.utc)
            qtext = _question(words)
            rows[job_id] = {"vendor_job_id": job_id, "vendor": job.vendor, "po_number": job.po_number, "description": job.description, "asked_at": asked.isoformat(),
                            "days_waiting": max(0, (now - asked).days), "vendor_wrote": " ".join(words.split())[:400], "question": qtext, "email_id": m.group(2), "alert_id": n.id,
                            "question_needs_rewording": qtext is None,
                            "next_step": "Draft a reply with POST /ai/vendor-reply-draft {vendor_job_id, kind: \"needs_info\", question}. Write the question in your own words if it was left blank."}
    items = sorted(rows.values(), key=lambda r: -r["days_waiting"])[:max(1, min(int(limit), 500))]
    return {"total": len(rows), "count": len(items), "items": items,
            "note": "Vendors who asked a question and have had no answer. A vendor reply that gave a date is handled as an order update instead. Nothing is drafted or sent from here."}
