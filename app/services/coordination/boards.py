"""The watched monday boards, exactly as monday shows them.

Every time the app reads a board (projects, vendor orders, RFQs), it also keeps a
copy of the whole board: its columns in monday's order with their types and status
colours, its groups in order, and every item with every column's text. Screens show
that copy, so what people see in the app lines up with monday column for column, and
each row also carries what the app makes of it (a job's state, a vendor order's
state, an RFQ's number and deadline).

The copy is rebuilt on every read (on start, on each change, and hourly), so nothing
here is stored in the database and nothing is ever written to monday.
"""

import json
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func

from app.config import settings
from app.core.logging import logger
from app.services import boards_cache, monday_throttle
from app.services.coordination import notify as alerts

_META = ("query ($ids: [ID!]) { boards(ids: $ids) { id name columns { id title type width archived settings_str } "
         "groups { id title position color archived deleted } } }")
_mirror: Dict[str, Dict[str, Any]] = {}
_lock = threading.Lock()
ROLES = {"projects": "Projects", "vendors": "Vendor orders", "rfqs": "Quote requests",
         "reference": "For reference (not tracked)", "doc": "monday Doc"}
_DOC = "query ($id: ID!, $p: Int!) { docs(object_ids: [$id]) { name blocks(limit: 100, page: $p) { id type parent_block_id content } } }"


def _ids(raw: str) -> list:
    return [b.strip() for b in (raw or "").split(",") if b.strip()]


def read_reference(board_id: str, client=None) -> dict:
    """Reads a board that is only shown, not tracked."""
    from app.services.coordination.projects import _client
    from app.services.monday_client import fetch_projects_board

    client = client or _client()
    if not client.live:
        return {"skipped": "monday is in simulation"}
    items = fetch_projects_board(client, int(board_id), with_subitems=False)
    remember(board_id, items, client, "reference")
    return {"items": len(items)}


def read_doc(object_id: str, client=None) -> dict:
    """Reads a monday Doc and shows each of its tables as a board (header row = columns)."""
    from app.services.coordination.projects import _client

    client = client or _client()
    if not client.live:
        return {"skipped": "monday is in simulation"}
    blocks, name, page = [], "", 1
    while page <= 20:
        docs = (client.execute_query(_DOC, {"id": str(object_id), "p": page}).get("data") or {}).get("docs") or []
        if not docs:
            break
        name = docs[0].get("name") or name
        got = docs[0].get("blocks") or []
        blocks += got
        if len(got) < 100:
            break
        page += 1
    children: Dict[Optional[str], List[Dict[str, Any]]] = {}
    for b in blocks:
        children.setdefault(b.get("parent_block_id"), []).append(b)

    def text(block_id: str) -> str:
        parts = []
        for child in children.get(block_id, []):
            try:
                ops = json.loads(child.get("content") or "{}").get("deltaFormat") or []
            except ValueError:
                ops = []
            parts.append("".join(op["insert"] for op in ops if isinstance(op.get("insert"), str)))
            parts.append(text(child["id"]))
        return " ".join(p.strip() for p in parts if p and p.strip())

    rows: List[List[str]] = []
    for table in (b for b in blocks if b.get("type") == "table"):
        cells = json.loads(table.get("content") or "{}").get("cells") or []
        grid = [[text(c.get("blockId")) for c in row] for row in cells]
        if grid:
            rows = grid  # the doc's (last) table; Allied's tracker has one
    header = rows[0] if rows else []
    columns = [{"id": f"c{i}", "title": title or f"Column {i + 1}", "type": "text"} for i, title in enumerate(header)]
    items = [{"id": f"{object_id}-{n}", "name": row[0] if row else "", "created_at": None, "group": "doc", "group_title": name,
              "values": {f"c{i}": v for i, v in enumerate(row)}} for n, row in enumerate(rows[1:], 1) if any(row)]
    with _lock:
        _mirror[str(object_id)] = {"board_id": str(object_id), "name": name or str(object_id), "role": "doc",
                                   "read_at": alerts.now_local().isoformat(), "columns": columns,
                                   "groups": [{"id": "doc", "title": name or "Doc", "color": None}], "items": items}
    _save_copy()
    return {"rows": len(items)}


def read_all_reference(client=None) -> dict:
    """Every reference board and doc, read once (start-up and the hourly full read)."""
    out = {}
    pause = max(0.0, float(getattr(settings, "MONDAY_BOARD_PAUSE_SECONDS", 1.0)))
    for n, board in enumerate(_ids(settings.MONDAY_REFERENCE_BOARD_IDS)):
        if monday_throttle.remaining() > 0:                                     # monday is limiting us: leave the rest for the next round, keep the saved copy
            out[board] = {"skipped": monday_throttle.status()["message"]}
            continue
        if n and pause:
            time.sleep(pause)                                                  # one board at a time, not a burst
        try:
            out[board] = read_reference(board, client)
        except Exception as exc:  # noqa: BLE001 - one board failing must not stop the others
            out[board] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
    for doc in _ids(settings.MONDAY_DOC_IDS):
        if monday_throttle.remaining() > 0:                                     # the same cool-down applies to the docs: no request while monday is limiting us
            out[doc] = {"skipped": monday_throttle.status()["message"]}
            continue
        try:
            out[doc] = read_doc(doc, client)
        except Exception as exc:  # noqa: BLE001
            out[doc] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
    return out


def _labels(column: Dict[str, Any]) -> Dict[str, str]:
    """A status column's label -> colour, as monday paints it."""
    try:
        s = json.loads(column.get("settings_str") or "{}")
    except ValueError:
        return {}
    colours = s.get("labels_colors") or {}
    order = s.get("labels_positions_v2") or {}
    keys = sorted((s.get("labels") or {}), key=lambda k: (int(order.get(k, 999)), int(k) if str(k).isdigit() else 999))
    # In the order monday lists them (labels_positions_v2), which is how Kanban lanes run.
    return {s["labels"][k]: (colours.get(k) or {}).get("color", "") for k in keys if s["labels"][k]}


def _formula(value: Any) -> str:
    """A formula's result as monday shows it: whole days, and dates without a time."""
    text = str(value or "").strip()
    if len(text) >= 10 and text[4:5] == "-" and text[7:8] == "-":
        return text[:10]
    try:
        number = float(text)
    except ValueError:
        return text
    return str(int(round(number))) if abs(number - round(number)) > 1e-9 or "." in text else text


def remember(board_id: str, items: List[Dict[str, Any]], client, role: str) -> None:
    """Keeps a copy of a board just read. The column and group layout is one small read."""
    board_id = str(board_id)
    meta: Dict[str, Any] = {}
    try:
        boards = (client.execute_query(_META, {"ids": [board_id]}).get("data") or {}).get("boards") or []
        meta = boards[0] if boards else {}
    except Exception as exc:  # noqa: BLE001 - keep the last layout; the items are still worth showing
        logger.warning(f"Could not read the layout of board {board_id}: {exc}")
    with _lock:
        old = _mirror.get(board_id, {})
        columns = [
            {"id": c["id"], "title": c["title"], "type": c["type"], "width": c.get("width"),
             **({"labels": _labels(c)} if c["type"] in ("status", "color") else {})}
            for c in meta.get("columns") or [] if not c.get("archived") and c["type"] != "subtasks"
        ] or old.get("columns") or []
        groups = sorted(
            [{"id": g["id"], "title": g["title"], "color": g.get("color")}
             for g in meta.get("groups") or [] if not g.get("archived") and not g.get("deleted")],
            key=lambda g: float(next((x.get("position") or 0 for x in meta["groups"] if x["id"] == g["id"]), 0)),
        ) or old.get("groups") or []
        _mirror[board_id] = {
            "board_id": board_id, "name": meta.get("name") or old.get("name") or board_id, "role": role,
            "read_at": alerts.now_local().isoformat(), "columns": columns, "groups": groups,
            "items": [{
                "id": str(i["id"]), "name": i.get("name") or "", "created_at": i.get("created_at"),
                "group": (i.get("group") or {}).get("id"), "group_title": (i.get("group") or {}).get("title"),
                "values": {c["id"]: c.get("text") or _formula(c.get("display_value")) for c in i.get("column_values") or []},
            } for i in items],
        }
    _save_copy()                                                  # the last good copy survives a restart or a refused read
    from app.services import jobs_board

    if jobs_board.auto_sync_allowed() and role in ("projects", "vendors"):
        try:
            with _lock:
                snap = dict(_mirror.get(board_id) or {})
            if snap:
                got = jobs_board.sync_monday_board_to_jobs(board_id, snap)
                jobs_board.note_mirror(got.get("created", 0), got.get("updated", 0), "auto")
                if got.get("created") or got.get("updated"):
                    logger.info(f"monday mirror, board {board_id}: made {got['created']} job(s), updated {got['updated']}")
        except Exception as exc:  # noqa: BLE001 - never block board refresh
            logger.warning(f"Could not sync monday board {board_id} into stored jobs: {exc}")
    if role in ("projects", "vendors", "rfqs"):
        from app.services.coordination import activity

        activity.safe_refresh(board_id, client)  # who changed what since the last read


def last_read(read_at: Any) -> Dict[str, Any]:
    """{at, minutes_ago, text} for a "Last updated 5 min ago" strip; all null when the board has not been read yet."""
    try:
        at = datetime.fromisoformat(str(read_at))
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        mins = max(0, int((datetime.now(timezone.utc) - at).total_seconds() // 60))
    except (TypeError, ValueError):
        return {"at": None, "minutes_ago": None, "text": "Not read yet"}
    text = "Just now" if mins < 1 else f"{mins} min ago" if mins < 60 else f"{mins // 60} h ago" if mins < 2880 else f"{mins // 1440} days ago"
    return {"at": str(read_at), "minutes_ago": mins, "text": text}


def _aware_iso(at: Any) -> Optional[str]:
    """A stored or mirrored timestamp (datetime or ISO text) as ISO text with a zone, or None when it cannot be read."""
    if at is None or at == "":
        return None
    try:
        d = at if isinstance(at, datetime) else datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return None
    d = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    if d > datetime.now(timezone.utc) + timedelta(days=1):                        # a time in the future (a typo, a timezone slip) is not a change that has happened
        return None
    return d.isoformat()


def last_changed(board_id: str, mirrored_items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """{last_changed_at, last_changed_from}: the newest sign of change on this board, from data ALREADY stored here and nothing else: when monday created an item (mirrored), when the app last saw an item's
    status change (the item states), a webhook the app received for the board, and a change the app staged for it. None when none of those exists. Nothing is read from monday."""
    from app.core.database import SessionLocal
    from app.models.db_models import MondayChangeDB, MondayEventDB, MondayItemStateDB

    found: Dict[str, str] = {}
    created = [x for x in (_aware_iso(i.get("created_at")) for i in mirrored_items) if x]
    if created:
        found["an item was created"] = max(created)
    with SessionLocal() as db:
        for label, col in (("an item's status changed", db.query(func.max(MondayItemStateDB.changed_at)).filter(MondayItemStateDB.board_id == board_id)),
                           ("monday sent a change", db.query(func.max(MondayEventDB.received_at)).filter(MondayEventDB.board_id == board_id)),
                           ("a change was staged here", db.query(func.max(MondayChangeDB.created_at)).filter(MondayChangeDB.board_id == board_id))):
            at = _aware_iso(col.scalar())
            if at:
                found[label] = at
    if not found:
        return {"last_changed_at": None, "last_changed_from": None}
    best = max(found, key=lambda k: found[k])
    return {"last_changed_at": found[best], "last_changed_from": best}


def boards() -> List[Dict[str, Any]]:
    """The boards as the app last read them (the saved copy included). Never calls monday. Each row says whether it is only the saved copy and whether monday is slow."""
    slow = monday_throttle.status()
    with _lock:
        snapshot = [(b["board_id"], b["name"], b["role"], b["read_at"], len(b["items"]), [{"created_at": i.get("created_at")} for i in b["items"]], bool(b.get("from_saved_copy"))) for b in _mirror.values()]
    from app.services import monday_push

    waiting = monday_push.staged_counts()["by_board"]
    return [{"board_id": bid, "name": name, "role": role, "label": ROLES.get(role, role), "read_at": read_at, "last_read": last_read(read_at), "items": n, "staged_changes": waiting.get(str(bid), 0),
             "last_updated": read_at, "from_saved_copy": saved, "stale": bool(saved or slow["slow"]), "monday_slow": slow["slow"], "retry_at": slow["retry_at"], **last_changed(bid, created)}
            for bid, name, role, read_at, n, created, saved in snapshot]


def status() -> Dict[str, Any]:
    """One answer for the boards screen strip: how many boards the app holds, when the newest read was, and whether monday is slow (and until when)."""
    slow = monday_throttle.status()
    with _lock:
        reads = [str(b.get("read_at") or "") for b in _mirror.values() if b.get("read_at")]
        saved = sum(1 for b in _mirror.values() if b.get("from_saved_copy"))
        loaded = len(_mirror)
    newest = max(reads) if reads else None
    note = slow["message"] if slow["slow"] else ("These boards are the copy saved before the last restart; the app is reading monday again." if saved else ("" if loaded else "No board has been read from monday yet."))
    from app.services import monday_push

    return {"staged_changes": monday_push.staged_counts()["total"], "loaded": loaded, "from_saved_copy": saved, "last_updated": newest, "last_read": last_read(newest) if newest else last_read(None), "stale": bool(slow["slow"] or saved),
            "monday_slow": slow["slow"], "retry_at": slow["retry_at"], "retry_in_seconds": slow["retry_in_seconds"], "message": note}


def load_saved() -> int:
    """At start-up: put back the last good copy of the boards (only boards not already read). Returns how many were loaded."""
    n = 0
    for bid, b in boards_cache.load().items():
        with _lock:
            if bid not in _mirror:
                _mirror[bid] = {**b, "from_saved_copy": True}
                n += 1
    from app.services import jobs_board

    if n and jobs_board.auto_sync_allowed():
        try:
            jobs_board.sync_all_monday_boards_to_jobs(True)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Could not sync cached monday boards into stored jobs: {exc}")
    return n


def _save_copy() -> None:
    with _lock:
        snap = {k: {kk: vv for kk, vv in v.items() if kk != "from_saved_copy"} for k, v in _mirror.items()}
    boards_cache.save(snap)


def _done_labels(role: str) -> set:
    raw = {"projects": settings.MILESTONE_DONE_LABELS, "vendors": settings.VENDOR_DONE_LABELS}.get(role, "")
    return {p.strip().casefold() for p in (raw or "").split(",") if p.strip()}


# Extra read-only columns the app works out for each kind of board (never written to monday). `key` is the name inside each row's "app" object.
APP_COLUMNS = {
    "projects": [{"key": "customer", "title": "Customer (from the linked job or quote request)"}],
    "vendors": [{"key": "po_received_on", "title": "PO received"}, {"key": "lead_start_on", "title": "Lead start"}, {"key": "eta_on", "title": "ETA"},
                {"key": "gate1_on", "title": "Gate 1 date (drawing approved)"}, {"key": "gate2_on", "title": "Gate 2 date (photos approved)"}],
    "rfqs": [{"key": "last_follow_up_at", "title": "Last follow up"}],
}


def _gate_days(job_ids: List[int]) -> Dict[tuple, str]:
    """(job id, gate) -> the day (business time zone) the gate was passed: approved, or passed by a manager's override. Revoked gates are left out."""
    from app.core.clock import business_date_of
    from app.core.database import SessionLocal
    from app.models.db_models import EngineerGateDB

    out: Dict[tuple, str] = {}
    if not job_ids:
        return out
    with SessionLocal() as db:
        for g in db.query(EngineerGateDB).filter(EngineerGateDB.job_id.in_(job_ids), EngineerGateDB.revoked_at.is_(None)).order_by(EngineerGateDB.id):
            if g.status in ("APPROVED", "OVERRIDDEN"):
                at = g.decided_at or g.override_at
                if at:
                    out[(g.job_id, g.gate)] = business_date_of(at).isoformat()
    return out


def _app_view(role: str) -> Dict[str, Dict[str, Any]]:
    """What the app makes of each item, keyed by the monday item id."""
    if role == "projects":
        from app.services.coordination import projects

        out = {m["item_id"]: {"state": m["state"], "days": m["days"], "owners": m.get("owner_emails") or [], "customer": None}
               for p in projects.overview()["projects"] for m in p["milestones"]}
        _fill_customers(out)
        return out
    if role == "vendors":
        from app.services.coordination import vendors

        rows = [j for j in vendors.overview(include_shipped=True)["jobs"] if j.get("monday_item_id")]
        from app.core.database import SessionLocal
        from app.models.db_models import PurchaseOrderDB, VendorJobDB

        with SessionLocal() as db:                                                      # vendor job -> its purchase order -> the job the gates belong to
            po_of = {v_id: po_id for v_id, po_id in db.query(VendorJobDB.id, VendorJobDB.purchase_order_id).filter(VendorJobDB.id.in_([j["id"] for j in rows] or [0]))}
            job_of = {p_id: jb for p_id, jb in db.query(PurchaseOrderDB.id, PurchaseOrderDB.job_id).filter(PurchaseOrderDB.id.in_([x for x in po_of.values() if x] or [0]))}
        job_for = {vid: job_of.get(po) for vid, po in po_of.items()}
        gates = _gate_days(sorted({x for x in job_for.values() if x}))
        return {j["monday_item_id"]: {"job_id": j["id"], "state": j["state"], "expected": j.get("expected"),
                                      "need_by": j.get("need_by"), "reasons": j.get("reasons") or [], "po_received_on": j.get("po_received_on"), "lead_start_on": j.get("lead_start_on"),
                                      "eta_on": j.get("eta_on"), "gate1_on": gates.get((job_for.get(j["id"]), 1)), "gate2_on": gates.get((job_for.get(j["id"]), 2))}
                for j in rows}
    if role == "rfqs":
        from app.core.database import SessionLocal
        from app.models.db_models import RfqDB
        from app.services.coordination import rfqs

        with SessionLocal() as db:
            chased = {r_id: at for r_id, at in db.query(RfqDB.id, RfqDB.last_follow_up_at)}
        return {r["monday_item_id"]: {"rfq_id": r["id"], "number": r["number"], "state": r.get("state"),
                                      "status": r["status"], "due_at": r.get("effective_due_at") or r.get("due_at"),
                                      "last_follow_up_at": chased[r["id"]].isoformat() if chased.get(r["id"]) else None}
                for r in rfqs.list_rfqs(open_only=False) if r.get("monday_item_id")}
    return {}


def _fill_customers(out: Dict[str, Dict[str, Any]]) -> None:
    """An engineering row's customer, when the row is linked to a job (the job holds the monday item id) or the job's quote request. A row with no link keeps None: nothing is guessed."""
    from app.core.database import SessionLocal
    from app.models.db_models import JobDB, RfqDB

    with SessionLocal() as db:
        claimed: Dict[str, List[Any]] = {}
        for j in db.query(JobDB).filter(JobDB.monday_item_id.isnot(None), JobDB.retired_at.is_(None)).order_by(JobDB.id):
            if str(j.monday_item_id) in out:
                claimed.setdefault(str(j.monday_item_id), []).append(j)
        for item_id, js in claimed.items():
            if len(js) != 1:                                                       # two jobs claim this row: the link is ambiguous, so no customer is shown
                continue
            j = js[0]
            cust = (j.customer or "").strip()
            if not cust and j.rfq_id:
                rfq = db.get(RfqDB, j.rfq_id)
                cust = (rfq.customer or "").strip() if rfq else ""
            out[item_id]["customer"] = cust or None


def _days_from(today: Any, iso: Optional[str]) -> Optional[int]:
    try:
        return (date.fromisoformat(str(iso)[:10]) - today).days if iso else None
    except ValueError:
        return None


def _fill_formulas(b: Dict[str, Any], rows: List[Dict[str, Any]]) -> set:
    """monday cannot hand over what its formula columns work out (they come through empty, and out of an Excel export blank).
    Where the app works the same thing out itself (VENDOR ETS, Target Date, the Days Left columns), the empty cells are filled with
    the app's figure and the column is marked `computed_by_app`, so screens and downloads show a value instead of a blank."""
    today = alerts.today()
    wanted = {}
    for c in b["columns"]:
        if c.get("type") != "formula":
            continue
        t = c["title"].casefold()
        if "vendor days" in t:
            wanted[c["id"]] = lambda a: _days_from(today, a.get("expected"))
        elif "customer days" in t:
            wanted[c["id"]] = lambda a: _days_from(today, a.get("need_by"))
        elif "target" in t:
            wanted[c["id"]] = lambda a: a.get("need_by")
        elif "ets" in t.split() or "ets" in t or "expected" in t:
            wanted[c["id"]] = lambda a: a.get("expected")
    filled: set = set()
    for row in rows:
        a = row.get("app") or {}
        for cid, fn in wanted.items():
            if (row["values"].get(cid) or "") == "" and a:
                v = fn(a)
                if v not in (None, ""):
                    row["values"] = {**row["values"], cid: str(v)}
                    filled.add(cid)
    return filled


def view(board_id: str, hide_done: bool = False) -> Dict[str, Any]:
    """The board as monday shows it, with the app's view beside each row.

    hide_done leaves out finished items (monday's "Not Complete" view on the
    Engineering board; on 2026 Orders, orders that left the vendor)."""
    with _lock:
        b = _mirror.get(str(board_id))
        if b is None:
            raise LookupError(f"Board {board_id} has not been read yet (is it set up, and is monday out of simulation?).")
        b = json.loads(json.dumps(b))
    app = _app_view(b["role"])
    done = _done_labels(b["role"])
    status_col = {"projects": settings.MILESTONE_STATUS_COLUMN_ID, "vendors": settings.VENDOR_STATUS_COLUMN_ID,
                  "rfqs": settings.RFQ_BOARD_STATUS_COLUMN_ID}.get(b["role"]) or "status"
    status_id = next((c["id"] for c in b["columns"] if status_col in (c["id"], c["title"])), "status")
    rows = []
    for item in b["items"]:
        if hide_done and (item["values"].get(status_id) or "").strip().casefold() in done:
            continue
        rows.append({**item, "app": app.get(item["id"])})
    computed = _fill_formulas(b, rows)
    return {**{k: v for k, v in b.items() if k not in ("items", "columns")},
            "columns": [{**c, "computed_by_app": True} if c["id"] in computed else c for c in b["columns"]],
            "label": ROLES.get(b["role"], b["role"]), "status_column": status_id, "hide_done": hide_done, "app_columns": APP_COLUMNS.get(b["role"], []), "items": rows}
