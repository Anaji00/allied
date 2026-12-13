"""Price memory: the last price paid per part per vendor, from purchase orders already approved or sent. Managers and administrators only (prices are money). Flags a PO line more than N percent above
the last price. Reading only; nothing is changed or sent."""
import re
from typing import Any, Dict, List, Optional

from app.core.database import SessionLocal
from app.models.db_models import JobDB, PurchaseOrderDB

DEFAULT_THRESHOLD = 10.0
_SPENT = ("APPROVED", "SENDING", "SENT", "ACKNOWLEDGED")


def part_key(line: Dict[str, Any]) -> str:
    raw = str(line.get("item") or line.get("item_id") or line.get("part") or line.get("description") or "")
    return re.sub(r"[^a-z0-9]+", " ", raw.casefold()).strip()[:80]


def _cost(line: Dict[str, Any]) -> Optional[float]:
    for k in ("unit_cost", "unit_price", "price"):
        try:
            v = float(line.get(k))
            if v > 0:
                return round(v, 4)
        except (TypeError, ValueError):
            continue
    return None


def _norm_vendor(v: Any) -> str:
    return re.sub(r"\b(ltd|limited|inc|incorporated|co|company|corp|corporation|llc|plc|gmbh)\b", "", re.sub(r"[^a-z0-9 ]+", " ", str(v or "").casefold())).strip()


def history(vendor: str = "", part: str = "", limit: int = 100, exclude_po: Optional[int] = None) -> List[Dict[str, Any]]:
    """Price points newest first: {vendor, part, description, unit_cost, currency, po_id, po_number, job_ref, at}."""
    want_v, want_p = _norm_vendor(vendor), part_key({"description": part}) if part else ""
    out: List[Dict[str, Any]] = []
    with SessionLocal() as db:
        jobs = {j.id: j.ref for j in db.query(JobDB.id, JobDB.ref)}
        for p in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.status.in_(_SPENT)).order_by(PurchaseOrderDB.id.desc()).limit(2000):
            if exclude_po and p.id == exclude_po:
                continue
            if want_v and _norm_vendor(p.vendor) != want_v:
                continue
            for ln in p.lines or []:
                if not isinstance(ln, dict):
                    continue
                k, c = part_key(ln), _cost(ln)
                if not k or c is None or (want_p and want_p not in k and k not in want_p):
                    continue
                out.append({"vendor": p.vendor, "part": k, "description": str(ln.get("description") or ln.get("item") or "")[:120], "unit_cost": c, "currency": p.currency or "USD", "po_id": p.id,
                            "po_number": p.po_number, "job_ref": jobs.get(p.job_id), "at": (p.approved_at or p.created_at).isoformat() if (p.approved_at or p.created_at) else None})
    return out[:max(1, min(int(limit), 500))]


def last_prices(vendor: str = "", part: str = "") -> List[Dict[str, Any]]:
    """The latest price per (vendor, part), with how many times it has been bought and the range."""
    seen: Dict[tuple, Dict[str, Any]] = {}
    for h in history(vendor, part, limit=500):
        key = (_norm_vendor(h["vendor"]), h["part"])
        cur = seen.get(key)
        if cur is None:
            seen[key] = {**h, "times_bought": 1, "lowest": h["unit_cost"], "highest": h["unit_cost"]}
        else:
            cur["times_bought"] += 1
            cur["lowest"], cur["highest"] = min(cur["lowest"], h["unit_cost"]), max(cur["highest"], h["unit_cost"])
    return sorted(seen.values(), key=lambda r: (r["vendor"].casefold(), r["part"]))


def check_lines(vendor: str, lines: List[Dict[str, Any]], threshold: float = DEFAULT_THRESHOLD, exclude_po: Optional[int] = None) -> List[Dict[str, Any]]:
    """For each line: the last price from this vendor, the change in percent, and `flag` when it is more than `threshold` percent above it."""
    out = []
    last = {r["part"]: r for r in last_prices(vendor)} if exclude_po is None else {}
    if exclude_po is not None:
        seen: Dict[str, Dict[str, Any]] = {}
        for h in history(vendor, limit=500, exclude_po=exclude_po):
            seen.setdefault(h["part"], h)
        last = seen
    for i, ln in enumerate(lines or []):
        if not isinstance(ln, dict):
            continue
        k, c = part_key(ln), _cost(ln)
        prev = last.get(k)
        row: Dict[str, Any] = {"line": i + 1, "description": str(ln.get("description") or ln.get("item") or "")[:120], "unit_cost": c, "last_price": prev["unit_cost"] if prev else None,
                               "last_po": prev.get("po_number") if prev else None, "last_on": prev.get("at") if prev else None, "change_pct": None, "flag": False}
        if prev and c is not None:
            row["change_pct"] = round((c - prev["unit_cost"]) / prev["unit_cost"] * 100, 1)
            row["flag"] = row["change_pct"] > threshold
            if row["flag"]:
                row["text"] = f"Line {i + 1}: {c:g} is {row['change_pct']:g}% above the last price paid ({prev['unit_cost']:g})."
        out.append(row)
    return out


def for_po(po_id: int, threshold: float = DEFAULT_THRESHOLD) -> Dict[str, Any]:
    with SessionLocal() as db:
        p = db.get(PurchaseOrderDB, po_id)
        if p is None:
            raise LookupError("No such purchase order.")
        vendor, lines = p.vendor, list(p.lines or [])
    rows = check_lines(vendor, lines, threshold, exclude_po=po_id)
    flags = [r for r in rows if r["flag"]]
    return {"po_id": po_id, "vendor": vendor, "threshold_pct": threshold, "lines": rows, "flagged": len(flags), "flags": [r["text"] for r in flags]}
