"""One merged, newest-first timeline for a job: changes (the audit trail and the ball), comments and notes, files, and mail that names the job, its quote request, its sales order or its POs.
Reading only. Role-filtered: a viewer sees only the job's own milestones; staff see everything; amounts and money fields are taken out for anyone who is not a manager."""
import re
from typing import Any, Dict, List

from app.core.database import SessionLocal
from app.core.logging import logger
from app.models.db_models import ItemFileDB, MailLogDB

MAX = 200


def _iso(v: Any) -> str:
    return v.isoformat() if hasattr(v, "isoformat") else str(v or "")


def timeline(job: str, user: Dict[str, Any], limit: int = 100) -> Dict[str, Any]:
    from app.services import my_day
    from app.services.coordination import jobs, updates

    role = user.get("role") or "VIEWER"
    staff = role in ("ADMIN", "MANAGER", "OPERATOR")
    manager = role in ("ADMIN", "MANAGER")
    j = jobs.get(job, staff=staff)                                           # unknown job: LookupError (the route says 404)
    limit = max(1, min(int(limit or 100), MAX))
    names = {p["email"]: p["name"] for p in updates.people()}
    who = lambda e: names.get(str(e or "").lower(), str(e or "") or "someone")      # noqa: E731
    clean = (lambda s: s) if manager else my_day._no_money                          # noqa: E731
    events: List[Dict[str, Any]] = []

    def add(at: Any, kind: str, by: Any, sentence: str, ref: str = "", link: str = "") -> None:
        iso = _iso(at)
        if iso:
            events.append({"at": iso, "kind": kind, "who": who(by) if by else "", "sentence": " ".join(str(clean(sentence)).split())[:300], "ref": ref or None, "link": link or None})

    add(j.get("created_at"), "change", j.get("created_by"), f"Job {j['ref']} started")
    if j.get("design_approved_at") or (j.get("design") or {}).get("approved_at"):
        add(j.get("design_approved_at") or (j.get("design") or {}).get("approved_at"), "change", j.get("design_approved_by") or (j.get("design") or {}).get("approved_by"), "The design was approved")
    if j.get("closed_at"):
        add(j["closed_at"], "change", None, f"Job {j['ref']} closed")

    if staff:
        keys = {j["ref"], str(j["id"])}
        rfq_no = (j.get("rfq") or {}).get("number")
        if rfq_no:
            keys.add(rfq_no)
        so = (j.get("sales_order") or {}).get("number")
        if so:
            keys.add(str(so))
        po_numbers = {str(p["po_number"]) for p in j.get("purchase_orders", []) if p.get("po_number")}
        keys |= po_numbers
        try:                                                                # changes: the audit trail and the ball, from the job's start
            for r in my_day.since("job", j["ref"], "3650d", manager)["changes"]:
                if r["source"] in ("audit", "ball"):
                    add(r["at"], "change", None, r["sentence"], link=f"/jobs/{j['ref']}")
                    events[-1]["who"] = r.get("who") or ""
        except Exception as exc:  # noqa: BLE001 - one broken source never blanks the timeline
            logger.warning(f"Job timeline: changes unavailable: {type(exc).__name__}")
        for item_type, ref in [("job", j["ref"])] + ([("rfq", rfq_no)] if rfq_no else []):          # comments and internal notes
            try:
                for c in updates.thread(item_type, ref, include_notes=True):
                    for x in [c] + list(c.get("replies") or []):
                        if x.get("removed") or not x.get("created_at"):
                            continue
                        add(x["created_at"], "note" if x.get("kind") == "note" else "comment", x.get("author_email"), f"{x.get('body') or ''}", ref=f"{item_type}:{ref}", link=f"/jobs/{j['ref']}")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Job timeline: {item_type} comments unavailable: {type(exc).__name__}")
        with SessionLocal() as db:
            pairs = [("job", j["ref"])] + ([("rfq", rfq_no)] if rfq_no else [])
            for f in db.query(ItemFileDB).filter(ItemFileDB.deleted_at.is_(None)).order_by(ItemFileDB.id.desc()).limit(2000):
                if (f.item_type, f.item_ref) in pairs:
                    add(f.created_at, "file", f.uploaded_by, f"Attached the file {f.filename}", ref=str(f.id), link=f"/api/v1/files/{f.id}/download")
            words = [re.compile(r"(?<![A-Za-z0-9])" + re.escape(k) + r"(?![A-Za-z0-9])", re.I) for k in sorted(keys) if len(k) >= 4]
            if words:
                for m in db.query(MailLogDB).order_by(MailLogDB.id.desc()).limit(3000):
                    hay = f"{m.subject or ''} {m.summary or ''}"
                    if any(w.search(hay) for w in words):
                        add(m.received_at or m.created_at, "mail", m.sender_name or m.sender, f"{'Sent' if m.direction == 'out' else 'Received'}: {m.subject or '(no subject)'}" + (f" - {(m.summary or '')[:100]}" if m.summary else ""),
                            ref=str(m.id), link=f"/inbox?mail={m.id}")
    seen, rows = set(), []
    for e in sorted(events, key=lambda e: e["at"], reverse=True):
        k = (e["at"][:19], e["kind"], e["sentence"])
        if k not in seen:
            seen.add(k)
            rows.append(e)
    return {"ref": j["ref"], "total": len(rows), "count": len(rows[:limit]), "events": rows[:limit], "staff": staff,
            "note": "Newest first: changes, comments and notes, files and mail that name this job." + ("" if manager else " Amounts are for managers only.") + ("" if staff else " Only the job's own milestones are shown to a viewer.")}
