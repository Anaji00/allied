"""My day: ONE list of what is waiting on the signed-in person, whatever it is: approvals, drafts to send, problems, alerts, items where they hold the ball, mentions,
unread notes and shipments that need a look. Every row says what it is in a sentence, where it came from, what to click, and how old and how urgent it is.

Built from the sources each screen already uses (drafts, alerts, the ball, comments, engineering notes, orders, jobs, shipments), so nothing here is a second copy of the
rules. A snoozed alert is left out (the alert list does that). A viewer sees nothing; an approval is shown only to someone who may make it. Reading only.
"""

from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from app.config import settings
from app.core import memo
from app.core.logging import logger

_SEV = {"critical": 3, "high": 3, "warning": 2, "medium": 2, "normal": 1, "info": 0, "low": 0}
_APPROVAL_TOOLS = {"approve_po", "approve_design"}
NOTICE_DAYS = 2                                       # an information-only alert older than this is folded into one "older notices" row


def _days(iso: Any) -> int:
    try:
        at = datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return 0
    at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    return max(0, (datetime.now(timezone.utc) - at).days)


def _tidy(text: str) -> str:
    """Wording fixes for sentences built from several places: "today old" -> "from today", "for today" -> "since today", internal names spelt out."""
    t = str(text or "")
    for old, new in (("today old", "from today"), (" for today", " since today"), ("rfq_board", "Open RFQs board"), ("rfq board", "Open RFQs board")):
        t = t.replace(old, new)
    t = t.replace(".)", ")").replace("( ", "(").replace(" )", ")")
    while t.count(")") > t.count("(") and t.rstrip().endswith(")"):                      # a stray closing bracket from a sentence built in two places
        t = t.rstrip()[:-1].rstrip()
    if t.count("(") > t.count(")"):                                                       # an opening bracket that never closed
        t = t + ")"
    return t


_KIND_WORD = {"vendor": "the vendor", "customer": "the customer", "carrier": "the carrier", "forwarder": "the forwarder", "us": "us"}


def _person(name: Any) -> str:
    """A person's name written with capitals: "helen" -> "Helen", "kim roe" -> "Kim Roe". An email address or a name that already has capitals is left as it is."""
    n = str(name or "").strip()
    return n.title() if n and n == n.lower() and "@" not in n else n


def _age(days: int) -> str:
    return "today" if days <= 0 else "1 day" if days == 1 else f"{days} days"


def _act(label: str, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {"label": label, "method": method, "path": path, "body": body or {}}


_LINK_KEYS = (("/orders?kind=po&ref=", "po"), ("/orders?kind=rfq&ref=", "rfq"), ("/orders?kind=so&ref=", "order"), ("/jobs?shipment=", "shipment"), ("/jobs/", "job"))


def key_from_link(link: Any) -> Optional[str]:
    """The one key for the thing a row is about, read from where it opens: po:ID, rfq:NUMBER, order:SO, job:REF, shipment:ID. The same key on two rows means the same item, so a screen shows it once."""
    text = str(link or "")
    for prefix, kind in _LINK_KEYS:
        if text.startswith(prefix) and len(text) > len(prefix):
            ref = text[len(prefix):].split("&", 1)[0]
            return f"{kind}:{ref.removeprefix('draft-').removeprefix('id-') if kind == 'po' else ref}"
    return None


def with_key(row: Dict[str, Any]) -> Dict[str, Any]:
    """Give a row its item_key and open_link (the link it already has; item_key is null when the row is not about one item)."""
    row["open_link"] = row.get("open_link") or row.get("link")
    row["item_key"] = row.get("item_key") or key_from_link(row.get("open_link"))
    return row


def numbers_block(rows: List[Dict[str, Any]], need: int, everyone: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """THE numbers every Today header, tab and badge shows, all worked out from the same de-duplicated rows (never from another endpoint):
    need_you = the Needs-you list (the badge); waiting_others = everyone's waiting list (waiting_everyone.open); changed = followed things that changed; late = waiting_everyone.late;
    total_open = every row on the day plus every other waiting item (a ball row you own is counted once)."""
    w = everyone or {"open": 0, "late": 0}
    own_balls = sum(1 for r in rows if r["kind"] == "ball")
    return {"need_you": need, "waiting_others": int(w["open"]), "changed": sum(1 for r in rows if r["kind"] == "follow"), "late": int(w["late"]), "waiting_long": int(w["late"]), "past_due": int(w.get("past_due", 0)), "total_open": len(rows) + int(w["open"]) - own_balls,
            "basis": "one de-duplicated list; need_you is the badge, waiting_others is waiting_everyone.open"}


def wait_rule(b: Dict[str, Any], promised: Dict[int, Any], past_date: Dict[int, Any]) -> Dict[str, Any]:
    """THE rule for "waiting a long time" and for the Chase list (one place): an item with a PROMISED date is long only once that date has passed (a vendor promised Dec 30 is not late on Dec 12, however
    long ago it was asked); an item with no promised date is long once it has waited BALL_NUDGE_DAYS working days or more. {long, basis}: the row says which of the two it used."""
    d = int(b.get("days_waiting") or 0)
    ref = str(b.get("item_ref"))
    if b.get("item_type") == "vendor_job" and ref.isdigit() and promised.get(int(ref)):
        due = promised[int(ref)]
        if int(ref) in past_date:
            return {"long": True, "basis": f"{past_date[int(ref)].get('text') or 'past the promised date'} (promised {due})"}
        return {"long": False, "basis": f"promised {due}: not due yet"}
    return {"long": d >= settings.BALL_NUDGE_DAYS, "basis": f"waiting {d} day(s); counted long from {settings.BALL_NUDGE_DAYS}"}


def _promised_dates(holders: List[Dict[str, Any]]) -> Dict[int, Any]:
    ids = [int(b["item_ref"]) for b in holders if b.get("item_type") == "vendor_job" and str(b.get("item_ref")).isdigit()]
    if not ids:
        return {}
    from app.core.database import SessionLocal
    from app.models.db_models import VendorJobDB

    with SessionLocal() as db:
        return {i: str(p) for i, p in db.query(VendorJobDB.id, VendorJobDB.promised_on).filter(VendorJobDB.id.in_(ids)) if p}


def waiting_everyone() -> Dict[str, Any]:
    """Where the ball is across the business, counted ONCE per item (the same item_key the lists use), for the Waiting-on-others screen: open, late, escalated, by kind ("9 with us / 5 with a vendor")
    and by holder. It covers every holder, not only the signed-in person's own, so its numbers match the de-duplicated list the screen shows. Counts only; no money."""
    from app.core.database import SessionLocal
    from app.models.db_models import VendorJobDB
    from app.services.coordination import ball

    holders = [b for b in ball.list_open("all", include_derived=True) if not b.get("resolved")]
    po_of: Dict[int, Any] = {}
    ids = [int(b["item_ref"]) for b in holders if b.get("item_type") == "vendor_job" and str(b.get("item_ref")).isdigit()]
    if ids:
        with SessionLocal() as db:
            po_of = {i: po for i, po in db.query(VendorJobDB.id, VendorJobDB.purchase_order_id).filter(VendorJobDB.id.in_(ids))}
    best: Dict[str, Dict[str, Any]] = {}
    for b in holders:
        ref = str(b["item_ref"])
        if b.get("item_type") == "vendor_job" and ref.isdigit():
            key = f"po:{po_of[int(ref)]}" if po_of.get(int(ref)) else f"vendor_job:{ref}"
        else:
            key = key_from_link(_link(str(b["item_type"]), ref)) or f"{b['item_type']}:{ref}"
        if key not in best or int(b.get("days_waiting") or 0) > int(best[key].get("days_waiting") or 0):
            best[key] = b
    late_at = settings.BALL_NUDGE_DAYS
    try:
        from app.services import lateness

        past_date = lateness.for_vendor_jobs()                              # vendor orders really past the date the vendor promised (the one lateness helper)
    except Exception:  # noqa: BLE001 - the long-wait numbers still work
        past_date = {}

    def _past_due(b: Dict[str, Any]) -> bool:
        if b.get("item_type") == "vendor_job" and str(b.get("item_ref")).isdigit():
            return int(b["item_ref"]) in past_date
        return bool(b.get("overdue"))

    by_kind: Dict[str, Dict[str, Any]] = {}
    by_holder: Dict[Any, Dict[str, Any]] = {}
    late = esc = 0
    promised = _promised_dates(list(best.values()))
    for b in best.values():
        d = int(b.get("days_waiting") or 0)
        is_late, is_esc = wait_rule(b, promised, past_date)["long"], int(b.get("level") or 0) >= 2
        late, esc = late + is_late, esc + is_esc
        kind = str(b.get("ball_with") or "other")
        k = by_kind.setdefault(kind, {"kind": kind, "label": b.get("ball_label") or kind, "count": 0, "late": 0})
        k["count"] += 1
        k["late"] += is_late
        who = _person(b.get("ball_name") or b.get("ball_person") or "")
        if who:
            h = by_holder.setdefault((kind, who.casefold()), {"name": who, "kind": kind, "count": 0, "late": 0})
            h["count"] += 1
            h["late"] += is_late
    past = sum(1 for b in best.values() if _past_due(b))
    listed = []
    for k, b in sorted(best.items(), key=lambda kv: -int(kv[1].get("days_waiting") or 0)):
        who = _person(b.get("ball_name") or b.get("ball_person") or "") or None
        listed.append({"item_key": k, "item_type": b.get("item_type"), "item_ref": str(b.get("item_ref")), "label": b.get("label"), "ball_with": b.get("ball_with"), "ball_label": b.get("ball_label"), "holder": who,
                       "waiting_for": b.get("note") or None, "days_waiting": int(b.get("days_waiting") or 0), "past_due": _past_due(b), "waiting_long": wait_rule(b, promised, past_date)["long"], "basis": wait_rule(b, promised, past_date)["basis"], "level": int(b.get("level") or 0),
                       "open_link": _link(str(b.get("item_type")), str(b.get("item_ref")))})
    external = sum(k["count"] for kind, k in ((x["kind"], x) for x in by_kind.values()) if kind in _EXTERNAL)
    people_ext = len({h["name"].casefold() for h in by_holder.values() if h["kind"] in _EXTERNAL})
    return {"open": len(best), "with_others": external, "with_us": len(best) - external, "people_owing": people_ext, "late": late, "waiting_long": late, "past_due": past, "escalated": esc, "items": listed[:100], "items_total": len(listed), "by_kind": sorted(by_kind.values(), key=lambda x: -x["count"]),
            "by_holder": sorted(by_holder.values(), key=lambda x: (-x["late"], -x["count"]))[:15],
            "basis": "every holder, one count per item (the same item_key as the lists); by_kind adds up to open. late = waiting_long = waiting this many working days or more (NOT past a promised date); past_due = really past the date the vendor promised or the date set on the item"}


_RANK = {"approval": 0, "draft": 0, "new_request": 0, "problem": 0, "alert": 0, "ball": 1, "shipment": 2, "follow": 3}


def _rank(r: Dict[str, Any]) -> Optional[int]:
    kind = r.get("kind")
    if kind not in _RANK:
        return None
    if kind == "alert" and str(r.get("severity") or "").lower() in ("low", "info"):
        return 4
    return _RANK[kind]


def _one_per_item(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per item_key, in the order Needs you > Waiting on others > the rest > low-severity info alerts.
    Within the same rank, the most severe and oldest row wins. Mentions and notes are about a comment, not the item, and are never dropped."""
    ordered = sorted(rows, key=lambda r: (-_SEV.get(r.get("severity", "normal"), 1), -int(r.get("age_days") or 0)))
    best: Dict[str, int] = {}
    for r in ordered:
        k, rk = r.get("item_key"), _rank(r)
        if k and rk is not None:
            best[k] = min(best.get(k, 9), rk)
    seen: set = set()
    out = []
    for r in ordered:
        k, rk = r.get("item_key"), _rank(r)
        if k and rk is not None:
            if rk > best[k] or (k, rk) in seen:
                continue
            seen.add((k, rk))
        out.append(r)
    return out


_BATCH_TOOLS = {"add_rfq_to_monday": ("Add {n} RFQs to the Open RFQs board", "Add the RFQs")}


def _batch_board_adds(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Several "Add this RFQ to the Open RFQs board" drafts become ONE row with one approve (and one dismiss), keeping the oldest age. A single one stays as it is."""
    for tool, (sentence, label) in _BATCH_TOOLS.items():
        group = [r for r in rows if r.get("tool") == tool and r.get("draft_id")]
        if len(group) < 2:
            continue
        ids = [r["draft_id"] for r in group]
        versions = {r["draft_id"]: r.get("draft_version") for r in group}
        first = max(group, key=lambda r: r["age_days"])
        row = _row("draft", f"batch:{tool}", sentence.format(n=len(group)), f"{len(group)} drafts are waiting for your OK; one approve sends them all to the staging list",
                   _act(label, "POST", "/api/v1/assistant/actions/batch", {"ids": ids, "versions": versions, "confirm": True}), "/inbox", first["age_days"],
                   secondary=[_act("Dismiss all", "POST", "/api/v1/assistant/actions/batch", {"ids": ids, "confirm": False})])
        row.update(tool=tool, count=len(group), draft_ids=ids, item_key=None)
        rows = [r for r in rows if r not in group] + [row]
    return rows


def _quote_keys(rows: List[Dict[str, Any]]) -> Dict[str, str]:
    """For alert rows: a link or item_key -> the ONE key of the quote it is about. A quote request and the job it became are the same quote ("rfq:NUMBER"), and an alert may point at either (/rfqs?id=ID,
    /jobs/REF, /orders?kind=rfq&ref=NUMBER)."""
    import re

    from app.core.database import SessionLocal
    from app.models.db_models import JobDB, RfqDB

    links = {str(r.get("open_link") or r.get("link") or "") for r in rows if r.get("kind") == "alert"}
    keys = {str(r.get("item_key") or "") for r in rows if r.get("kind") == "alert"}
    out: Dict[str, str] = {}
    if not (links or keys):
        return out
    with SessionLocal() as db:
        for t in links | keys:
            m = re.match(r"/rfqs\?id=(\d+)", t)
            if m:
                r = db.get(RfqDB, int(m.group(1)))
                if r is not None:
                    out[t] = r.number
                continue
            m = re.match(r"(?:/orders\?kind=rfq&ref=|rfq:)(.+)$", t)
            if m:
                out[t] = m.group(1).split("&", 1)[0]
                continue
            m = re.match(r"(?:/jobs/|job:)([^/?&]+)", t)
            if m:
                j = db.query(JobDB).filter(JobDB.ref == m.group(1)).first()
                if j is not None and j.rfq_id:
                    r = db.get(RfqDB, j.rfq_id)
                    if r is not None:
                        out[t] = r.number
    return out


def _collapse_alerts(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Alerts about the same item (or with the same words) are one row: the most severe, then the oldest, with a count and one "Dismiss all"."""
    import re

    groups: Dict[str, List[Dict[str, Any]]] = {}
    quote_of = _quote_keys(rows)
    for r in rows:
        if r.get("kind") == "alert":
            kind_words = re.sub(r"[:(\d].*$", "", str(r.get("sentence") or "").casefold()).strip()                      # "quote overdue", "quote due"...
            quote = quote_of.get(r.get("item_key") or "") or quote_of.get(str(r.get("open_link") or ""))
            key = (f"q:{kind_words}:{quote}" if quote else None) or r.get("item_key") or "t:" + re.sub(r"\d+", "#", str(r.get("sentence") or "").casefold())
            groups.setdefault(key, []).append(r)
    drop: List[Dict[str, Any]] = []
    for g in groups.values():
        if len(g) < 2:
            continue
        g.sort(key=lambda r: (-_SEV.get(r["severity"], 1), -r["age_days"]))
        top, rest = g[0], g[1:]
        ids = [str(r["id"]).split(":", 1)[-1] for r in g]
        top["count"] = len(g)
        top["reason"] = f"{top['reason']} ({len(g)} alerts about this)"
        top["other_actions"] = list(top.get("other_actions") or []) + [_act(f"Dismiss all {len(g)}", "POST", "/api/v1/my-day/dismiss-alerts", {"ids": ids})]
        drop.extend(rest)
    return [r for r in rows if r not in drop]


_QUOTE_KINDS = ("alert", "rfq")


def _merge_quote_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """ONE row for one quote: an overdue alert, the "new quote request: take it and reply" row and anything about the job the request became are all the same quote. The row with the best action
    (the request's own "take it and reply" first, then the most severe) stays, with `count` and `also` (what the others said); the rest go."""
    by_quote: Dict[str, List[Dict[str, Any]]] = {}
    cands = [r for r in rows if r.get("kind") in _QUOTE_KINDS]
    probe = [{"kind": "alert", "item_key": r.get("item_key"), "open_link": r.get("open_link") or r.get("link"), "link": r.get("link")} for r in cands]
    quote_of = _quote_keys(probe)
    for r in cands:
        q = quote_of.get(r.get("item_key") or "") or quote_of.get(str(r.get("open_link") or r.get("link") or ""))
        if q:
            by_quote.setdefault(q, []).append(r)
    drop: List[Dict[str, Any]] = []
    for g in by_quote.values():
        if len(g) < 2 or not any(r.get("kind") in ("alert", "rfq") for r in g):
            continue
        g.sort(key=lambda r: (0 if r.get("kind") == "rfq" else 1, -_SEV.get(r.get("severity", "normal"), 1), -int(r.get("age_days") or 0)))
        top, rest = g[0], g[1:]
        top["count"] = sum(int(r.get("count") or 1) for r in g)
        top["also"] = [str(r.get("sentence") or "")[:160] for r in rest]
        top["severity"] = max((r.get("severity", "normal") for r in g), key=lambda v: _SEV.get(v, 1))
        top["age_days"] = max(int(r.get("age_days") or 0) for r in g)
        top["age"] = _age(top["age_days"])
        ids = [str(r["id"]).split(":", 1)[-1] for r in g if r.get("kind") == "alert"]
        crit = next((r for r in rest if r.get("kind") == "alert" and _SEV.get(r.get("severity", "normal"), 1) >= 3), None)
        if crit is not None:                                                   # a critical alert is never lost behind the "take it" row: its words lead the sentence, its id is listed
            top["sentence"] = (str(crit.get("sentence") or "") + " | " + str(top.get("sentence") or ""))[:300]
        top["alert_ids"] = [f"alert:{i}" for i in ids]
        if ids:
            top["other_actions"] = list(top.get("other_actions") or []) + [_act(f"Dismiss the {len(ids)} alert(s) about this quote", "POST", "/api/v1/my-day/dismiss-alerts", {"ids": ids})]
        drop.extend(rest)
    return [r for r in rows if r not in drop]


def _row(kind: str, ref: str, sentence: str, reason: str, action: Dict[str, Any], link: str, days: int, severity: str = "normal", secondary: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    return {"id": f"{kind}:{ref}", "kind": kind, "sentence": " ".join(str(sentence).split())[:300], "reason": reason, "primary_action": action, "other_actions": secondary or [],
            "link": link or "/", "age": _age(days), "age_days": days, "severity": severity}


def _dedupe(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The same fact never appears twice on Today: one row per (id, link) (the most severe, then the oldest, wins), and a "followed item changed" row is dropped when another actionable row already points at that same item."""
    best: Dict[Any, Dict[str, Any]] = {}
    for r in rows:
        k = (r["id"], r.get("link") or "")
        if k not in best or (-_SEV.get(r["severity"], 1), -r["age_days"]) < (-_SEV.get(best[k]["severity"], 1), -best[k]["age_days"]):
            best[k] = r
    kept = [best[(r["id"], r.get("link") or "")] for r in rows if best[(r["id"], r.get("link") or "")] is r]
    linked = {r["link"] for r in kept if r["kind"] != "follow" and str(r.get("severity") or "").lower() not in ("low", "info")}
    return [r for r in kept if not (r["kind"] == "follow" and r["link"] in linked)]


def _link(kind: str, ref: str) -> str:
    return {"rfq": f"/orders?kind=rfq&ref={ref}", "job": f"/jobs/{ref}", "shipment": f"/jobs?shipment={ref}", "order": f"/orders?kind=so&ref={ref}",
            "vendor_job": "/vendors", "project": "/projects", "board_item": "/boards"}.get(kind, "/")


def _open_real_pages(rows: List[Dict[str, Any]]) -> None:
    """The link a row opens must open that very record. A quote request opens on the quote-request page (/rfqs?id=<id>), not on the Orders list (which would say "No orders yet"). item_key is already
    set from the old form, so counts and de-duplication are unchanged."""
    import re

    pat = re.compile(r"^/orders\?kind=rfq&ref=([^&\s]+)$")
    wanted = {m.group(1) for r in rows for f in ("open_link", "link") for m in [pat.match(str(r.get(f) or ""))] if m}
    if not wanted:
        return
    from app.core.database import SessionLocal
    from app.models.db_models import RfqDB

    with SessionLocal() as db:
        ids = {n: i for i, n in db.query(RfqDB.id, RfqDB.number).filter(RfqDB.number.in_(wanted))}
    for r in rows:
        for f in ("open_link", "link"):
            m = pat.match(str(r.get(f) or ""))
            if m and m.group(1) in ids:
                r[f] = f"/rfqs?id={ids[m.group(1)]}"


def _po_facts(po_id: Any, vendor: Any, lines: Any, job_id: Any, money: bool, number: Any = None, known: bool = False) -> Dict[str, Any]:
    """What a Today line about a purchase order needs so nobody has to open it: vendor, job reference, an open link, a short summary of its lines and, for money roles only, the amount."""
    from app.core.database import SessionLocal
    from app.models.db_models import JobDB
    from app.services.coordination import purchase_orders

    ref = None
    if job_id:
        with SessionLocal() as db:
            j = db.get(JobDB, job_id)
            ref = j.ref if j is not None else None
    ls = [x for x in (lines or []) if isinstance(x, dict)]
    parts = [f"{x.get('quantity') or x.get('qty') or ''} x {str(x.get('description') or x.get('item') or '')[:40]}".strip() for x in ls[:3]]
    summary = "; ".join(p for p in parts if p.strip(" x")) + (f"; and {len(ls) - 3} more" if len(ls) > 3 else "")
    out: Dict[str, Any] = {"vendor": vendor, "job_ref": ref, "po_id": po_id, "open_link": purchase_orders.po_link(po_id, number, known=known), "line_summary": summary or None, "line_count": len(ls)}
    if money:
        out["amount"] = purchase_orders.lines_total(lines)
        out["currency"] = "USD"
    return out


def _approve_facts(po_id: Any, lines: Any, job_id: Any, user: Dict[str, Any], customer_ordered: Any = None) -> Dict[str, Any]:
    """For an "Approve PO" row, so the screen can say "Approve PO to Zibo, $3,200 -> orders@zibo.test" before the one click: the address the PO will go to (this PO's, the last one used for the vendor, or the
    vendor list's; null with a plain reason when there is none), the number of lines, and whether the click should ask first (no price, no address, the customer-PO rule, or an amount above
    APPROVE_CONFIRM_ABOVE). Managers and administrators only (the row itself is theirs alone)."""
    from app.services import job_checklist
    from app.services.coordination import jobs, purchase_orders

    ls = [x for x in (lines or []) if isinstance(x, dict)]
    try:
        pre = purchase_orders.prefill(int(po_id), user)
        email, source, vid = pre.get("vendor_email"), pre.get("email_source"), pre.get("vendor_id")
    except Exception:  # noqa: BLE001 - the facts are a help, never a reason to lose the row
        email, source, vid = None, None, None
    why = []
    if not ls or any(not (x.get("unit_cost") or x.get("unit_price")) for x in ls):
        why.append("A line has no price yet.")
    if not email:
        why.append("There is no email address for this vendor yet: add one before the purchase order can be sent.")
    try:
        if customer_ordered is None:
            customer_ordered = (jobs.ordering_facts([job_id]).get(job_id) or {}).get("customer_ordered")
        if job_checklist.gate_on() and not customer_ordered:
            why.append("The customer's PO is not in yet; approving needs a written reason.")
    except Exception:  # noqa: BLE001
        pass
    above = float(getattr(settings, "APPROVE_CONFIRM_ABOVE", 0.0) or 0.0)
    if above and float(purchase_orders.lines_total(lines) or 0) > above:
        why.append("The amount is above the limit for a one-click approval.")
    return {"vendor_id": vid, "email": email, "email_source": source, "email_reason": None if email else "No email address on this purchase order, on an earlier one for this vendor, or in the vendor list.",
            "lines_count": len(ls), "confirm_needed": {"required": bool(why), "why": " ".join(why) or None}}


@memo.scoped
def items(user: Dict[str, Any]) -> Dict[str, Any]:
    role = user.get("role") or "VIEWER"
    email = (user.get("email") or "").strip().lower()
    if role == "VIEWER" or not email:
        return {"total": 0, "need_action": 0, "badge": 0, "counts": {}, "numbers": {"need_you": 0, "waiting_others": 0, "changed": 0, "late": 0, "total_open": 0}, "waiting_on_others": {"open": 0, "late": 0, "escalated": 0}, "waiting_everyone": None, "items": []}
    rows: List[Dict[str, Any]] = []

    def part(name: str, fn) -> None:
        try:
            rows.extend(fn())
        except Exception as exc:  # noqa: BLE001 - one broken source never blanks the day
            logger.warning(f"My day: {name} unavailable: {type(exc).__name__}")

    manager = role in ("MANAGER", "ADMIN")

    def drafts() -> List[Dict[str, Any]]:
        from app.services.assistant import agent

        out = []
        seen = set()
        for d in sorted(agent.pending(user), key=lambda x: str(x.get("created_at") or "")):                   # oldest first: one row per target, and it keeps its true age
            who = str((d.get("args") or {}).get("to") or "").casefold()
            if (d["summary"].split("\n", 1)[0], who) in seen:
                continue
            seen.add((d["summary"].split("\n", 1)[0], who))
            approval = d.get("tool") in _APPROVAL_TOOLS
            out.append(_row("approval" if approval else "draft", str(d["id"]), d["summary"].split("\n", 1)[0], "A draft is waiting for your OK" + (f" ({str(d['why'][0]).strip().rstrip('.')})" if d.get("why") else ""),
                            _act("Approve" if approval else "Send it", "POST", f"/api/v1/assistant/actions/{d['id']}", {"confirm": True}), "/inbox", _days(d.get("created_at")),
                            secondary=[_act("Dismiss", "POST", f"/api/v1/assistant/actions/{d['id']}", {"confirm": False})]))
            out[-1].update(tool=d.get("tool"), draft_version=d.get("version"), draft_id=str(d["id"]))
        return out

    def new_requests() -> List[Dict[str, Any]]:
        """New quote requests nobody owns yet: they need someone to take them, so they count under "Needs you"."""
        from sqlalchemy import func, or_

        from app.core.database import SessionLocal
        from app.models.db_models import RfqDB

        with SessionLocal() as db:
            found = db.query(RfqDB).filter(RfqDB.status == "NEW", or_(RfqDB.owner_email.is_(None), func.trim(RfqDB.owner_email) == "")).order_by(RfqDB.id).limit(30).all()
            data = [(r.id, r.number, r.customer, r.subject, r.received_at, r.contact_email) for r in found]
        from app.services import contact_book

        out = []
        for rid, num, cust, subj, at, contact in data:
            row = _row("rfq", str(rid), f"New quote request {num}" + (f" from {cust}" if str(cust or "").strip() else "") + (f": {str(subj)[:80]}" if str(subj or "").strip() else ""),
                       "A new quote request that nobody owns yet", _act("Take it", "PATCH", f"/api/v1/records/rfq/{rid}", {"field": "owner_email", "text": email}), _link("rfq", str(num)), _days(at))
            have = bool(str(contact or "").strip()) and contact_book.valid_address(contact)
            hint = {} if have else contact_book.saved_customer_address(cust, rid)
            sug = hint.get("suggestion") if hint else None
            row.update(rfq_id=rid, needs_address=not have and not hint.get("email"), address_hint=({"email": hint["email"], "email_source": hint["email_source"]} if hint.get("email") else None),
                       address_suggestion=sug or None,
                       contact_email=(contact or None) if have else None)                   # the screen asks for the address FIRST (before the reply is drafted), or offers the saved one
            out.append(row)
        return out

    def approvals() -> List[Dict[str, Any]]:
        if not manager:
            return []
        from app.core.database import SessionLocal
        from app.models.db_models import PurchaseOrderDB
        from app.services.coordination import jobs, purchase_orders

        out = []
        for j in jobs.approval_candidates():
            if True:
                out.append(_row("approval", f"design:{j['ref']}", f"Approve the design on {j['ref']} {j['title']}", "The vendor's price is in; the design needs a manager before a purchase order can be approved",
                                _act("Approve design", "POST", f"/api/v1/jobs/{j['ref']}/design/approve"), _link("job", j["ref"]), _days(j.get("updated_at"))))
        limit = float(getattr(settings, "PO_APPROVAL_LIMIT", 0.0) or 0.0)
        with SessionLocal() as db:
            drafts_ = [(r.id, r.po_number, r.vendor, r.job_id, r.lines, r.created_at) for r in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.status == "DRAFT").limit(100)]
        from app.services import job_checklist

        facts_ = jobs.ordering_facts([d[3] for d in drafts_])
        for pid, number, vendor, job_id, lines, made in drafts_:
            f = facts_.get(job_id) or {}
            if job_checklist.gate_on() and not f.get("customer_ordered"):
                continue                                                                         # locked until the customer's PO is in (the job's checklist says so); an override is a deliberate act on the job
            if not f.get("design_approved") or (limit and purchase_orders.lines_total(lines) > limit and role != "ADMIN"):
                continue
            row = _row("approval", f"po:{pid}", f"Approve the purchase order to {vendor}", "A drafted purchase order is waiting for a manager's approval",
                       _act("Approve PO", "POST", f"/api/v1/purchase-orders/{pid}/approve"), purchase_orders.po_link(pid, number, known=True), _days(made.isoformat() if made else None))
            row.update(_po_facts(pid, vendor, lines, job_id, money=True, number=number, known=True))                     # managers and administrators only reach this list, so the amount may be shown
            row.update(_approve_facts(pid, lines, job_id, user, f.get("customer_ordered")))
            out.append(row)
        with SessionLocal() as db:                                                               # approved but never sent (a failed one-click send, or email was off): never vanishes
            stuck = [(r.id, r.po_number, r.vendor, r.job_id, r.lines, r.approved_at, (r.revision_marks or {}).get("send_queued")) for r in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.status == "APPROVED").limit(200)
                     if isinstance(r.revision_marks, dict) and r.revision_marks.get("send_queued")]
        for pid, number, vendor, job_id, lines, at, mark in stuck:
            why = str((mark or {}).get("reason") or "the email did not go out")
            row = _row("approval", f"po-send:{pid}", f"Approved, not sent: purchase order {number or ''} to {vendor}".replace("  ", " "), f"Approved but not sent: {why}",
                       _act("Send it", "POST", f"/api/v1/purchase-orders/{pid}/send", {"approve_and_send": True}), purchase_orders.po_link(pid, number, known=True), _days(at.isoformat() if at else None), "high")
            row.update(_po_facts(pid, vendor, lines, job_id, money=True, number=number, known=True))
            row.update(_approve_facts(pid, lines, job_id, user))
            row["approved_not_sent"] = True
            out.append(row)
        return out

    def problems() -> List[Dict[str, Any]]:
        from app.core.database import SessionLocal
        from app.models.db_models import OrderDB

        out = []
        with SessionLocal() as db:
            for o in db.query(OrderDB).filter(OrderDB.status.in_(("VALIDATION_ERROR", "SAGE_ERROR"))).order_by(OrderDB.created_at.desc()).limit(50):
                if manager or (o.created_by or "").lower() == email:
                    out.append(_row("problem", o.sales_order_number, f"Order {o.sales_order_number} for {o.customer_name} needs a person: " + ("a check failed" if o.status == "VALIDATION_ERROR" else "Sage did not take it"),
                                    "An order that could not go through", _act("Open", "LINK", _link("order", o.sales_order_number)), _link("order", o.sales_order_number),
                                    _days(o.created_at.isoformat() if o.created_at else None), "high"))
        return out

    def alerts() -> List[Dict[str, Any]]:
        from app.services.coordination import notify

        out, old_info = [], []
        for n in notify.inbox(email, open_only=True, limit=100):
            d = _days(n["created_at"])
            sev = str(n["severity"]).lower()
            if sev in ("info", "low"):
                if d > NOTICE_DAYS:
                    old_info.append((n, d))
                    continue
                out.append(_row("alert", str(n["id"]), n["title"], f"For your information, {_age(d)} old: nothing to do but dismiss it", _act("Dismiss", "POST", f"/api/v1/alerts/{n['id']}/acknowledge"),
                                n.get("link") or "/alerts", d, "low"))
                continue
            why = "An urgent alert" if sev in ("critical", "high") else "A warning"
            out.append(_row("alert", str(n["id"]), n["title"], f"{why} for you, {_age(d)} old", _act("Mark handled", "POST", f"/api/v1/alerts/{n['id']}/acknowledge"),
                            n.get("link") or "/alerts", d, "high" if sev in ("critical", "high") else "normal", secondary=[_act("Snooze a day", "POST", f"/api/v1/alerts/{n['id']}/snooze", {"hours": 24})]))
        if old_info:
            oldest = max(d for _n, d in old_info)
            out.append(_row("notice", "older", f"{len(old_info)} older notice{'s' if len(old_info) != 1 else ''}", f"For your information only, up to {_age(oldest)} old: nothing to do but dismiss them",
                            _act("Dismiss them all", "POST", "/api/v1/my-day/dismiss-notices"), "/alerts", oldest, "low"))
        return out

    def balls() -> List[Dict[str, Any]]:
        from app.services.coordination import ball

        out = []
        for b in ball.list_open("me", email, include_derived=False)[:40]:
            d = int(b.get("days_waiting") or 0)
            mine = (b.get("ball_person") or "").lower() == email
            holder = "you" if mine else _person(b.get("ball_name") or b.get("ball_label") or "someone")
            label = b.get("label") or b["item_ref"]
            label = label[:1].upper() + label[1:]                                               # "a board item" -> "A board item"
            if holder.islower():                                                                  # a plain lowercase name from a board cell: "helen" -> "Helen"
                holder = holder.title()
            same = holder.casefold() in label.casefold()                                          # "KINGCERA PO 9234 waiting on KINGCERA" says nothing new
            sentence = f"{label}: the ball is with you" if mine else (f"{label}: waiting on {_KIND_WORD.get(str(b.get('ball_with') or ''), 'the other side')} {holder}" if same else f"{label}: waiting on {holder}")
            row = _row("ball", f"{b['item_type']}:{b['item_ref']}", sentence + (f" ({b['note']})" if b.get("note") else ""),
                       f"Waiting on you for {_age(d)}" if mine else f"You own this and it has waited on {holder} for {_age(d)}", _act("Open", "LINK", _link(str(b["item_type"]), str(b["item_ref"]))),
                       _link(str(b["item_type"]), str(b["item_ref"])), d, "high" if b.get("overdue") or d >= settings.BALL_NUDGE_DAYS else "normal")
            row["ball_with"] = {"kind": b.get("ball_with"), "label": b.get("ball_label"), "name": holder, "person": b.get("ball_person"), "mine": mine, "level": int(b.get("level") or 0)}
            if b.get("item_type") == "vendor_job" and str(b["item_ref"]).isdigit():                  # a vendor order is the purchase order it made: one key, whichever box shows it
                facts = _vendor_job_facts(int(b["item_ref"]), False)
                if facts.get("po_id"):
                    row["item_key"], row["open_link"] = f"po:{facts['po_id']}", facts.get("open_link")
                else:
                    row["item_key"] = f"vendor_job:{b['item_ref']}"
            out.append(row)
        return out

    def mentions() -> List[Dict[str, Any]]:
        from app.services.coordination import updates

        out = []
        for m in updates.mentions_of(email, 7, 20):
            out.append(_row("mention", str(m["id"]), f"{m['author_name']} mentioned you: {m['body'][:140]}", f"A comment on {m['item_type'].replace('_', ' ')} {m['item_ref']}",
                            _act("Open", "LINK", _link(m["item_type"], m["item_ref"])), _link(m["item_type"], m["item_ref"]), _days(m["created_at"])))
        return out

    def notes() -> List[Dict[str, Any]]:
        from app.services.coordination import eng_notes

        return [_row("note", str(n["id"]), f"Engineering note: {str(n.get('text') or '')[:140]}", "An engineering note you have not read", _act("Open", "LINK", "/boards"), "/boards", _days(n.get("created_at")))
                for n in eng_notes.list_notes(for_email=email, days=14) if email in [u.lower() for u in n.get("unread", [])]][:20]

    def ships() -> List[Dict[str, Any]]:
        from app.services.coordination import notify, shipments

        on = notify.today()
        out = []
        for s in shipments.list_shipments(include_finished=False):
            if (s.get("owner_email") or "").lower() == email:
                fl = shipments.flags(s, on)
                if fl:
                    out.append(_row("shipment", str(s["id"]), f"Shipment {s.get('reference') or s.get('container_no') or s['id']}: {', '.join(fl)}", "A shipment of yours that needs a look",
                                    _act("Open", "LINK", _link("shipment", str(s["id"]))), _link("shipment", str(s["id"])), 0, "high" if "late" in fl else "normal"))
        return out

    def follows() -> List[Dict[str, Any]]:
        from app.services import follow

        out = []
        for f in follow.following(user)["items"]:
            if not f["changed_since_seen"]:
                continue
            what = follow.sentence(user, f["item_kind"], f["item_ref"])
            out.append(_row("follow", f"{f['item_kind']}:{f['item_ref']}", f"{f['title']} changed since you looked" + (f": {what}" if what else ""), "You follow this and it changed after you last looked",
                            _act("Mark seen", "POST", "/api/v1/seen", {"item_kind": f["item_kind"], "item_ref": f["item_ref"]}), f["link"], 0))
        return out

    for name, fn in (("follows", follows), ("drafts", drafts), ("new_requests", new_requests), ("approvals", approvals), ("problems", problems), ("alerts", alerts), ("ball", balls), ("mentions", mentions), ("notes", notes), ("shipments", ships)):
        part(name, fn)
    rows = _dedupe(rows)
    rows = [with_key(r) for r in rows]
    rows = _one_per_item(rows)
    rows = _merge_quote_rows(_collapse_alerts(_batch_board_adds(rows)))
    rows.sort(key=lambda r: (-_SEV.get(r["severity"], 1), -r["age_days"]))
    counts: Dict[str, int] = {}
    for r in rows:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    need = sum(1 for r in rows if r["severity"] != "low")                  # what really needs the person: the headline, the badge and /me/needs all say this number
    for r in rows:                                                          # plain words: no "today old", no "waited ... for today", no internal board names
        r["sentence"], r["reason"] = _tidy(r["sentence"]), _tidy(r["reason"])
    waiting = [r for r in rows if r["kind"] == "ball" and not (r.get("ball_with") or {}).get("mine")]
    summary = {"open": len(waiting), "late": sum(1 for r in waiting if r["age_days"] >= settings.BALL_NUDGE_DAYS), "escalated": sum(1 for r in waiting if int((r.get("ball_with") or {}).get("level") or 0) >= 2),
               "basis": "the same de-duplicated list as items: an item that already has a row higher up is counted once, there"}
    try:
        everyone = waiting_everyone()
    except Exception as exc:  # noqa: BLE001 - the day works without the totals
        logger.warning(f"My day: waiting totals unavailable: {type(exc).__name__}")
        everyone = None
    saved = None
    if manager:                                                                                    # managers only: about how much typing the app saved; an estimate, no money
        try:
            from app.services import time_saved

            saved = time_saved.overall()
        except Exception as exc:  # noqa: BLE001 - the day works without it
            logger.warning(f"My day: time saved unavailable: {type(exc).__name__}")
    _open_real_pages(rows)
    out_day = {"total": len(rows), "need_action": need, "badge": need, "counts": counts, "numbers": numbers_block(rows, need, everyone), "waiting_on_others": summary, "waiting_everyone": everyone, "items": rows}
    if saved is not None:
        out_day["time_saved"] = saved
    return out_day


# ----------------------------------------------------------------------------- the morning brief

def _brief_link(line: str) -> str:
    low = line.casefold()
    if "waiting for your ok" in low:
        return "/inbox"
    if low.startswith("drawing overdue"):
        return "/boards"
    if "waiting on you" in low:
        return "/jobs"
    if "email" in low and "waiting on a person" in low:
        return "/inbox"
    if " po " in low or "late" in low or "will miss" in low:
        return "/orders?kind=po"
    return "/"


def brief(user: Dict[str, Any]) -> Dict[str, Any]:
    """The morning brief as data: a headline and one sentence with a link per thing, in the business timezone (the same lines the morning message uses)."""
    from app.services.coordination import notify, secretary, updates

    email = (user.get("email") or "").strip().lower()
    now = notify.now_local()
    name = next((p["name"].split()[0] for p in updates.people() if p["email"] == email and p["name"] and "@" not in p["name"]), "")
    lines = secretary.brief_for(email) if email and user.get("role") != "VIEWER" else []
    when = f"{now.strftime('%A')} {now.day} {now.strftime('%B')}"
    greeting = "Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 17 else "Good evening"
    need = items_cached(user)["need_action"] if email and user.get("role") != "VIEWER" else 0                 # the same count as the rows on the Today list that need action
    headline = (f"{greeting}{', ' + name if name else ''}. It is {when}. " + (f"{need} thing{'s' if need != 1 else ''} need{'s' if need == 1 else ''} you." if need else "Nothing is waiting on you."))
    return {"headline": headline, "date": now.date().isoformat(), "timezone": str(getattr(now.tzinfo, "key", None) or now.tzname() or ""), "count": len(lines), "need_action": need,
            "items": [{"sentence": ln, "link": _brief_link(ln)} for ln in lines]}


# ----------------------------------------------------------------------------- meeting prep

PREP_KINDS = ("job", "customer", "vendor")


def _emails(queries: List[str], limit: int = 8) -> List[Dict[str, Any]]:
    from app.services import mail_log

    seen: Dict[Any, Dict[str, Any]] = {}
    for q in [x for x in queries if x and len(str(x)) >= 3][:6]:
        for m in mail_log.list_mail(q=str(q), days=120, limit=20, include_quiet=True)["mail"]:
            seen.setdefault(m.get("id"), m)
    rows = sorted(seen.values(), key=lambda m: str(m.get("received_at") or m.get("created_at") or ""), reverse=True)[:limit]
    return [{"at": m.get("received_at") or m.get("created_at"), "from": m.get("sender"), "subject": m.get("subject"), "direction": m.get("direction"), "category": m.get("category"),
             "summary": (m.get("summary") or "")[:200]} for m in rows]


def _po_view(po: Dict[str, Any], manager: bool = False) -> Dict[str, Any]:
    return {"id": po["id"], "po_number": po.get("po_number"), "vendor": po.get("vendor"), "status": po.get("status_word") or po.get("status"), "raw_status": po.get("status"), "total": po.get("total") if manager else None,
            "sent_at": po.get("sent_at"), "good_thru": po.get("good_thru"),
            "revisions": [{"line": r["line"], "revision_sent": r["revision_sent"], "revision_acked": r["revision_acked"], "mismatch": r["mismatch"]} for r in po.get("revisions", [])],
            "drawing_mismatch_lines": po.get("revision_mismatch") or []}


def _comments(item_type: str, ref: str, n: int = 5) -> List[Dict[str, Any]]:
    from app.services.coordination import updates

    return [{"author": c["author_name"], "at": c["created_at"], "body": c["body"][:300]} for c in updates.thread(item_type, ref, include_notes=False)[-n:]]


def prep(kind: str, ref: str, manager: bool = False) -> Dict[str, Any]:
    """Everything to know before a call or meeting about a job, a customer or a vendor, in one place, with a copy-ready text form. Reading only; for staff."""
    from app.core.database import SessionLocal
    from app.models.db_models import OrderDB, PurchaseOrderDB
    from app.services.coordination import jobs, purchase_orders, rfqs, shipments

    if kind not in PREP_KINDS:
        raise ValueError(f"Prepare for one of: {', '.join(PREP_KINDS)}.")
    ref = " ".join(str(ref or "").split())
    if not ref or len(ref) > 120:
        raise ValueError("Say which one.")
    out: Dict[str, Any] = {"kind": kind, "ref": ref, "title": ref, "emails": [], "pos": [], "rfqs": [], "shipments": [], "jobs": [], "ball": None, "comments": []}
    ships = shipments.list_shipments()

    def ship_rows(po_numbers: List[str]) -> List[Dict[str, Any]]:
        refs = {f"PO {n}" for n in po_numbers if n}
        return [{"id": s["id"], "reference": s.get("reference"), "status": s.get("status_word"), "eta": s.get("eta_current") or s.get("eta_original"), "forwarder": s.get("forwarder")}
                for s in ships if s.get("reference") in refs]

    if kind == "job":
        j = jobs.get(ref, staff=True)
        out.update(title=f"{j['ref']} {j['title']}", customer=j["customer"], stage=j["stage_word"], ball=j.get("ball"), next_steps=[n["text"] for n in j.get("next_steps", [])])
        pos = [purchase_orders.get(p["id"]) for p in j["purchase_orders"] if p.get("id")]
        out["pos"] = [_po_view(p, manager) for p in pos]
        if j.get("rfq"):
            r = rfqs.get(j["rfq"]["number"])
            out["rfqs"] = [{"number": r["number"], "subject": r.get("subject"), "status": r.get("status"), "due": r.get("effective_due_at")}]
            out["comments"] = _comments("rfq", r["number"])
        out["shipments"] = ship_rows([p.get("po_number") for p in pos])
        out["emails"] = _emails([j["rfq"]["number"] if j.get("rfq") else "", j["ref"]] + [p["vendor"] for p in pos if p.get("vendor")])
    elif kind == "customer":
        name = ref
        for r in rfqs.list_rfqs(open_only=False, limit=2000):
            if jobs.same_customer(name, r.get("customer") or ""):
                out["rfqs"].append({"number": r["number"], "subject": r.get("subject"), "status": r.get("status"), "due": r.get("effective_due_at")})
        out["rfqs"] = sorted(out["rfqs"], key=lambda r: r["number"], reverse=True)[:15]                  # the newest fifteen
        out["jobs"] = [{"ref": j["ref"], "title": j["title"], "stage": j["stage_word"]} for j in jobs.list_jobs("", "", name, 30, 0)["items"] if jobs.same_customer(name, j.get("customer") or "")]
        with SessionLocal() as db:
            orders = [o for o in db.query(OrderDB).order_by(OrderDB.created_at.desc()).limit(500) if jobs.same_customer(name, o.customer_name or "")]
        out["orders"] = [{"sales_order": o.sales_order_number, "customer_po": o.customer_po_number, "status": o.status, "total": o.total_revenue if manager else None} for o in orders[:10]]
        pos = []
        for jj in out["jobs"][:10]:
            pos += [purchase_orders.get(p["id"]) for p in jobs.get(jj["ref"], staff=True)["purchase_orders"] if p.get("id")]
        out["pos"] = [_po_view(p, manager) for p in pos]
        out["shipments"] = ship_rows([p.get("po_number") for p in pos])
        out["emails"] = _emails([name] + [r["number"] for r in out["rfqs"][:3]])
    else:
        with SessionLocal() as db:
            rows = [r.id for r in db.query(PurchaseOrderDB).order_by(PurchaseOrderDB.id.desc()).limit(500) if jobs.same_vendor_name(ref, r.vendor or "")]
        pos = [purchase_orders.get(i) for i in rows[:15]]
        out["pos"] = [_po_view(p, manager) for p in pos]
        out["shipments"] = ship_rows([p.get("po_number") for p in pos])
        out["emails"] = _emails([ref] + [p["vendor_email"] for p in pos[:1] if p.get("vendor_email")])
        out["open_pos"] = sum(1 for p in pos if p["status"] in ("DRAFT", "APPROVED", "SENDING", "SENT", "ACKNOWLEDGED"))
    out["text"] = _prep_text(out)
    return out


def _prep_text(p: Dict[str, Any]) -> str:
    L = [f"Prep: {p['title']}"]
    if p.get("customer"):
        L.append(f"Customer: {p['customer']}")
    if p.get("stage"):
        L.append(f"Stage: {p['stage']}")
    if p.get("ball"):
        b = p["ball"]
        L.append(f"Ball: {b.get('ball_name') or b.get('ball_with')}" + (f" ({b['note']})" if b.get("note") else "") + (f", waiting {b.get('days_waiting')} days" if b.get("days_waiting") else ""))
    for n in p.get("next_steps", []):
        L.append(f"Next: {n}")
    for r in p["rfqs"]:
        L.append(f"RFQ {r['number']}: {r.get('subject') or ''} ({r.get('status')})")
    for j in p.get("jobs", []):
        L.append(f"Job {j['ref']}: {j['title']} ({j['stage']})")
    for o in p.get("orders", []):
        L.append(f"Order {o['sales_order']} for PO {o['customer_po']}: {o['status']}")
    for po in p["pos"]:
        L.append(f"PO {po['po_number'] or po['id']} to {po['vendor']}: {po['status']}" + (f", good through {po['good_thru']}" if po.get("good_thru") else ""))
        for r in po["revisions"]:
            if r["revision_sent"] or r["revision_acked"]:
                L.append(f"  line {r['line']}: drawing rev {r['revision_sent'] or '-'} sent, vendor says {r['revision_acked'] or 'nothing yet'}" + (" (MISMATCH)" if r["mismatch"] else ""))
    for s in p["shipments"]:
        L.append(f"Shipment {s['reference']}: {s['status']}, ETA {s['eta'] or 'not known'}")
    for c in p["comments"]:
        L.append(f"Comment ({c['author']}): {c['body'][:120]}")
    for m in p["emails"][:5]:
        L.append(f"Email ({str(m['at'] or '')[:10]}) {m['from']}: {m['subject']}")
    return "\n".join(L)


# ----------------------------------------------------------------------------- what changed since

def parse_since(text: str, now: Optional[datetime] = None) -> datetime:
    """"yesterday", "today", "this week", "last week", "3d", "2 days", "6h" or a date (2026-11-10): the moment from which changes are shown (business timezone)."""
    import re
    from datetime import timedelta

    from app.services.coordination import notify

    now = now or notify.now_local()
    t = " ".join(str(text or "yesterday").casefold().split())
    start_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if t == "today":
        return start_today
    if t == "yesterday":
        return start_today - timedelta(days=1)
    if t in ("this week", "week"):
        return start_today - timedelta(days=start_today.weekday())
    if t == "last week":
        return start_today - timedelta(days=start_today.weekday() + 7)
    m = re.fullmatch(r"(\d{1,3})\s*(d|day|days|h|hr|hrs|hour|hours|w|week|weeks)", t)
    if m:
        n = int(m.group(1))
        unit = m.group(2)[0]
        return now - (timedelta(hours=n) if unit == "h" else timedelta(days=n * (7 if unit == "w" else 1)))
    try:
        d = datetime.fromisoformat(t)
        return d if d.tzinfo else d.replace(tzinfo=now.tzinfo)
    except ValueError:
        raise ValueError("Say since when: yesterday, today, this week, last week, 3d, 6h or a date like 2026-11-10.") from None


_QUIET_ACTIONS = {"LOGIN", "LOGOUT", "TOKEN_REFRESH", "SAGE_IMPORT_PREVIEW"}


def _utc(iso: Any) -> datetime:
    d = datetime.fromisoformat(str(iso))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _words(action: str) -> str:
    return " ".join(str(action or "").replace("_", " ").split()).capitalize()


_MONEY_WORDS = r"(?:total|price|cost|amount|revenue|margin|unit[_ ]cost|unit[_ ]price|base[_ ]price|standard[_ ]cost|value|volume)"
_MONEY_FIELDS = {"base_price", "standard_cost", "preferred_vendor", "total", "total_revenue", "unit_cost", "unit_price"}


def _no_money(detail: str) -> str:
    """An audit detail with amounts taken out, for anyone who is not a manager: "total 5000.0" becomes "total (hidden)", a dollar figure becomes "an amount"; a changed price field shows no before or after."""
    import json
    import re

    d = str(detail or "")
    if d.startswith("{"):
        try:
            j = json.loads(d)
            if str(j.get("field")) in _MONEY_FIELDS:
                return f"{j.get('label') or j['field']} was changed (amounts are for managers)"
        except ValueError:
            pass
    d = re.sub(rf"(?i)\b({_MONEY_WORDS})\b(\W{{0,3}})\$?\s*-?[\d][\d,]*(?:\.\d+)?", r"\1 (hidden)", d)
    d = re.sub(r"[$\u00a5\u20ac\u00a3]\s*[\d][\d,]*(?:\.\d+)?", "an amount", d)
    from app.services.ai import masking                                        # the same amount rules the hosted-AI mask uses: ordinary words ("per unit 4321.09", "paid 5,000", "USD 4321", "four thousand dollars")

    def hide(pat):
        def sub(m):
            return "an amount" if not pat.groups else m.group(0)[:m.start(1) - m.start()] + "an amount" + m.group(0)[m.end(1) - m.start():]
        return sub

    for pat in (masking._JSON_AMOUNT, masking._NUMWORDS_MONEY, masking._MONEY, masking._MONEY_WORD):
        d = pat.sub(hide(pat), d)
    return d


def since(kind: str, ref: str, when: str = "yesterday", manager: bool = True) -> Dict[str, Any]:
    """A short list of what changed on a job (or a board) since then, in plain sentences, newest first: the audit trail, comments, files attached, the ball, and (for a board) its activity and staged changes."""
    from app.core.database import SessionLocal
    from app.models.db_models import AuditLogDB, ItemFileDB, MondayChangeDB
    from app.services.coordination import ball, jobs, updates

    if kind not in ("job", "board"):
        raise ValueError("Ask about a job or a board.")
    ref = " ".join(str(ref or "").split())
    if not ref or len(ref) > 64:
        raise ValueError("Say which one.")
    cut = parse_since(when)
    names = {p["email"]: p["name"] for p in updates.people()}
    who = lambda e: names.get(str(e or "").lower(), str(e or "someone"))        # noqa: E731
    out: List[Dict[str, Any]] = []

    def add(at: Any, by: Any, sentence: str, source: str) -> None:
        iso = at.isoformat() if hasattr(at, "isoformat") else str(at or "")
        if iso:
            out.append({"at": iso, "who": who(by), "sentence": " ".join(sentence.split())[:300], "source": source})

    def aware(d: Any) -> Any:
        return d if getattr(d, "tzinfo", None) else d.replace(tzinfo=cut.tzinfo)

    title = ref
    if kind == "job":
        j = jobs.get(ref, staff=True)
        title = f"{j['ref']} {j['title']}".strip()
        keys = {j["ref"], str(j["id"])}
        thread = None
        if j.get("rfq"):
            keys |= {j["rfq"]["number"], str(j["rfq"]["id"])}
            thread = j["rfq"]["number"]
        if (j.get("sales_order") or {}).get("number"):
            keys.add(str(j["sales_order"]["number"]))
        keys |= {str(p["po_number"]) for p in j["purchase_orders"] if p.get("po_number")}
        with SessionLocal() as db:
            for a in db.query(AuditLogDB).filter(AuditLogDB.resource_id.in_(sorted(keys)), AuditLogDB.timestamp >= cut.astimezone(timezone.utc)).order_by(AuditLogDB.id.desc()).limit(200):
                if a.action not in _QUIET_ACTIONS:
                    detail = a.detail if manager else _no_money(a.detail)
                    add(a.timestamp, a.actor_email, f"{_words(a.action)}" + (f": {detail}" if detail else ""), "audit")
            if thread:
                for f in db.query(ItemFileDB).filter(ItemFileDB.item_type == "rfq", ItemFileDB.item_ref == thread, ItemFileDB.created_at >= cut.astimezone(timezone.utc), ItemFileDB.deleted_at.is_(None)):
                    add(f.created_at, f.uploaded_by, f"Attached the file {f.filename}", "file")
        if thread:
            for c in updates.thread("rfq", thread, include_notes=False):
                for x in [c] + c.get("replies", []):
                    if x.get("created_at") and _utc(x["created_at"]) >= cut.astimezone(timezone.utc) and not x.get("removed"):
                        add(x["created_at"], x["author_email"], f"Commented: {x['body'][:140]}", "comment")
            b = ball.get("rfq", thread)
            for h in (b or {}).get("history", []):
                if h.get("at") and _utc(h["at"]) >= cut.astimezone(timezone.utc):
                    add(h["at"], h.get("by"), f"Moved the ball from {h.get('from')} to {h.get('to')}" + (f" ({h['note']})" if h.get("note") else ""), "ball")
    else:
        from app.services import monday_push
        from app.services.coordination import activity, boards

        b = boards._mirror.get(ref)
        title = (b or {}).get("name") or ref
        try:
            for e in activity.feed(ref, days=max(1, int((datetime.now(timezone.utc) - cut.astimezone(timezone.utc)).days) + 1))["changes"]:
                if e["at"] and e["at"] >= cut.astimezone(timezone.utc).isoformat():
                    add(e["at"], e.get("user"), f"{e.get('item') or 'An item'}: " + (f"{e.get('column')} {e.get('from') or 'blank'} -> {e.get('to') or 'blank'}" if e.get("column") else str(e.get("event") or "changed").replace("_", " ")), "monday")
        except LookupError:
            pass                                    # the board's activity has not been read: staged changes below still show
        with SessionLocal() as db:
            for c in db.query(MondayChangeDB).filter(MondayChangeDB.board_id == ref, MondayChangeDB.created_at >= cut.astimezone(timezone.utc)).order_by(MondayChangeDB.id.desc()).limit(100):
                add(c.created_at, c.staged_by, f"Staged ({c.status.lower()}): {c.summary}", "staged")
        if b is None and not out:
            raise LookupError(f"Board {ref} has not been read yet.")
    seen, rows = set(), []
    for r in sorted(out, key=lambda r: r["at"], reverse=True):
        key = (r["at"][:19], r["sentence"])
        if key not in seen:
            seen.add(key)
            rows.append(r)
    rows = rows[:100]
    text = f"Since {cut.strftime('%A %d %b %H:%M')} on {title}:\n" + ("\n".join(f"- {r['at'][:16].replace('T', ' ')} {r['who']}: {r['sentence']}" for r in rows) if rows else "Nothing changed.")
    return {"kind": kind, "ref": ref, "title": title, "since": cut.isoformat(), "count": len(rows), "changes": rows, "text": text}


# ----------------------------------------------------------------------------- who owes us something

CHASE_KINDS = {"vendor_follow_up": "a delivery update", "rfq_vendor_chase": "a price", "quote_follow_up": "an answer on our quote"}
_EXTERNAL = ("vendor", "customer", "carrier", "other")


def _vendor_job_facts(vj_id: int, money: bool) -> Dict[str, Any]:
    """The same facts a Today line about a purchase order carries, for a vendor order the ball is with."""
    from app.core.database import SessionLocal
    from app.models.db_models import PurchaseOrderDB, VendorJobDB

    with SessionLocal() as db:
        vj = db.get(VendorJobDB, vj_id)
        if vj is None:
            return {}
        po = db.get(PurchaseOrderDB, vj.purchase_order_id) if vj.purchase_order_id else None
        po_args = (po.id, po.vendor, po.lines, po.job_id) if po is not None else None
        vendor, po_number = vj.vendor, vj.po_number
    if po_args is None:
        return {"vendor": vendor, "po_number": po_number}
    out = _po_facts(po_args[0], po_args[1] or vendor, po_args[2], po_args[3], money)
    out["po_number"] = po_number
    out["open_link"] = out["open_link"]
    return out


@memo.scoped
def chase(user: Dict[str, Any]) -> Dict[str, Any]:
    """Everyone who owes us something, oldest first: a vendor late with a price or a delivery, a customer who has not answered a quote, a carrier or anyone else the ball is with.
    Each row carries the follow-up already drafted for it (if there is one) with a one-call send and dismiss through the usual draft decision (nothing goes out until it is sent)."""
    import json

    from app.core.database import SessionLocal
    from app.models.db_models import AssistantActionDB
    from app.services.assistant import agent
    from app.services.coordination import ball

    rows: List[Dict[str, Any]] = []
    pend = agent.pending(user)
    drafts = {d["id"]: d for d in pend if d.get("kind") in CHASE_KINDS}
    full: Dict[str, Dict[str, Any]] = {}
    with SessionLocal() as db:
        for r in db.query(AssistantActionDB).filter(AssistantActionDB.id.in_([d["id"] for d in pend])):
            a = dict(r.args or {})
            if r.id in drafts or a.get("_vendor_job_id"):                      # a follow-up kind, or a "Chase" draft made for one vendor order
                full[r.id] = a
    for d in pend:
        if d["id"] in full and d["id"] not in drafts:
            drafts[d["id"]] = {**d, "kind": "vendor_follow_up"}

    def draft_action(did: str) -> Dict[str, Any]:
        return {"draft_id": did, "send": _act("Send it", "POST", f"/api/v1/chase/{did}", {"action": "send"}), "dismiss": _act("Dismiss", "POST", f"/api/v1/chase/{did}", {"action": "dismiss"})}

    import re

    _SUFFIX = {"ltd", "limited", "inc", "incorporated", "co", "company", "corp", "corporation", "llc", "llp", "plc", "gmbh", "the", "and"}

    def _toks(s: Any) -> frozenset:
        return frozenset(w for w in re.findall(r"[a-z0-9]+", str(s or "").casefold()) if w not in _SUFFIX)

    def belongs(did: str, ref: str, who: str) -> bool:
        """A draft is for this row only when the row's reference appears in it as a whole token (9282 is not inside 192823 or RFQ-2026-9282-B), and, when both the row and the draft say who it is for,
        they are the same name (KWS is not KWS Steel): a vendor name must match whole, an address matches by its domain name or by the person's own name."""
        a = full.get(did, {})
        if a.get("_vendor_job_id") is not None:
            return str(a["_vendor_job_id"]) == str(ref)                         # the draft names its vendor order outright
        if a.get("_po_date") is not None and a.get("_job_id") is not None:      # the automatic "Ask <vendor> when PO N ships" follow-up names its vendor order in _job_id
            return str(a["_job_id"]) == str(ref)
        text = json.dumps(a, default=str) + " " + str(drafts[did].get("summary") or "")
        if not re.search(r"(?<![A-Za-z0-9_-])" + re.escape(ref) + r"(?![A-Za-z0-9_-])", text, re.I):
            return False
        w = _toks(who)
        if not w or str(who).strip().lower() == "someone":
            return True
        seen = False
        for field in ("vendor_name", "vendor"):
            if _toks(a.get(field)):
                seen = True
                if _toks(a.get(field)) == w:
                    return True
        for addr in re.findall(r"[^\s,;<>()]+@[^\s,;<>()]+", str(a.get("to") or "")):
            seen = True
            local, _, domain = addr.rpartition("@")
            labels = [x for x in domain.casefold().split(".") if x]
            main = labels[-2] if len(labels) >= 2 else (labels[0] if labels else "")
            lt = _toks(local)
            if frozenset(re.findall(r"[a-z0-9]+", main)) == w or (lt and (w <= lt or lt <= w)):
                return True
        return not seen

    from app.services import lateness

    try:
        late_by_job = lateness.for_vendor_jobs()                                  # the same number the vendor board and the alerts show
    except Exception:  # noqa: BLE001 - the list works without it
        late_by_job = {}
    used: set = set()
    holders = [b for b in ball.list_open("all", include_derived=True) if b.get("ball_with") in _EXTERNAL and not b.get("resolved")]
    promised = _promised_dates(holders)
    for b in holders:
        ref = str(b["item_ref"])
        who = _person(b.get("ball_name") or b.get("ball_person") or b.get("ball_label") or "someone")
        match = next((did for did in full if did not in used and belongs(did, ref, who)), None)
        rule = wait_rule(b, promised, late_by_job)
        if not rule["long"] and not match:
            continue                                  # not late yet and nothing drafted: waiting, but nobody needs chasing (one rule, shared with the waiting-long count)
        if match:
            used.add(match)
        d = int(b.get("days_waiting") or 0)
        row = {"basis": rule["basis"], "id": f"ball:{b['item_type']}:{ref}", "kind": "ball", "who": who, "role": b.get("ball_label"), "owes": b.get("note") or "a reply", "what": b.get("label") or ref, "days_waiting": d,
               "age": _age(d), "since": b.get("since"), "since_date": b.get("since_date"), "link": _link(str(b["item_type"]), ref), "overdue": bool(b.get("overdue")), "draft_id": None, "send": None, "dismiss": None}
        if match:
            row.update(draft_action(match), draft_summary=drafts[match]["summary"].split("\n", 1)[0], kind="chase")
        if b.get("item_type") == "vendor_job" and str(ref).isdigit() and int(ref) in late_by_job:
            late = late_by_job[int(ref)]
            row["days_late"], row["late_text"] = late["days_late"], late["text"]            # "N days late" always comes from lateness.py; days_waiting stays "waiting since asked"
        if b.get("item_type") == "vendor_job" and str(ref).isdigit():
            row.update(_vendor_job_facts(int(ref), user.get("role") in ("MANAGER", "ADMIN")))      # vendor, PO number, job ref, open link and (money roles only) the amount
        if match:
            pass
        elif b.get("ball_with") == "vendor" and b.get("item_type") == "vendor_job" and str(ref).isdigit():
            row["chase"] = _act("Chase", "POST", "/api/v1/ai/vendor-reply-draft", {"vendor_job_id": int(ref), "kind": "chase"})      # a draft only: a person sends it
        if b.get("item_type") == "vendor_job":
            row["item_key"] = f"po:{row['po_id']}" if row.get("po_id") else f"vendor_job:{ref}"
        else:
            row["item_key"] = key_from_link(row.get("open_link") or row.get("link")) or f"{b['item_type']}:{ref}"
        row["open_link"] = row.get("open_link") or row.get("link")
        rows.append(row)
    for did, d in drafts.items():
        if did in used:
            continue
        a = full.get(did, {})
        days = _days(d.get("created_at"))
        rows.append({"id": f"draft:{did}", "kind": "chase", "who": a.get("vendor_name") or str(a.get("to") or "").split(",")[0] or "someone", "role": CHASE_KINDS[d["kind"]], "owes": CHASE_KINDS[d["kind"]],
                     "what": d["summary"].split("\n", 1)[0], "days_waiting": days, "age": _age(days), "since": d.get("created_at"), "link": "/inbox", "overdue": False,
                     "draft_summary": d["summary"].split("\n", 1)[0], **draft_action(did)})
    for r in rows:
        if not r.get("item_key"):
            a = full.get(str(r["id"]).removeprefix("draft:"), {})
            origin = a.get("_origin") or {}
            r["item_key"] = f"{origin['kind']}:{origin['ref']}" if origin.get("kind") and origin.get("ref") else None
        r["open_link"] = r.get("open_link") or r.get("link")
    rows = _one_per_chase_item(rows)
    _open_real_pages(rows)
    try:                                                                       # Needs you / Waiting on others come first: a row without a draft whose item already has an actionable row there is not shown again
        mine = {x["item_key"] for x in items_cached(user).get("items", []) if x.get("item_key") and _rank(x) is not None and str(x.get("severity") or "").lower() not in ("low", "info")}
    except Exception:  # noqa: BLE001 - the list works without it
        mine = set()
    dropped = [r for r in rows if r.get("item_key") in mine and not r.get("draft_id")]
    rows = [r for r in rows if r not in dropped]
    rows.sort(key=lambda r: -r["days_waiting"])
    people = {str(r.get("who") or "").strip().casefold() for r in rows if str(r.get("who") or "").strip() and str(r.get("who")).strip().lower() != "someone"}
    return {"total": len(rows), "with_draft": sum(1 for r in rows if r["draft_id"]), "people": len(people), "already_above": len(dropped), "items": rows, "above_items": dropped}


def _one_per_chase_item(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One chase row per item_key: the one that has a draft ready wins, then the one waiting longest."""
    best: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        k = r.get("item_key")
        rank = lambda x: (bool(x.get("draft_id")), int(x.get("days_late") or 0) > 0, x["days_waiting"], int(x.get("days_late") or 0))               # a draft first, then the one that is actually late, then the longest wait
        if k and (k not in best or rank(r) > rank(best[k])):
            best[k] = r
    return [r for r in rows if not r.get("item_key") or best[r["item_key"]] is r]


_chase_lock = __import__("threading").Lock()
_chase_kept: Dict[Any, Any] = {}                                          # (email, role) -> (write generation, time, answer)


_items_kept: Dict[Any, Any] = {}
_items_lock = __import__("threading").Lock()
_items_flight: Dict[Any, Any] = {}
threading = __import__("threading")


def items_cached(user: Dict[str, Any]) -> Dict[str, Any]:
    """items(), shared inside one request window: /my-day, /me/counts, /chase and the needs-you count all want the same list, so a screen that asks for three of them builds it ONCE (kept 4 seconds, dropped by any
    write, like chase_cached). Off when TODAY_CACHE_SECONDS is 0 (the tests), so every call builds its own."""
    import copy
    import time

    from app.services import today_cache

    key = (str(user.get("email") or "").lower(), str(user.get("role") or ""))
    if not int(getattr(settings, "TODAY_CACHE_SECONDS", 0) or 0):
        return memo.kept(f"my_day.items:{key[0]}:{key[1]}", lambda: items(user))       # no longer-lived cache (the tests): still one build per screen call, shared by the list, the totals and the counts

    def fresh():
        hit = _items_kept.get(key)
        return hit if hit and hit[0] == today_cache._global_gen and time.monotonic() - hit[1] < 4.0 else None

    hit = fresh()
    if hit:
        return copy.deepcopy(hit[2])
    with _items_lock:
        flight = _items_flight.setdefault(key, threading.Lock())            # one build per person at a time; other people are not held up
    got = flight.acquire(timeout=20)                                        # a second cold call waits for the build in progress; after 20s it builds for itself
    try:
        hit = fresh()
        if hit:
            return copy.deepcopy(hit[2])
        gen = today_cache._global_gen
        out = items(user)
        _items_kept[key] = (gen, time.monotonic(), copy.deepcopy(out))
        return out
    finally:
        if got:
            flight.release()


def chase_cached(user: Dict[str, Any]) -> Dict[str, Any]:
    """chase(), answered from a 4-second per-person cache that any write drops, so a screen that asks five times at load costs one build."""
    import copy
    import time

    from app.services import today_cache

    key = (str(user.get("email") or "").lower(), str(user.get("role") or ""))
    with _chase_lock:
        hit = _chase_kept.get(key)
        if hit and hit[0] == today_cache._global_gen and time.monotonic() - hit[1] < 4.0:
            return copy.deepcopy(hit[2])
        gen = today_cache._global_gen                                       # read BEFORE the build: a write that lands while it runs makes this answer stale at once, never "fresh for 4 seconds"
        out = chase(user)
        _chase_kept[key] = (gen, time.monotonic(), copy.deepcopy(out))
        return copy.deepcopy(out)


_totals_last: Dict[Any, Any] = {}                                         # (email, role) -> the last good totals, shown (flagged) while a rebuild is under way


@memo.scoped
def totals(user: Dict[str, Any], day: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """THE one set of numbers the header, the tabs and every badge show, worked out here and nowhere else (GET /my-day `totals`, GET /me/counts, GET /chase `totals`). Same cached Today answer, same
    cached Chase answer, same unread/draft counts, so two screens can never disagree. need_you is the badge; chase is the number of rows on the Chase list."""
    from app.services import mail_log, today_cache
    from app.services.assistant import agent
    from app.services.coordination import needs

    day = day or today_cache.serve("my_day", user, lambda: items_cached(user), {"items": [], "need_action": 0, "numbers": {}})
    nums = day.get("numbers") or {}
    email = (user.get("email") or "").strip().lower()
    ukey = (email, str(user.get("role") or ""))
    if day.get("partial") or day.get("loading"):                                  # the first build has not finished: never publish zeros as real; the last good numbers (flagged), else zeros that say they are not ready
        last = _totals_last.get(ukey)
        base = dict(last) if last else {k: 0 for k in ("waiting_with_others", "waiting_with_us", "waiting_people", "chase_people", "owed_by_people", "need_you", "waiting_others", "changed", "late", "waiting_long", "total_open", "chase", "chase_drafted", "alerts_unread", "mail_needing_action", "drafts_waiting", "email_drafts_waiting", "total")}
        return {**base, "ready": False, "loading": True, "scanning": True, "stale": False}
    def _safe(fn, default):
        try:
            return fn()
        except Exception:  # noqa: BLE001 - a count that cannot be worked out is 0, never a broken header
            return default

    n = _safe(lambda: needs.for_person(user)["counts"], {})
    mail = _safe(lambda: len(mail_log.list_mail(needs_action=True, days=60, limit=200, mine=email)["mail"]), 0) if email else 0
    alerts, drafts = int(n.get("alerts", 0)), int(n.get("drafts", 0))
    email_drafts = _safe(lambda: sum(1 for d in agent.pending(user) if d.get("tool") == "send_email"), 0)
    ch = _safe(lambda: chase_cached(user), {"total": 0, "with_draft": 0}) if user.get("role") != "VIEWER" else {"total": 0, "with_draft": 0}
    need = int(nums.get("need_you", day.get("need_action", 0)) or 0)
    we = day.get("waiting_everyone") or {}
    out = {"waiting_with_others": int(we.get("with_others", 0) or 0), "waiting_with_us": int(we.get("with_us", 0) or 0), "waiting_people": int(we.get("people_owing", 0) or 0),
           "chase_people": int(ch.get("people", 0) or 0), "owed_by_people": int(ch.get("people", 0) or 0),
           "need_you": need, "waiting_others": int(nums.get("waiting_others", 0) or 0), "changed": int(nums.get("changed", 0) or 0), "late": int(nums.get("late", 0) or 0), "waiting_long": int(nums.get("waiting_long", nums.get("late", 0)) or 0), "total_open": int(nums.get("total_open", 0) or 0),
            "chase": int(ch.get("total", 0)), "chase_drafted": int(ch.get("with_draft", 0)), "alerts_unread": alerts, "mail_needing_action": mail, "drafts_waiting": drafts, "email_drafts_waiting": email_drafts,
            "total": alerts + mail + drafts}
    _totals_last[ukey] = dict(out)
    return {**out, "ready": True, "loading": False, "scanning": bool(day.get("scanning")), "stale": bool(day.get("stale"))}          # the same four flags everywhere: ready, loading, scanning, stale


def chase_decide(draft_id: str, action: str, user: Dict[str, Any]) -> Dict[str, Any]:
    """Send or dismiss one follow-up draft: the usual draft decision, limited to the follow-up kinds, so this route can't be used to send anything else."""
    from app.services.assistant import agent

    if action not in ("send", "dismiss"):
        raise ValueError("The action must be send or dismiss.")
    mine = {d["id"]: d for d in agent.pending(user) if d.get("kind") in CHASE_KINDS}
    if str(draft_id) not in mine:                                              # a "Chase" draft made for one vendor order is decided here too
        from app.models.db_models import AssistantActionDB
        from app.core.database import SessionLocal

        with SessionLocal() as db:
            row = db.get(AssistantActionDB, str(draft_id))
            if row is not None and (row.args or {}).get("_vendor_job_id") and any(d["id"] == str(draft_id) for d in agent.pending(user)):
                mine[str(draft_id)] = {"id": str(draft_id)}
    if str(draft_id) not in mine:
        raise LookupError("That follow-up is not waiting for you (it may already be sent or dismissed).")
    out = agent.decide(str(draft_id), action == "send", user)
    return {"draft_id": str(draft_id), "action": action, "status": out.get("status"), "result": out.get("result")}


# ----------------------------------------------------------------------------- a call, noted on a job

def call_note_text(summary: Any, from_number: str = "") -> str:
    """The note as it would appear on the job: who called, what it was about, the numbers mentioned and the follow-ups. Only what the summary says."""
    who = summary.caller_name or from_number or "a caller"
    lines = [f"Call from {who}" + (f" ({summary.company})" if summary.company else "") + f", {summary.reason.replace('_', ' ')}: {summary.summary}"]
    if summary.po_numbers:
        lines.append("Numbers mentioned: " + ", ".join(summary.po_numbers[:10]))
    if summary.action_items:
        lines.append("Follow-ups:")
        lines += [f"- {a}" for a in summary.action_items[:10]]
    if summary.callback_needed:
        lines.append("A callback is needed.")
    return "\n".join(lines)[:3800]


def call_to_job(job: str, transcript: str, user: Dict[str, Any], from_number: str = "") -> Dict[str, Any]:
    """Summarise a call (the existing call summary) and put the summary and follow-ups on the job as a DRAFT note: a person confirms it before it is posted. Nothing is sent to anyone."""
    from app.services.ai import features
    from app.services.assistant import agent
    from app.services.assistant.tools import TOOLS
    from app.services.coordination import jobs

    text = str(transcript or "").strip()
    if not text:
        raise ValueError("Give the call: its text, or a recording.")
    if len(text) > 30000:
        raise ValueError("That call is longer than 30,000 characters. Give the main part of it.")
    j = jobs.get(job, staff=True)
    summary, suggestion_id = features.summarize_call(text, str(from_number or "")[:40], reference=j["ref"], actor=user.get("email", "system"))
    note = call_note_text(summary, str(from_number or ""))
    card = agent._propose(TOOLS["add_call_note"], {"job": j["ref"], "note": note}, user)
    return {"job": j["ref"], "action_id": card["id"], "status": "PENDING", "note": note, "suggestion_id": suggestion_id,
            "summary": {"caller": summary.caller_name, "company": summary.company, "reason": summary.reason, "callback_needed": summary.callback_needed, "urgency": summary.urgency,
                        "po_numbers": summary.po_numbers, "action_items": summary.action_items, "follow_ups": list(getattr(summary, "follow_ups", None) or [])},
            "message": f"A draft note for {j['ref']} is waiting for you to confirm. Nothing was posted or sent.",
            "confirm": {"label": "Post the note", "method": "POST", "path": f"/api/v1/assistant/actions/{card['id']}", "body": {"confirm": True}},
            "dismiss": {"label": "Dismiss", "method": "POST", "path": f"/api/v1/assistant/actions/{card['id']}", "body": {"confirm": False}}}


def dismiss_alerts(ids: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """Dismisses the listed alerts for this person (the "Dismiss all N" of a collapsed alert row). Only their own; an id that is not theirs is skipped."""
    from app.services.coordination import notify

    email = (user.get("email") or "").strip().lower()
    if not isinstance(ids, list) or len(ids) > 200:
        raise ValueError("Give the alert ids as a list (at most 200).")
    n = sum(1 for i in ids if str(i).isdigit() and len(str(i)) <= 12 and notify.dismiss_for_me(int(i), email) == "ok")      # a huge number is not an id: skipped, never sent to the database
    return {"dismissed": n, "message": f"Dismissed {n} alert{'s' if n != 1 else ''}."}


def dismiss_notices(user: Dict[str, Any]) -> Dict[str, Any]:
    """Dismisses this person's information-only alerts older than the notice age: the ones folded into the "older notices" row."""
    from app.services.coordination import notify

    email = (user.get("email") or "").strip().lower()
    n = 0
    for a in notify.inbox(email, open_only=True, limit=500):
        if str(a["severity"]).lower() in ("info", "low") and _days(a["created_at"]) > NOTICE_DAYS and notify.dismiss_for_me(a["id"], email) == "ok":
            n += 1
    return {"dismissed": n, "message": f"Dismissed {n} older notice{'s' if n != 1 else ''}."}
