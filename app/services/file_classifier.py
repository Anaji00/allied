"""File classification: a DRAFT kind for a file (drawing, PO, invoice, delivery paper, photo, other) with confidence and why. Rules first (name, type, a few words from the text). A person confirms; confirming records
the kind only. Nothing is filed, moved or shown to a customer or vendor by this."""
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import AiSuggestionDB, ItemFileDB

FEATURE = "file_class"
KINDS = ("drawing", "po", "invoice", "delivery_paper", "photo", "other")
_IMG = {".jpg", ".jpeg", ".png", ".heic", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
_CAD = {".dwg", ".dxf", ".step", ".stp", ".iges", ".igs", ".sldprt", ".sldasm", ".slddrw"}
_WORDS = {
    "po": [r"\bpurchase order\b", r"\bp\.?o\.?\s*(number|no|#)", r"\bpo[-_ ]?\d{3,}", r"\bship to\b.*\bvendor\b"],
    "invoice": [r"\binvoice\b", r"\binv[-_ ]?\d{3,}", r"\bamount due\b", r"\bremit to\b", r"\bbalance due\b"],
    "delivery_paper": [r"\bbill of lading\b", r"\bbol\b", r"\bpacking (slip|list)\b", r"\bproof of delivery\b", r"\bpod\b", r"\bdelivery (receipt|note)\b", r"\bsigned for\b"],
    "drawing": [r"\bdrawing\b", r"\bdwg\b", r"\brev(ision)?\s*[a-z0-9]\b", r"\bscale\b", r"\btolerance", r"\bdetail\b", r"\bmaterial\b.*\bthick"],
}
_NAME = {"po": r"(^|[^a-z])(po|purchase[-_ ]?order)([^a-z]|$)", "invoice": r"(invoice|inv[-_ ]?\d)", "delivery_paper": r"(bol|pod|packing|delivery|signed)", "drawing": r"(drawing|dwg|rev[-_ ]?[a-z0-9]\b|detail|print)"}


class ClassifyError(ValueError):
    pass


def classify(filename: str, content_type: str = "", text: str = "") -> Dict[str, Any]:
    name = os.path.basename(str(filename or "")).casefold()
    ext = os.path.splitext(name)[1]
    body = " ".join(str(text or "").casefold().split())[:6000]
    scores: Dict[str, float] = {}
    why: Dict[str, List[str]] = {}

    def add(kind: str, pts: float, reason: str) -> None:
        scores[kind] = scores.get(kind, 0) + pts
        why.setdefault(kind, []).append(reason)

    if ext in _CAD:
        add("drawing", 0.9, f"a {ext} file is a CAD drawing")
    if ext in _IMG or str(content_type).startswith("image/"):
        add("photo", 0.6, "it is an image")
        if re.search(r"(signed|pod|delivery|bol)", name):
            add("delivery_paper", 0.3, "an image named like a delivery paper")
    for kind, pat in _NAME.items():
        if re.search(pat, name):
            add(kind, 0.45, f"the file name looks like a {kind.replace('_', ' ')}")
    for kind, pats in _WORDS.items():
        hits = [p for p in pats if re.search(p, body)]
        if hits:
            add(kind, min(0.6, 0.25 * len(hits)), f"the text mentions {len(hits)} {kind.replace('_', ' ')} term(s)")
    if ext == ".pdf" and not scores:
        add("other", 0.2, "a PDF with nothing that says what it is")
    if not scores:
        return {"kind": "other", "confidence": 0.2, "why": ["nothing in the name, type or text says what this is"], "alternatives": [], "needs_review": True}
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    kind, top = ranked[0]
    conf = round(min(0.95, top), 2)
    alts = [{"kind": k, "confidence": round(min(0.95, s), 2)} for k, s in ranked[1:3]]
    close = bool(alts) and alts[0]["confidence"] >= conf - 0.1
    return {"kind": kind, "confidence": conf, "why": why[kind], "alternatives": alts, "needs_review": conf < 0.7 or close}


def draft(user: Dict[str, Any], file_id: Optional[int] = None, filename: str = "", content_type: str = "", text: str = "") -> Dict[str, Any]:
    ref = None
    if file_id is not None:
        with SessionLocal() as db:
            f = db.get(ItemFileDB, file_id)
            if f is None or f.deleted_at is not None:
                raise LookupError("No such file.")
            filename, content_type, ref = f.filename, f.content_type or "", f"file:{f.id}"
    if not str(filename or "").strip():
        raise ClassifyError("Give the file name (or a file id).")
    got = classify(filename, content_type, text)
    with SessionLocal() as db:
        row = AiSuggestionDB(feature=FEATURE, status="SUGGESTED", title=f"{got['kind']}: {filename}"[:250], reference=ref, provider="rules", needs_review=True, confidence=got["confidence"],
                             input={"filename": filename, "content_type": content_type, "file_id": file_id}, output=got, created_by=user.get("email", ""))
        db.add(row)
        db.commit()
        sid = row.id
    return {"id": sid, "filename": filename, **got, "auto_filed": False, "customer_visible": False,
            "confirm": {"label": "Confirm this kind", "method": "POST", "path": f"/api/v1/files/classify/{sid}/confirm", "body": {"kind": got["kind"]}}}


def confirm(sid: int, kind: str, user: Dict[str, Any]) -> Dict[str, Any]:
    if kind not in KINDS:
        raise ClassifyError(f"The kind must be one of: {', '.join(KINDS)}.")
    with SessionLocal() as db:
        r = db.get(AiSuggestionDB, sid)
        if r is None or r.feature != FEATURE:
            raise LookupError("No such suggestion.")
        if r.status != "SUGGESTED":
            raise ClassifyError("This one was already answered.")
        guessed = (r.output or {}).get("kind")
        r.status, r.needs_review = "INFO", False
        r.output = {**(r.output or {}), "confirmed_kind": kind, "confirmed_by": user.get("email", ""), "confirmed_at": datetime.now(timezone.utc).isoformat(), "changed_by_person": kind != guessed}
        db.commit()
    audit_log(action="FILE_KIND_CONFIRMED", resource_type="FILE_CLASS", resource_id=str(sid), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{kind} (guessed {guessed})")
    return {"id": sid, "kind": kind, "changed_from_guess": kind != guessed, "filed": False, "message": "Recorded. Nothing was filed or shown to anyone; filing is a separate step."}
