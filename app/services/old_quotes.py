"""Quotes that went quiet: the list, and a per-quote CHOICE with a recorded outcome: chase (a draft to the customer, never sent here), close (the quote is closed as lost with a reason) or keep (leave it for N more days).
Never automatic: every one is a person's decision, and each is audited. The customer's draft names no vendor and no price."""
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, RfqDB
from app.services.coordination import rfqs


class QuoteChoiceError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _aware(at: Any):
    return None if at is None else (at if at.tzinfo else at.replace(tzinfo=timezone.utc))


def _kept_days(row: RfqDB) -> int:
    m = re.match(r"keep (\d+) days", str(row.followup_note or ""))
    return int(m.group(1)) if m and row.followup_outcome == "KEPT" else 0


def _effective(db, r: RfqDB) -> Dict[str, Any]:
    """What the quote's follow-up really is, read from the draft it made (no write): a draft still waiting is CHASE_DRAFTED, a draft that was sent is CHASED
    (with the time it went), a draft that was cancelled, failed or expired leaves the quote as it was before the chase."""
    outcome, last = r.followup_outcome, (_aware(r.last_follow_up_at).isoformat() if r.last_follow_up_at else None)
    if outcome == "CHASE_DRAFTED":
        m = re.match(r"draft:([0-9a-f]{8,36})\|", str(r.followup_note or ""))
        a = db.get(AssistantActionDB, m.group(1)) if m else None
        sent = str((a.result or {}).get("status") or "").upper() if a is not None and isinstance(a.result, dict) else ""
        if a is not None and a.status == "DONE" and sent in ("SENT", "SENDING"):       # DONE also means "drafted only" when sending is off: that did not leave
            outcome, last = "CHASED", (_aware(a.decided_at).isoformat() if a.decided_at else last)
        elif a is not None and a.status in ("CANCELLED", "FAILED", "EXPIRED"):
            outcome = None
    return {"outcome": outcome, "last_follow_up_at": last}


def _row(db, rfq_id: int) -> RfqDB:
    row = db.get(RfqDB, int(rfq_id))
    if row is None or row.retired_at is not None:
        raise QuoteChoiceError(404, "There is no such quote.")
    if row.status != "QUOTE_SENT" or row.closed_at is not None:
        raise QuoteChoiceError(409, "That quote is not waiting for an answer (it may already be won, lost or closed).")
    return row


def open_quotes(older_than_days: int = 30, include_kept: bool = False, money: bool = False) -> Dict[str, Any]:
    """Quotes sent and not answered for at least this many days, oldest first. A quote someone chose to keep stays out of the list until its days are up (unless include_kept)."""
    now = datetime.now(timezone.utc)
    cut = now - timedelta(days=max(0, int(older_than_days)))
    out: List[Dict[str, Any]] = []
    with SessionLocal() as db:
        for r in db.query(RfqDB).filter(RfqDB.status == "QUOTE_SENT", RfqDB.closed_at.is_(None), RfqDB.retired_at.is_(None), RfqDB.quoted_at.isnot(None), RfqDB.quoted_at <= cut).order_by(RfqDB.quoted_at).limit(500):
            days = _kept_days(r)
            kept_until = _aware(r.followup_at) + timedelta(days=days) if days and r.followup_at else None
            snoozed = bool(kept_until and kept_until > now)
            if snoozed and not include_kept:
                continue
            eff = _effective(db, r)
            out.append({"id": r.id, "number": r.number, "customer": r.customer, "contact_email": r.contact_email, "quote_number": r.quote_number, "sent_at": _aware(r.quoted_at).isoformat(), "age_days": (now - _aware(r.quoted_at)).days,
                        "total": (f"{Decimal(str(r.quote_amount)):.2f}" if (money and r.quote_amount is not None) else None), "last_follow_up_at": eff["last_follow_up_at"],
                        "item_key": f"rfq:{r.number}", "open_link": f"/orders?kind=rfq&ref={r.number}", "outcome": eff["outcome"], "kept_until": kept_until.isoformat() if kept_until else None, "snoozed": snoozed})
    return {"total": len(out), "older_than_days": int(older_than_days), "items": out, "note": "Each quote is your choice: chase it, close it, or keep it for a while. Nothing here is automatic."}


def chase(rfq_id: int, note: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services.assistant import agent
    from app.services.assistant.tools import TOOLS

    text = " ".join(str(note or "").split())[:300]
    with SessionLocal() as db:
        r = _row(db, rfq_id)
        to = str(r.contact_email or "").strip()
        if not re.fullmatch(r"[^@\s,;<>()\[\]\"']+@[^@\s,;<>()\[\]\"']+\.[^@\s,;<>()\[\]\"']{2,}", to):
            raise QuoteChoiceError(422, "There is no email address for this customer on the request. Add one first.")
        ref = r.quote_number or r.number
        sent = _aware(r.quoted_at)
        number = r.number
    lines = ["Hello,", "", f"We sent you our quote {ref} on {sent.strftime('%b')} {sent.day}, {sent.year}. We have not heard back, and we wanted to check whether you have any questions or would like to go ahead.", ""]
    if text:
        lines += [text, ""]
    lines += ["If the quote is no longer needed, just tell us and we will close it.", "", "Thank you,", "Allied Welding Systems"]
    args = {"to": to, "subject": f"Following up on our quote {ref}", "body": "\n".join(lines), "_audience": "customer"}
    action = agent._propose(TOOLS["send_email"], args, user)
    with SessionLocal() as db:                              # only a DRAFT exists now: the quote counts as chased when that email is really sent (see _effective)
        r = db.get(RfqDB, int(rfq_id))
        r.followup_outcome, r.followup_by, r.followup_note = "CHASE_DRAFTED", user.get("email"), f"draft:{action['id']}|{text or 'chased'}"[:500]
        db.commit()
    audit_log(action="QUOTE_CHASED", resource_type="RFQ", resource_id=number, actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail="a follow-up draft was made")
    return {"drafted": True, "action_id": action["id"], "to": to, "subject": args["subject"], "outcome": "CHASE_DRAFTED", "message": "Draft saved for approval. Nothing was sent, and the quote is not marked chased until the email goes out."}


def close(rfq_id: int, reason: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    why = " ".join(str(reason or "").split())
    if len(why) < 8:
        raise QuoteChoiceError(422, "Write why it is being closed (at least a short sentence), for example \"customer chose another supplier\".")
    with SessionLocal() as db:
        r = _row(db, rfq_id)
        number = r.number
    rfqs.update(int(rfq_id), {"status": "LOST", "reason": f"Closed after no answer: {why}"[:250]}, user)
    with SessionLocal() as db:
        r = db.get(RfqDB, int(rfq_id))
        r.followup_outcome, r.followup_by, r.followup_at, r.followup_note = "CLOSED", user.get("email"), datetime.now(timezone.utc), why[:500]
        db.commit()
    audit_log(action="QUOTE_CLOSED_NO_ANSWER", resource_type="RFQ", resource_id=number, actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=why[:200])
    return {"closed": True, "number": number, "outcome": "CLOSED", "reason": why}


def keep(rfq_id: int, days: Any, note: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    try:
        n = int(days if days not in (None, "") else 14)
    except (TypeError, ValueError):
        raise QuoteChoiceError(422, "Say how many days to keep it (a whole number).")
    if not 1 <= n <= 180:
        raise QuoteChoiceError(422, "Keep it for between 1 and 180 days.")
    text = " ".join(str(note or "").split())[:300]
    with SessionLocal() as db:
        r = _row(db, rfq_id)
        r.followup_outcome, r.followup_by, r.followup_at, r.followup_note = "KEPT", user.get("email"), datetime.now(timezone.utc), (f"keep {n} days" + (f": {text}" if text else ""))[:500]
        db.commit()
        number, until = r.number, datetime.now(timezone.utc) + timedelta(days=n)
    audit_log(action="QUOTE_KEPT", resource_type="RFQ", resource_id=number, actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"kept {n} days")
    return {"kept": True, "number": number, "outcome": "KEPT", "kept_until": until.isoformat()}
