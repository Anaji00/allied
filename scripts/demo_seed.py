"""Builds a clean DEMO database with a few believable Allied records, in a place you choose. It never touches the real database.

    python scripts/demo_seed.py --db C:/demo/allied_demo.db
    python scripts/demo_seed.py --db C:/demo/allied_demo.db --replace      # rebuild a demo database this script made earlier

What it makes next to the database file (<name> is the file name without .db):
    <name>.db        the demo database (customer, RFQs, jobs, purchase orders, a shipment, a sales order, a packing slip, staff accounts)
    <name>_files/    uploads for the demo      <name>_output/    generated packing slips      <name>_data/   a COPY of the master catalogues
    <name>.demo.env  the settings that point the app at these and keep every outside connection off (mail, monday, Sage, AI)

Safety rules, checked before anything is created or imported:
  * the path must not be data/allied_enterprise.db, and must not be inside this project's data/ or output/ folders;
  * an existing file is never overwritten unless --replace is given AND the file was made by this script (it carries a marker table);
  * the settings written for the demo turn mail sending, monday, Sage and AI off, so approving a draft in the demo cannot reach a real person;
  * the demo accounts use a throwaway password that is printed once, and every vendor address in the demo is a .test address.

Nothing here writes to monday or Sage."""
import argparse
import os
import secrets
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARKER_TABLE = "_demo_seed_marker"
FOLDER_MARKER = ".demo_seed"          # a file inside every folder this script makes: --replace deletes only folders that carry it


def _is_inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False


def check_target(db_arg: str, replace: bool = False) -> Path:
    """The demo database path, or a SystemExit with a plain reason. Runs before anything is created."""
    if not db_arg or not str(db_arg).strip():
        raise SystemExit("Give the demo database path with --db, for example --db C:/demo/allied_demo.db")
    path = Path(db_arg).expanduser()
    if path.suffix.lower() != ".db":
        raise SystemExit(f"The demo database file must end in .db (got '{path.name}').")
    real = ROOT / "data" / "allied_enterprise.db"
    if path.resolve() == real.resolve() or (real.exists() and path.exists() and os.path.samefile(path, real)):
        raise SystemExit("Refused: that is the REAL database (data/allied_enterprise.db). Pick a different path for the demo.")
    for folder in (ROOT / "data", ROOT / "output", ROOT / "app" / "data"):
        if _is_inside(path, folder):
            raise SystemExit(f"Refused: {path} is inside {folder}, which holds real data. Put the demo database somewhere else, like a folder named demo.")
    if path.exists():
        if not replace:
            raise SystemExit(f"Refused: {path} already exists. Use --replace to rebuild a demo database this script made, or choose another path.")
        try:
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                made_here = con.execute("select name from sqlite_master where type='table' and name=?", (MARKER_TABLE,)).fetchone()
            finally:
                con.close()
        except sqlite3.DatabaseError:
            made_here = None
        if not made_here:
            raise SystemExit(f"Refused: {path} was not made by this script (it has no demo marker), so it will not be replaced.")
    return path


def _paths(db: Path) -> dict:
    stem = db.with_suffix("").name
    base = db.parent
    return {"db": db, "files": base / f"{stem}_files", "output": base / f"{stem}_output", "data": base / f"{stem}_data", "backups": base / f"{stem}_backups", "env": base / f"{stem}.demo.env"}


DEMO_PROJECTS_BOARD = "9000001"                                   # a made-up board id: the saved copy below is stored under it; nothing is ever read from or sent to monday


def demo_env(p: dict, password: str = "") -> dict:
    """Every setting that points the app at the demo files and keeps the outside world switched off."""
    data = p["data"]
    extra = {"ADMIN_PASSWORD": password} if password else {}        # the demo's own admin login uses the throwaway password, not the shipped default
    return {
        **extra,
        "DATABASE_URL": f"sqlite:///{p['db'].as_posix()}",
        "DB_DIR": p["files"].as_posix(), "OUTPUT_DIR": p["output"].as_posix(), "DATA_DIR": data.as_posix(),
        "MASTER_ITEMS_PATH": (data / "master_items.csv").as_posix(), "MASTER_CUSTOMERS_PATH": (data / "master_customers.csv").as_posix(),
        "MASTER_VENDORS_PATH": (data / "master_vendors.csv").as_posix(), "ALIAS_DICT_PATH": (data / "alias_dictionary.json").as_posix(),
        # nothing leaves the machine
        "MONDAY_SIMULATION_MODE": "True", "MONDAY_READ_ONLY": "True", "MONDAY_PUSH_MODE": "manual",
        "EMAIL_SEND_ENABLED": "False", "SMTP_HOST": "", "SMTP_USERNAME": "", "SMTP_PASSWORD": "", "EMAIL_REDIRECT_ALL_TO": "",
        "IMAP_POLL_ENABLED": "False", "IMAP_HOST": "", "IMAP_USERNAME": "", "IMAP_PASSWORD": "", "AI_EMAIL_TRIAGE_ENABLED": "False",
        "GROQ_API_KEY": "", "AI_FALLBACK_PROVIDER": "", "VENDOR_PO_MODE": "suggest", "SEED_DEMO_DATA": "False",
        "TWILIO_ACCOUNT_SID": "", "TWILIO_AUTH_TOKEN": "", "TWILIO_FROM": "", "NTFY_URL": "", "NTFY_TOPIC": "", "NTFY_TOKEN": "",
        "SMS_PROVIDER": "", "SLACK_WEBHOOK_URL": "", "TEAMS_WEBHOOK_URL": "", "LEADERSHIP_EMAILS": "",
        "AUTOPILOT_REVIEWER_EMAILS": "demo-manager@alliedweldingsystems.com,demo-admin@alliedweldingsystems.com",       # drafts wait for the demo manager and admin, not a real person
        "BACKUP_COPY_DIR": "", "BACKUP_DIR": (p["db"].parent / f"{p['db'].with_suffix('').name}_backups").as_posix(), "PO_APPROVAL_LIMIT": "10000",
        "FEDEX_ENABLED": "False", "FEDEX_CLIENT_ID": "", "FEDEX_CLIENT_SECRET": "", "FEDEX_ACCOUNT_NUMBER": "",
        "SAGE_LIVE_CONNECTION": "False", "SAGE_SIMULATION_MODE": "True", "SAGE_PASSWORD": "", "FX_LIVE_RATES": "False",
        "MONDAY_API_KEY": "", "ASSISTANT_MCP_SERVERS": "", "MONDAY_PROJECTS_BOARD_ID": DEMO_PROJECTS_BOARD, "MONDAY_AUTO_SYNC_JOBS": "False",
        "INBOX_SIMULATION_ENABLED": "True",                          # the practice-order route works only here: it makes a real order, but in this scratch database
    }


def go_quiet(settings, env: dict) -> None:
    """Switches every outside connection off in THIS process, then checks it. The settings loader ignores empty environment values (an empty
    value means "use the default", and the real .env would win), so the blanks are applied to the loaded settings directly. Stops with a plain
    error, before any record is made, if anything that could reach a person or a service is still on."""
    for key, value in env.items():
        if value == "":
            setattr(settings, key, "")
    on = [name for name, v in (("mail server", settings.SMTP_HOST), ("phone push", settings.NTFY_URL), ("Slack", settings.SLACK_WEBHOOK_URL),
                               ("Teams", settings.TEAMS_WEBHOOK_URL), ("Twilio", settings.TWILIO_ACCOUNT_SID), ("AI key", settings.GROQ_API_KEY),
                               ("mailbox", settings.IMAP_HOST), ("FedEx key", settings.FEDEX_CLIENT_ID), ("monday key", settings.MONDAY_API_KEY),
                               ("Sage password", settings.SAGE_PASSWORD), ("third-party assistant tools", settings.ASSISTANT_MCP_SERVERS)) if str(v or "").strip()]
    if on or settings.EMAIL_SEND_ENABLED or settings.IMAP_POLL_ENABLED or str(settings.SMS_PROVIDER or "").lower() == "twilio"             or settings.FEDEX_ENABLED or settings.SAGE_LIVE_CONNECTION or not settings.SAGE_SIMULATION_MODE or settings.FX_LIVE_RATES             or not settings.MONDAY_READ_ONLY or not settings.MONDAY_SIMULATION_MODE:
        raise SystemExit("Refused: an outside connection is still on (" + ", ".join(on or ["a switch"]) + "), so the demo was not started.")


def seed(db_arg: str, replace: bool = False) -> dict:
    path = check_target(db_arg, replace)
    p = _paths(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if replace and path.exists():
        for folder in (p["files"], p["output"], p["data"], p["backups"]):
            if folder.exists():
                if not (folder / FOLDER_MARKER).is_file():
                    raise SystemExit(f"Refused: {folder} exists but was not made by this script (no {FOLDER_MARKER} inside), so it will not be deleted. Move it away or pick another name.")
        for f in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
            f.unlink(missing_ok=True)
        for folder in (p["files"], p["output"], p["data"], p["backups"]):
            if folder.exists():
                shutil.rmtree(folder)
    for folder in (p["files"], p["output"], p["backups"]):
        folder.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT / "app" / "data", p["data"])               # a copy: the demo's CSV imports can never rewrite the real catalogues
    for folder in (p["files"], p["output"], p["data"], p["backups"]):
        (folder / FOLDER_MARKER).write_text("made by scripts/demo_seed.py; safe to delete with the demo\n", encoding="utf-8")
    password = secrets.token_urlsafe(9)
    env = demo_env(p, password)
    os.environ.update(env)                                          # before the app is imported: it reads these when it loads
    sys.path.insert(0, str(ROOT))

    from app.config import settings
    assert settings.DATABASE_URL == env["DATABASE_URL"], "the app did not take the demo database path"
    go_quiet(settings, env)                                         # before any record is made: nothing can reach a real person while it is built
    assert Path(str(settings.DATABASE_URL).replace("sqlite:///", "")).resolve() == path.resolve()
    from app.core.database import SessionLocal, init_database
    init_database()
    from app.core.security import hash_password
    from app.services.database_service import DatabaseService

    accounts = {"admin": "ADMIN", "manager": "MANAGER", "operator": "OPERATOR", "viewer": "VIEWER"}
    with SessionLocal() as db:
        for name, role in accounts.items():
            email = f"demo-{name}@alliedweldingsystems.com"
            if DatabaseService.get_user_by_email(db, email) is None:
                DatabaseService.create_user(db, email=email, hashed_password=hash_password(password), full_name=f"Demo {name.title()}", role=role)
    newhire = "demo-newhire@alliedweldingsystems.com"                          # first sign-in: every call answers 403 password_change_required until they choose their own password
    with SessionLocal() as db:
        if DatabaseService.get_user_by_email(db, newhire) is None:
            DatabaseService.create_user(db, email=newhire, hashed_password=hash_password(password), full_name="Demo Newhire", role="OPERATOR")
    from app.services import account_safety

    account_safety.require_change(newhire, temporary=False, by="demo seed")
    people = {role: {"email": f"demo-{name}@alliedweldingsystems.com", "role": role} for name, role in accounts.items()}
    _records(people)
    _monday_copy()
    con = sqlite3.connect(path)
    try:
        con.execute(f"create table if not exists {MARKER_TABLE} (made_at text)")
        con.execute(f"insert into {MARKER_TABLE} values (datetime('now'))")
        con.commit()
    finally:
        con.close()
    lines = [f"{k}={v}" for k, v in env.items()]
    p["env"].write_text("# Settings for the demo only. Load them before starting the app (see scripts/demo_seed.py).\n" + "\n".join(lines) + "\n", encoding="utf-8")
    return {"paths": p, "password": password, "accounts": [f"demo-{n}@alliedweldingsystems.com ({r})" for n, r in accounts.items()] + [f"{newhire} (OPERATOR, must choose a password first)"]}


def _monday_copy() -> None:
    """Fake projects-board items in the saved monday boards copy (beside the scratch database), so the make-a-job flow and the sync previews have something to show: a normal item,
    one a job is already linked to, one with an odd name a sheet would run as a formula, and one with no customer. Nothing is read from or sent to monday."""
    from app.core.database import SessionLocal
    from app.models.db_models import JobDB
    from app.services import boards_cache

    cols = [{"id": "cust", "title": "Customer", "type": "text"}, {"id": "st", "title": "Status", "type": "status"}]
    items = [{"id": "9100", "name": "Demo: spool pieces for Harbor Point", "group": "g1", "group_title": "Active", "values": {"cust": "Harbor Point Marine", "st": "Working on it"}},
             {"id": "9101", "name": "Demo: already a job", "group": "g1", "group_title": "Active", "values": {"cust": "Quartz Ridge Mining", "st": "Working on it"}},
             {"id": "9102", "name": "=SUM(1)", "group": "g1", "group_title": "Active", "values": {"cust": "Odd Name Co", "st": "Working on it"}},
             {"id": "9103", "name": "Demo: no customer yet", "group": "g1", "group_title": "Active", "values": {}}]
    with SessionLocal() as db:
        db.add(JobDB(ref="JOB-DEMO-LINKED", title="Demo: already a job", customer="Quartz Ridge Mining", created_by="demo seed", monday_board_id=DEMO_PROJECTS_BOARD, monday_item_id="9101"))
        db.commit()
    boards_cache.save({DEMO_PROJECTS_BOARD: {"board_id": DEMO_PROJECTS_BOARD, "name": "Projects (demo)", "role": "projects", "read_at": "2026-12-01T09:00:00-06:00", "columns": cols,
                                             "groups": [{"id": "g1", "title": "Active", "color": None}], "items": items}})


def _customer_po(job_ref: str, user: dict, number: str) -> None:
    """Record that the customer's PO is in (a document on the job), the way a real order arrives, so the vendor PO may be approved: Allied's order is the customer's PO first."""
    import uuid

    from app.core.database import SessionLocal
    from app.models.db_models import JobDB, JobDocumentDB

    with SessionLocal() as db:
        jid = db.query(JobDB).filter(JobDB.ref == job_ref).first().id
        db.add(JobDocumentDB(job_id=jid, kind="customer_po", label=f"Customer PO {number}", page_from=1, page_to=1, fields={"customer_reference": number},
                             source_name="demo seed", source_sha=f"demo-{uuid.uuid4().hex}", created_by=user.get("email", "demo")))
        db.commit()


def _records(people: dict) -> None:
    """A few believable Allied jobs at different points of the journey, with approvals waiting and alerts to act on. All through the app's own
    services, as the screens would do it. Nothing is emailed: the one "sent" purchase order is only recorded as sent, in the send ledger."""
    import uuid
    from datetime import date, timedelta

    from app.core.database import SessionLocal
    from app.models.db_models import StaffContactDB
    from app.services.coordination import jobs, notify, purchase_orders, rfqs, shipments
    from app.services.outbound_email_service import outbound_email_service

    ops, boss, admin = people["OPERATOR"], people["MANAGER"], people["ADMIN"]
    customer = "Owens Corning Starr Composites"
    zibo = "Zibo Supereal Industrial Ceramic Co. Ltd"
    today = date.today()
    boss_mail, admin_mail, ops_mail = boss["email"], admin["email"], ops["email"]

    with SessionLocal() as db:                                      # who is told, and who counts as leadership (escalations, "urgent" alerts)
        for email, name, tag in ((boss_mail, "Demo Manager", "leadership"), (admin_mail, "Demo Admin", "leadership"), (ops_mail, "Demo Operator", "operations")):
            row = db.get(StaffContactDB, email) or StaffContactDB(email=email, name=name)
            row.name, row.role_tag, row.channels, row.active, row.daily_summary = name, tag, ["email"], True, False
            db.add(row)
        db.commit()
    notify.forget_contacts()

    # 1. A finished journey: RFQ -> job -> design approved -> PO approved, customs filled and SENT -> shipment on its way -> customer order -> sales order -> packing slip
    r1 = rfqs.create({"customer": customer, "subject": "Replacement flex hose for the forming line", "complexity": "STANDARD",
                      "items": [{"description": "5in ID x 120in alumina ceramic-lined rubber flex hose, per drawing OC-SR-08272024-FH_01", "quantity": 2}], "vendor": zibo}, ops, announce=False)
    j1 = jobs.from_rfq(r1["id"], ops)
    jobs.approve_design(j1["ref"], boss)
    po1 = purchase_orders.create(j1["ref"], zibo, ops, lines=[{"description": "5in ID x 120in alumina ceramic-lined rubber flex hose, per drawing", "quantity": 2, "unit_cost": 1040, "revision": "B"}],
                                 terms="Net 45", ship_via="Sea freight")                                # a Chinese vendor; everything is in US dollars
    purchase_orders.update(po1["id"], {"vendor_email": "purchasing@zibo-demo.example.test"}, boss)
    _customer_po(j1["ref"], ops, "4500912345")
    po1 = purchase_orders.approve(po1["id"], boss)
    purchase_orders.set_customs(po1["id"], {"lines": [{"line": 1, "hts_code": "4016.93.50", "origin": "China", "uom": "EA", "net_kg": 38.5}],
                                            "incoterm": "FOB", "incoterm_place": "Qingdao"}, ops)
    token = purchase_orders.begin_send(po1["id"])                   # recorded as sent, the way a real send ends; no email exists
    outbound_email_service._ledger({"message_id": f"MSG-{uuid.uuid4().hex[:10].upper()}", "category": "PURCHASE_ORDER", "reference": str(po1["po_number"]),
                                    "to": ["purchasing@zibo-demo.example.test"], "intended_to": ["purchasing@zibo-demo.example.test"], "status": "SENT",
                                    "redirected": False, "subject": f"Purchase order {po1['po_number']}", "detail": "Demo record: nothing was emailed"})
    purchase_orders.finish_send(po1["id"], True, token)
    shipments.create({"reference": f"PO {po1['po_number']}", "mode": "SEA", "forwarder": "Pacific Bridge Logistics", "container_no": "PBLU4410229",
                      "origin": "Qingdao", "destination": "Houston, TX", "etd": (today - timedelta(days=35)).isoformat(), "eta": (today - timedelta(days=3)).isoformat(),
                      "free_time_ends": (today + timedelta(days=2)).isoformat(), "status": "DISCHARGED"}, ops)      # at the Houston port, free time ends in 2 days
    jobs.create_sales_order(j1["ref"], {"customer_reference": "4500912345", "lines": [{"raw_item_text": "OC262064", "quantity": 2, "unit_price": 1385.00}],
                                        "shipping_address": "OWENS CORNING- STARR\n4837 Highway 81 South\nStarr, SC 29684"}, boss)

    _walk_extras(j1, r1, po1, boss, ops)

    # 2. A request that has only just become a job (stage "Request received"): the presenter runs design approval -> purchase order live from here
    r2 = rfqs.create({"customer": customer, "subject": "Quote for ceramic liner tiles, 400 pieces", "complexity": "SIMPLE",
                      "items": [{"description": "Ceramic liner tile 6in x 6in x 1in, per drawing OC-LT-0612", "quantity": 400}], "vendor": zibo}, ops, announce=False)
    jobs.from_rfq(r2["id"], ops)

    # 3. Design approved, two vendors: a big PO a manager cannot approve (over PO_APPROVAL_LIMIT, 10,000 in the demo settings: the administrator can),
    #    and a small one that is approved with its email waiting in the review queue as a draft
    r3 = rfqs.create({"customer": customer, "subject": "Hammermill screens, set of 12, and mounting brackets", "complexity": "COMPLEX",
                      "items": [{"description": "Hammermill screen 2-1/2in holes, per drawing OC-ED-218-R2", "quantity": 12}]}, ops, announce=False)
    j3 = jobs.from_rfq(r3["id"], ops)
    jobs.approve_design(j3["ref"], boss)
    purchase_orders.create(j3["ref"], "Nibrock, Inc.", ops, lines=[{"description": "Hammermill screen per drawing OC-ED-218-R2", "quantity": 12, "unit_cost": 1500, "revision": "A"}])
    maple = purchase_orders.create(j3["ref"], "Maple Fab Ltd", ops, lines=[{"description": "Mounting bracket per drawing OC-MB-07", "quantity": 4, "unit_cost": 40, "revision": "A"}])
    purchase_orders.update(maple["id"], {"vendor_email": "orders@maple-fab-demo.example.test"}, boss)
    _customer_po(j3["ref"], ops, "4500912399")
    purchase_orders.approve(maple["id"], boss)
    purchase_orders.email_draft(maple["id"], boss)                 # waits for a reviewer (the demo manager and admin); nothing is sent

    # 4. A quote that really is overdue (received 9 days ago), so the urgent alert and the RFQ screen agree. Made after the jobs so the job numbers stay 1, 2, 3.
    from datetime import datetime, timezone

    r4 = rfqs.create({"customer": customer, "subject": "Quote for wear plates, 20 pieces", "complexity": "SIMPLE",
                      "received_at": datetime.now(timezone.utc) - timedelta(days=9),
                      "items": [{"description": "AR400 wear plate 24in x 36in x 1/2in", "quantity": 20}]}, ops, announce=False)
    due = str(rfqs.get(r4["id"]).get("effective_due_at") or "")[:10]
    late_days = max(1, (today - date.fromisoformat(due)).days) if due else 1

    # Drafts for requests that are already finished or old would be stale on a clean walk: only the fresh request keeps its "add to the board" draft.
    from app.models.db_models import AssistantActionDB

    stale = {r1["id"], r3["id"], r4["id"]}
    with SessionLocal() as db:
        for row in db.query(AssistantActionDB).filter(AssistantActionDB.user_role == "AUTOPILOT", AssistantActionDB.status == "PENDING").all():
            if (row.args or {}).get("_rfq_id") in stale:
                row.status = "CANCELLED"
        db.commit()

    # 5. Alerts to act on: snooze one, hand one to a colleague. One of them is urgent. Each one has something real behind it.
    mine = [boss_mail, ops_mail]
    notify.notify("vendor_noack", f"demo-vendor-noack-{uuid.uuid4().hex[:6]}", "Nibrock has not replied to the price request for the hammermill screens",
                  "Asked 6 days ago. Without a price the purchase order cannot be raised: ask Nibrock again, or ask another vendor.", severity="warning", to=mine, link="/vendors", wait=True)
    notify.notify("shipment_free_time", f"demo-free-time-{uuid.uuid4().hex[:6]}", "Free time at the Houston port ends in 2 days (container PBLU4410229)",
                  "After that the port charges storage every day. Book the truck or ask the forwarder for more time.", severity="warning", to=mine, link="/shipments", wait=True)
    notify.notify("rfq_overdue", f"demo-rfq-overdue-{uuid.uuid4().hex[:6]}", "Quote overdue: wear plates for Owens Corning Starr",
                  f"The quote was due {due or 'last week'} ({late_days} day{'s' if late_days != 1 else ''} ago) and no price has gone to the customer yet.", severity="critical", to=mine, include_leadership=True, link=f"/rfqs?id={r4['id']}", wait=True)
    notify.notify("vendor_checkin", f"demo-checkin-{uuid.uuid4().hex[:6]}", "Check in with Zibo about the ceramic liner tile price",
                  "The price request for the liner tiles has had no answer yet. A quick message keeps the quote on schedule.", severity="info", to=mine, link="/vendors", wait=True)

    _frontend_extras(boss, ops, customer, zibo, j1, j3, po1, maple)

    # 6. What Sage already knows, from synthetic Sage export files (scripts/sage_samples): one invoice part paid, one paid, an open sales order and purchase order,
    #    and a vendor bill that the 3-way match will flag as already held in Sage. Read from files only: nothing here touches a Sage company file.
    from app.services import sage_import

    folder = Path(__file__).resolve().parent / "sage_samples"
    for kind, name in (("invoices", "invoices.csv"), ("payments", "payments.csv"), ("open_sales_orders", "open_sales_orders.csv"),
                       ("open_purchase_orders", "open_purchase_orders.csv"), ("bills", "bills.csv")):
        shown = sage_import.preview((folder / name).read_bytes(), name, kind, admin)
        sage_import.commit(shown["token"], admin)


def _frontend_extras(boss: dict, ops: dict, customer: str, zibo: str, j1: dict, j3: dict, po1: dict, maple: dict) -> None:
    """Small, fixed records so every new screen has something to show: a customer with an invoice method, a vendor that starts after a deposit and one that does not, jobs being made (deposit unpaid),
    vendor orders that make and miss the Thursday sailing, a job with a skipped step and one without, a Sage order that is not ready, a draft that needs an address (a vendor not on the master list),
    a delivered job for the after-delivery list, and a quote sheet. All through the app's own services, in the scratch database and its copy of the catalogues only; nothing is sent."""
    import uuid
    from datetime import date, timedelta

    from app.core.container import get_entity_matcher
    from app.core.database import SessionLocal
    from app.models.db_models import OrderDB
    from app.services import payments, quote_sheets, records
    from app.services.coordination import jobs, purchase_orders, rfqs, shipments, vendors

    m = get_entity_matcher()
    today = date.today()
    cust_id = m.match_customer(customer)[0]["customer_id"]
    records.patch("customer", cust_id, "invoice_method", "portal", boss)                                       # (a) a customer that wants its invoice uploaded to a portal
    records.patch("customer", cust_id, "invoice_instructions", "This customer uses Coupa: upload the invoice to their portal.", boss)
    zibo_id = m.match_vendor(zibo)[0]["vendor_id"]
    records.patch("vendor", zibo_id, "starts_after_deposit", "yes", boss)                                      # (b) Zibo starts only after the deposit; Maple Fab does not

    r5 = rfqs.create({"customer": customer, "subject": "Ceramic elbow, 6 pieces", "complexity": "SIMPLE", "items": [{"description": "Ceramic-lined elbow, per drawing OC-EL-06", "quantity": 6}], "vendor": zibo}, ops, announce=False)
    j5 = jobs.from_rfq(r5["id"], ops)
    jobs.approve_design(j5["ref"], boss)
    po5 = purchase_orders.create(j5["ref"], zibo, ops, lines=[{"description": "Ceramic-lined elbow per drawing OC-EL-06", "quantity": 6, "unit_cost": 310, "revision": "A"}], terms="30/50/20", ship_via="Sea freight")
    purchase_orders.update(po5["id"], {"vendor_email": "purchasing@zibo-demo.example.test"}, boss)
    _customer_po(j5["ref"], ops, "4500912411")
    po5 = purchase_orders.approve(po5["id"], boss)
    payments.create_schedule(po5["id"], "30/50/20", boss, currency="USD")                                    # the deposit is not paid: the order is waiting for it
    from app.models.db_models import PurchaseOrderDB, VendorJobDB

    def vendor_job(po_number: str) -> int:                                                                    # the vendor order the purchase order already made (one per PO)
        with SessionLocal() as db:
            return db.query(VendorJobDB).filter(VendorJobDB.po_number == str(po_number)).order_by(VendorJobDB.id).first().id

    with SessionLocal() as db:
        maple_no = db.get(PurchaseOrderDB, maple["id"]).po_number
    vendors.update(vendor_job(po5["po_number"]), {"mode": "SEA", "ordered_on": today.isoformat(), "promised_on": (today + timedelta(days=12)).isoformat(),
                                                   "need_by": (today + timedelta(days=40)).isoformat()}, ops)                                              # (c) makes the customer's date
    vendors.update(vendor_job(po1["po_number"]), {"mode": "SEA", "ordered_on": today.isoformat(), "promised_on": (today + timedelta(days=12)).isoformat(),
                                                   "need_by": (today + timedelta(days=13)).isoformat()}, ops)                                              # (c) will miss: one sailing later
    vendors.update(vendor_job(maple_no), {"mode": "TRUCK", "ordered_on": today.isoformat(), "promised_on": (today + timedelta(days=9)).isoformat()}, ops)     # a vendor with no deposit rule
    jobs.add_research(j3["ref"], "Hammermill screen suppliers", "", "Two other suppliers checked; the price was higher.", ops)             # (d) j3 has its research step; j1 skipped it

    with SessionLocal() as db:                                                                                # (e) one order Sage cannot take yet (no prices)
        db.add(OrderDB(order_id=f"DEMO-{uuid.uuid4().hex[:8]}", customer_po_number="4500999000", sales_order_number="9000001", customer_id=str(cust_id), customer_name=customer, status="NEW",
                       currency="USD", line_items=[{"item_id": "OC262064", "description": "Liner tile", "quantity": 4, "preferred_vendor": "NIBROCK"}], purchase_orders={}))
        db.commit()

    r6 = rfqs.create({"customer": "Zzyzx Industrial Supply", "subject": "Gaskets, 50 pieces", "complexity": "SIMPLE", "items": [{"description": "Gasket per drawing GX-1", "quantity": 50}], "vendor": "Not Listed Fabrication"}, ops, announce=False)
    j6 = jobs.from_rfq(r6["id"], ops)                                                                         # (f) a vendor that is not on the master list has no address: the draft asks for one
    jobs.approve_design(j6["ref"], boss)
    po6 = purchase_orders.create(j6["ref"], "Not Listed Fabrication", ops, lines=[{"description": "Gasket per drawing GX-1", "quantity": 50, "unit_cost": 4, "revision": "A"}])
    vendors.create({"vendor": "Not Listed Fabrication", "description": f"{r6['number']}: gaskets", "po_number": "", "mode": "TRUCK", "ordered_on": today.isoformat()}, ops)
    cancelled_draft = purchase_orders.create(j6["ref"], "Cancelled Draft Fabrication", ops, lines=[{"description": "Gasket spare per drawing GX-1", "quantity": 5, "unit_cost": 4, "revision": "A"}])
    purchase_orders.cancel(cancelled_draft["id"], "Raised by mistake (demo): the customer cancelled the spare", boss)       # a cancelled DRAFT, for the browser check of /orders?kind=po&ref=draft-<id>

    # (k) For the browser checks: a vendor order whose vendor is NOT on the list by this spelling but a close name is ("Nibrock Metals Group" vs the listed "Nibrock, Inc."): drafting a chase answers needs_address with a
    #     one-click "Use <listed address> (Nibrock, Inc.)" action; and a vendor promised well ahead (Granite Works): waiting on the vendor, but not late, so not on the chase list and not counted as waiting long.
    vendors.create({"vendor": "Nibrock Metals Group", "description": "Hopper liner plates (demo)", "po_number": "88101", "mode": "TRUCK", "ordered_on": (today - timedelta(days=30)).isoformat(),
                    "promised_on": (today - timedelta(days=4)).isoformat(), "status": "IN PRODUCTION"}, ops)
    vendors.create({"vendor": "Granite Works", "description": "Wear plates (demo)", "po_number": "88102", "mode": "TRUCK", "ordered_on": (today - timedelta(days=40)).isoformat(),
                    "promised_on": (today + timedelta(days=18)).isoformat(), "status": "IN PRODUCTION"}, ops)

    # (j) Contacts' request-only rows (no account): one customer that exists only on a quote request, one only on a job (its request retired), both with the add-to-Contacts (promote) action;
    #     and an ask-vendors price request on the Zzyzx job: Nibrock is on the vendor list (drafted), Not Listed Fabrication is not (skipped, with the add-to-vendor-list action).
    from datetime import datetime, timezone

    from app.models.db_models import RfqDB
    from app.services import vendor_price_request

    rfqs.create({"customer": "Quartz Ridge Mining", "subject": "Wear plates, 12 pieces", "complexity": "SIMPLE", "contact_email": "buyer@quartzridge-demo.example.test",
                 "items": [{"description": "Wear plate per drawing QR-12", "quantity": 12}]}, ops, announce=False)
    r10 = rfqs.create({"customer": "Harbor Point Marine", "subject": "Deck hardware, 20 pieces", "complexity": "SIMPLE", "items": [{"description": "Deck cleat per drawing HP-20", "quantity": 20}]}, ops, announce=False)
    jobs.from_rfq(r10["id"], ops)
    with SessionLocal() as db:                                                                                  # the job stays; its request is retired, so the customer now exists only on a job
        db.get(RfqDB, r10["id"]).retired_at = datetime.now(timezone.utc)
        db.commit()
    vendor_price_request.drafts(j6["ref"], [{"vendor": "Nibrock, Inc."}, {"vendor": "Not Listed Fabrication"}], "Please quote the gaskets.", boss)

    # (i) for the "take it and reply" and chase screens: an unowned quote request that HAS a customer email, and late vendor orders to chase (one whose vendor has an address on the vendor list, one whose
    #     address exists only on the purchase order, one with no address anywhere). The scanning=true flag is not a record: it is the Today cache's state, so the seed cannot store it.
    r7 = rfqs.create({"customer": customer, "subject": "Rubber lagging, 30 sheets (new, nobody has taken it)", "complexity": "SIMPLE", "contact_email": "buyer@owens-demo.example.test",
                      "items": [{"description": "Rubber lagging sheet 1/2in", "quantity": 30}]}, ops, announce=False)
    r8 = rfqs.create({"customer": customer, "subject": "Pump liners, 8 pieces", "complexity": "SIMPLE", "items": [{"description": "Pump liner per drawing PL-8", "quantity": 8}], "vendor": "Nibrock, Inc."}, ops, announce=False)
    j8 = jobs.from_rfq(r8["id"], ops)
    jobs.approve_design(j8["ref"], boss)
    po8 = purchase_orders.create(j8["ref"], "Nibrock, Inc.", ops, lines=[{"description": "Pump liner per drawing PL-8", "quantity": 8, "unit_cost": 120, "revision": "A"}])
    _customer_po(j8["ref"], ops, "4500912422")
    po8 = purchase_orders.approve(po8["id"], boss)
    # the gate ENGAGED: a job whose design is approved and whose vendor PO is drafted, but the customer's PO is not in yet. The checklist shows the purchase order locked, and a manager can go ahead with a written reason.
    r9 = rfqs.create({"customer": customer, "subject": "Wear plates, 20 pieces (waiting for the customer's PO)", "complexity": "SIMPLE",
                      "items": [{"description": "Wear plate 12in x 12in x 1/2in, per drawing WP-12", "quantity": 20}], "vendor": "Nibrock, Inc."}, ops, announce=False)
    j9 = jobs.from_rfq(r9["id"], ops)
    jobs.approve_design(j9["ref"], boss)
    purchase_orders.create(j9["ref"], "Nibrock, Inc.", ops, lines=[{"description": "Wear plate per drawing WP-12", "quantity": 20, "unit_cost": 85, "revision": "A"}])
    # the three shapes a request arrives in, all SYNTHETIC (app/services/demo_fixtures.py): an email with a PDF list, a bare inquiry, and drawings with a plain explanation
    from app.services import demo_fixtures as fx

    synthetic_numbers = []
    for shape in (fx.RFQ_EMAIL_WITH_PDF, fx.RFQ_BARE_INQUIRY, fx.RFQ_DRAWINGS_WITH_EXPLANATION):
        extra = "\n".join(a["text"] for a in shape["attachments"] if a.get("text"))
        made_rfq = rfqs.create({"customer": fx.CUSTOMER, "subject": "Demo request: " + shape["subject"], "complexity": "SIMPLE", "summary": (shape["body"] + ("\n\n" + extra if extra else ""))[:2000],
                     "contact_email": "pat@demo-mining.example.test", "items": []}, ops, announce=False)
        synthetic_numbers.append(made_rfq["number"])
    late = {"mode": "TRUCK", "ordered_on": (today - timedelta(days=30)).isoformat(), "promised_on": (today - timedelta(days=6)).isoformat()}
    vendors.update(vendor_job(po8["po_number"]), late, ops)                                                   # late; the vendor list has Nibrock's address
    vendors.update(vendor_job(maple_no), {**late, "promised_on": (today - timedelta(days=3)).isoformat()}, ops)   # late; the address is only on the purchase order
    with SessionLocal() as db:
        nl = db.query(VendorJobDB).filter(VendorJobDB.vendor == "Not Listed Fabrication").order_by(VendorJobDB.id.desc()).first()
        nl_id = nl.id if nl else None
    if nl_id:
        vendors.update(nl_id, {**late, "promised_on": (today - timedelta(days=9)).isoformat()}, ops)           # late; the vendor has no address anywhere: the chase asks for one

    shipments.create({"reference": f"PO {po1['po_number']}-DELIVERED", "mode": "SEA", "forwarder": "Pacific Bridge Logistics", "status": "DELIVERED",                   # (g) delivered: the after-delivery list, with the customer's invoice method
                      "origin": "Qingdao", "destination": "Starr, SC", "etd": (today - timedelta(days=60)).isoformat(), "eta": (today - timedelta(days=10)).isoformat()}, ops)

    quote_sheets.create({"job_id": j5["id"], "rfq_id": r5["id"], "vendor_quote_ref": "Q-DEMO-1", "freight": "600",                                           # (h) a quote sheet with items
                         "items": [{"description": "Ceramic-lined elbow", "quantity": "6", "unit_cost": "310", "vendor": zibo, "weight": "40"},
                                   {"description": "Flange kit", "quantity": "6", "unit_cost": "55", "vendor": zibo, "weight": "12"}]}, boss)

    PLATE_DESC = 'ALLIED 300XL 1/2" THK (1/4" CLAD ON 1/4" BASE) WEAR PLATE 60" X 120"'                  # a description that matches a catalog part, so the confirm makes the sales order
    # a job where "Make the job" is READY end to end: design approved, the quote sheet approved, the customer's PO in (number 4500912500), no sales order yet
    admin = {"email": "demo-admin@alliedweldingsystems.com", "role": "ADMIN"}
    r11 = rfqs.create({"customer": customer, "subject": "Chute liners, 10 pieces (ready to make)", "complexity": "SIMPLE", "contact_email": "buyer@owens-demo.example.test",
                       "items": [{"description": PLATE_DESC, "quantity": 10}], "vendor": "Nibrock, Inc."}, ops, announce=False)
    j11 = jobs.from_rfq(r11["id"], ops)
    jobs.approve_design(j11["ref"], boss)
    _customer_po(j11["ref"], ops, "4500912500")
    sh = quote_sheets.create({"job_id": j11["id"], "rfq_id": r11["id"], "freight": "300",
                              "items": [{"description": PLATE_DESC, "quantity": "10", "unit_cost": "90", "origin": "US", "vendor": "Nibrock, Inc.", "weight": "20", "item_id": "PLATE-300XL-12"}]}, boss)
    quote_sheets.pick(sh["id"], 1, "1.8", admin)
    quote_sheets.approve(sh["id"], admin)

    # a job where the freight quote is READY to ask for: a quote sheet, a vendor price recorded, no freight figure yet (overseas vendor, not stock)
    r12 = rfqs.create({"customer": customer, "subject": "Ceramic liner tiles, 40 pieces (freight to quote)", "complexity": "SIMPLE", "contact_email": "buyer@owens-demo.example.test",
                       "items": [{"description": "Ceramic liner tile 6in x 6in x 1in", "quantity": 40}]}, ops, announce=False)
    j12 = jobs.from_rfq(r12["id"], ops)
    jobs.record_vendor_quote(j12["ref"], zibo, {"total": "1900", "currency": "USD", "lead_time": "6 weeks"}, ops)
    quote_sheets.create({"job_id": j12["id"], "rfq_id": r12["id"],
                         "items": [{"description": "Ceramic liner tile 6in x 6in x 1in", "quantity": "40", "unit_cost": "47.50", "vendor": zibo, "weight": "300"}]}, boss)

    # the part-pick dialog: Make the job is ready, but the approved sheet's line matches no catalog part and has close candidates
    r13 = rfqs.create({"customer": customer, "subject": "Hopper liner plates, 12 pieces (pick the part)", "complexity": "SIMPLE", "contact_email": "buyer@owens-demo.example.test",
                       "items": [{"description": "Hopper liner plate per drawing HL-7", "quantity": 12}], "vendor": "Nibrock, Inc."}, ops, announce=False)
    j13 = jobs.from_rfq(r13["id"], ops)
    jobs.approve_design(j13["ref"], boss)
    _customer_po(j13["ref"], ops, "4500912600")
    sh13 = quote_sheets.create({"job_id": j13["id"], "rfq_id": r13["id"], "freight": "300",
                                "items": [{"description": "Hopper liner plate per drawing HL-7", "quantity": "12", "unit_cost": "85", "origin": "US", "vendor": "Nibrock, Inc.", "weight": "25"}]}, boss)
    quote_sheets.pick(sh13["id"], 1, "1.8", admin)
    quote_sheets.approve(sh13["id"], admin)

    # two DRAFT vendor POs that show as Today "Approve PO" rows for a manager (design approved, customer PO in, under the approval limit):
    # one with a price AND the vendor's listed email (one click, confirm not needed), one with a price but NO email on file (the row asks for the address first)
    purchase_orders.create(j11["ref"], "Maple Fab Ltd", ops, lines=[{"description": "Mounting bracket per drawing OC-MB-07", "quantity": 10, "unit_cost": 60, "revision": "A"}])
    purchase_orders.create(j13["ref"], "Not Listed Fabrication", ops, lines=[{"description": "Hopper liner plate per drawing HL-7", "quantity": 12, "unit_cost": 70, "revision": "A"}])

    # the forwarders and carriers get synthetic addresses (.test) so the freight dialog's picker has someone to pick: a person saved under each carrier's company
    import re as _re

    from app.models.db_models import VendorContactDB
    from app.services import contacts as _contacts

    with SessionLocal() as db:
        for c in _contacts._carriers():
            slug = _re.sub(r"[^a-z0-9]", "", str(c["name"]).split()[0].lower()) or "carrier"
            if not any(x.company == c["name"] for x in db.query(VendorContactDB).filter(VendorContactDB.company == c["name"])):
                db.add(VendorContactDB(name="Quotes desk", company=c["name"], email=f"quotes@{slug}.test", phone=f"555-01{(len(slug) * 7) % 90 + 10:02d}", notes="synthetic demo forwarder", created_by="demo seed"))
        db.commit()

    # these extra requests are there for the screens that read them, not for the approval list: drop the automatic "add to the board" and "we received it" drafts they made, so the approval list keeps the story it tells
    from app.models.db_models import AssistantActionDB
    with SessionLocal() as db:
        extra_numbers = [rfqs.get(i)["number"] for i in (r11["id"], r12["id"], r9["id"])] + synthetic_numbers
        for a in db.query(AssistantActionDB).filter(AssistantActionDB.status == "PENDING").all():
            if any(n in str(a.summary or "") for n in extra_numbers):
                a.status = "CANCELLED"
        db.commit()


def _walk_extras(j1: dict, r1: dict, po1: dict, boss: dict, ops: dict) -> None:
    """What the PO screens need to be walked: a vendor quote with weights and dimensions on the PO, a drawing that names the customer (to be cleaned), a payment step that is due, and a supplier bill
    that was checked against the PO with its own lines. All made-up, all in the scratch database and its own uploads folder."""
    import uuid
    from pathlib import Path as _P

    import fitz

    from app.config import settings
    from app.core.database import SessionLocal
    from app.models.db_models import ItemFileDB
    from app.services import payments
    from app.services.coordination import files
    from app.services.database_service import DatabaseService

    folder = _P(settings.DB_DIR) / "demo_extras"
    folder.mkdir(parents=True, exist_ok=True)
    quote = folder / "zibo_quote_Q-2026-114.txt"
    quote.write_text("Quotation Q-2026-114\nZibo Supereal\nGross weight: 1,250 kg\nDimensions: 120 x 80 x 100 cm\n12 crates\nTotal USD 20,500\nPayment terms: 30/50/20\n", encoding="utf-8")
    with SessionLocal() as db:                                        # the vendor's quote, attached to the PO (the only kind of file that may go into a payment note or a freight request)
        db.add(ItemFileDB(item_type="po", item_ref=str(po1["id"]), filename=quote.name, stored_path=str(quote), size=quote.stat().st_size, sha256=uuid.uuid4().hex, content_type="text/plain", uploaded_by=ops["email"]))
        db.commit()
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((40, 80), "Owens Corning Starr Composites  -  DRAWING OC-SR-08272024-FH_01  REV B", fontsize=11)
    page.insert_text((40, 110), "Flex hose 5in ID x 120in. Customer PO 4500912345. Starr, SC.", fontsize=10)
    files.add("rfq", r1["number"], "OC-SR-08272024-FH_01.pdf", pdf.tobytes(), ops)                 # names the customer: the redaction check paints it out

    payments.create_schedule(po1["id"], "30/50/20", boss, currency="USD")
    payments.fire(po1["id"], "PO_ISSUED", boss)                                                   # the first step is now due

    with SessionLocal() as db:                                        # a supplier bill, checked against the PO: one line billed higher than the PO, with freight
        DatabaseService.persist_reconciliation(db, {
            "reconciliation_id": uuid.uuid4().hex[:16], "invoice_number": "ZB-INV-2026-0457", "vendor_name": po1["vendor"], "po_number": po1["po_number"], "reconciliation_status": "DISCREPANCY_FLAGGED",
            "authorized_po_total": 2080, "actual_billed_total": 2405, "cost_variance_amount": 325, "cost_variance_pct": 15.6,
            "discrepancies": ["Price Surcharge on 1: Billed $1,170.00 vs PO $1,040.00 (+$130.00/unit)", "Unauthorized Freight Add-On: Billed $195.00 vs Agreed $0.00 (+$195.00)"],
            "suggested_action": "Ask Zibo to correct the invoice (demo).",
            "bill_detail": {"lines": [{"item_id": "1", "description": "5in ID x 120in alumina ceramic-lined rubber flex hose, per drawing", "quantity": "2", "unit_cost": "1170.00", "amount": "2340.00"}],
                            "freight": "195.00", "currency": "USD", "invoice_date": "2026-11-20"}})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build a clean DEMO database (never the real one).")
    ap.add_argument("--db", required=True, help="where to make the demo database, for example C:/demo/allied_demo.db")
    ap.add_argument("--replace", action="store_true", help="rebuild a demo database this script made earlier")
    args = ap.parse_args(argv)
    out = seed(args.db, args.replace)
    p = out["paths"]
    print("Demo database built.\n")
    print(f"  database : {p['db']}\n  uploads  : {p['files']}\n  output   : {p['output']}\n  catalogs : {p['data']} (a copy)\n  settings : {p['env']}\n")
    print("Sign in with any of these (one throwaway password, shown only now):")
    for a in out["accounts"]:
        print("  " + a)
    print(f"  password: {out['password']}\n")
    print("Start the app on the demo data (from the project folder; nothing real is used, nothing leaves the machine):")
    print(f"  python scripts/demo_run.py --db \"{p['db']}\" --port 8010")
    print("  (add --check first to see what it will use). The frontend must point at http://localhost:8010 (NEXT_PUBLIC_API_URL).")
    print("To go back to the real data, close that window and start the app the normal way.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
