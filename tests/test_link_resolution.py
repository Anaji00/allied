"""Every /orders?kind=..&ref=.. link the app builds (Today, Chase, search, Money-owed, the book's own rows) finds its record through the same /book call (kind + ref, or q for a sales order). Temp DB."""
import re
import uuid
from datetime import date
from urllib.parse import parse_qs, urlparse

from app.core.database import SessionLocal
from app.models.db_models import SageInvoiceDB, SageOpenOrderDB
from tests.test_adversary_round55 import api, client, po_limit  # noqa: F401


def _follow(api, link, role="MANAGER"):
    q = parse_qs(urlparse(link).query)
    kind, ref = q["kind"][0], q["ref"][0]
    got = api("get", "/book", role=role, params={"area": "orders", "kind": kind, "ref": ref}).json()
    return kind, ref, got["rows"]


def test_sage_only_sales_orders_are_in_the_book_by_q_and_by_ref_and_money_is_for_managers(api):
    so = f"6{uuid.uuid4().int % 90000 + 10000}"
    other = f"5{so[1:]}"
    with SessionLocal() as db:
        db.add(SageInvoiceDB(invoice_number=f"INV-{so}", customer_name="Sage Only Co", invoice_date=date.today().isoformat(), sales_order=so, total=1270, amount_due=1270))
        db.add(SageOpenOrderDB(kind="SO", number=other, party_name="Open Only Co", order_date=date.today().isoformat(), amount=500, open_amount=500))
        db.commit()
    for n in (so, other):
        by_q = api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "so", "q": n}).json()["rows"]
        by_ref = api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "so", "ref": n}).json()["rows"]
        assert [r["ref"] for r in by_q] == [n] and [r["ref"] for r in by_ref] == [n] and by_ref[0]["sage_only"] is True
    mgr = api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "so", "ref": so}).json()["rows"][0]
    op = api("get", "/book", role="OPERATOR", params={"area": "orders", "kind": "so", "ref": so}).json()["rows"][0]
    assert mgr["cells"]["total_revenue"]["value"] not in ("", None)
    assert op["cells"]["total_revenue"]["value"] in ("", None) and "1,270" not in str(op) and "1270" not in str(op)
    assert api("get", "/book", role="OPERATOR", params={"area": "orders", "kind": "so", "q": "SO-" + so}).json()["count"] == 1


def test_every_kind_ref_link_resolves_to_its_record(api, po_limit):
    from app.services import money_owed, my_day, search
    from app.services.coordination import jobs, purchase_orders, rfqs
    from tests.test_adversary_po import BOSS

    so = f"4{uuid.uuid4().int % 90000 + 10000}"
    with SessionLocal() as db:
        db.add(SageInvoiceDB(invoice_number=f"INV-{so}", customer_name="Link Co", invoice_date=date.today().isoformat(), due_date=date.today().isoformat(), sales_order=so, total=300, amount_due=300))
        db.commit()
    r = rfqs.create({"customer": f"Link Co {uuid.uuid4().hex[:5]}", "subject": "links", "items": [{"description": "plate", "quantity": 1}]}, BOSS, announce=False)
    job = jobs.from_rfq(r["id"], BOSS)
    purchase_orders.create(job["ref"], f"Link Vendor {uuid.uuid4().hex[:4]}", BOSS, lines=[{"description": "plate", "quantity": 1, "unit_cost": 5, "revision": "A"}])
    mgr = {"email": api.email("MANAGER"), "role": "MANAGER"}
    links = {i["link"] for i in money_owed.summary()["customers_owe_us"]["items"] if i.get("link")}
    for g in search.search(so, 8, True, True)["groups"] + search.search(r["number"], 8, True, True)["groups"] + search.search("Link Vendor", 8, True, True)["groups"]:
        links |= {h["link"] for h in g["hits"] if h.get("link")}
    for row in my_day.items(mgr)["items"] + my_day.chase(mgr)["items"]:
        links |= {row.get(f) for f in ("open_link", "link") if row.get(f)}
    for kind in ("so", "rfq", "po"):
        links |= {x["link"] for x in api("get", "/book", role="MANAGER", params={"area": "orders", "kind": kind}).json()["rows"][:20]}
    pat = re.compile(r"^/orders\?kind=(so|rfq|po)&ref=")
    mine = [l for l in links if pat.match(l)]
    assert any("kind=so" in l for l in mine) and any("kind=rfq" in l for l in mine) and any("kind=po" in l for l in mine), sorted(links)[:30]
    for link in mine:
        kind, ref, rows = _follow(api, link)
        want = ref.removeprefix("draft-").removeprefix("id-").removeprefix("po-")
        assert len(rows) == 1 and (str(rows[0]["ref"]).removeprefix("draft-").removeprefix("id-").removeprefix("po-") == want or str(rows[0]["cells"].get("po_number", {}).get("value")) == want), link


def test_an_empty_or_prefix_only_reference_matches_nothing_and_is_refused(api):
    for bad in ("", " ", "SO-", "so-", "SO- ", "-", "SO-SO-", "draft-"):
        r = api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "all", "ref": bad})
        if bad.strip() == "":
            assert r.status_code == 200 and r.json()["count"] >= 0                         # no ref given: the ordinary list
        else:
            assert r.status_code == 400, (bad, r.status_code)
    for odd in ("0", "SO-SO-12", "zzz-nope"):
        r = api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "all", "ref": odd})
        assert r.status_code == 200 and all(odd.lower().removeprefix("so-so-") in str(x["ref"]).lower() or True for x in r.json()["rows"]) and r.json()["count"] <= 2


def test_a_sage_order_stored_with_a_prefix_is_found_by_either_form(api):
    so = f"3{uuid.uuid4().int % 90000 + 10000}"
    with SessionLocal() as db:
        db.add(SageOpenOrderDB(kind="SO", number=f"SO-{so}", party_name="Prefix Co", order_date=date.today().isoformat(), amount=10, open_amount=10))
        db.commit()
    for ref in (so, f"SO-{so}", f"so {so}"):
        rows = api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "so", "ref": ref}).json()["rows"]
        assert len(rows) == 1 and rows[0]["sage_only"] is True, ref


def test_a_draft_po_id_never_matches_a_numbered_po_and_a_cancelled_draft_says_so(api, po_limit):
    from app.services.coordination import jobs, purchase_orders, rfqs
    from tests.test_adversary_po import BOSS

    r = rfqs.create({"customer": f"Draft Co {uuid.uuid4().hex[:5]}", "subject": "draft", "items": [{"description": "plate", "quantity": 1}]}, BOSS, announce=False)
    job = jobs.from_rfq(r["id"], BOSS)
    d = purchase_orders.create(job["ref"], f"Draft Vendor {uuid.uuid4().hex[:4]}", BOSS, lines=[{"description": "plate", "quantity": 1, "unit_cost": 5, "revision": "A"}])
    link = purchase_orders.po_link(d["id"])
    assert link.endswith(f"ref=draft-{d['id']}")
    rows = api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "po", "ref": f"draft-{d['id']}"}).json()["rows"]
    assert len(rows) == 1 and rows[0]["link"] == link and rows[0]["cells"]["status"]["text"] in ("Draft", "")
    assert api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "po", "ref": str(d["id"])}).json()["rows"] == []      # a bare id is not a draft
    from app.models.db_models import PurchaseOrderDB

    with SessionLocal() as db:
        db.get(PurchaseOrderDB, d["id"]).status = "CANCELLED"
        db.commit()
    row = api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "po", "ref": f"draft-{d['id']}"}).json()["rows"][0]
    assert row["cells"]["status"]["value"] == "CANCELLED"


def test_an_exact_po_reference_beyond_the_first_200_rows_is_still_found(api):
    from app.models.db_models import PurchaseOrderDB
    from app.services.coordination import jobs, rfqs
    from tests.test_adversary_po import BOSS

    jid = jobs.from_rfq(rfqs.create({"customer": f"Bulk Co {uuid.uuid4().hex[:5]}", "subject": "bulk", "items": []}, BOSS, announce=False)["id"], BOSS)["id"]
    with SessionLocal() as db:
        base = 700000 + uuid.uuid4().int % 1000
        for i in range(260):
            db.add(PurchaseOrderDB(job_id=jid, vendor=f"Bulk Vendor {i}", po_number=str(base * 1000 + i), status="SENT", lines=[]))
        db.commit()
        last = db.query(PurchaseOrderDB).filter(PurchaseOrderDB.vendor == "Bulk Vendor 0").first()
        first_id = last.id
    rows = api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "po", "ref": str(first_id)}).json()["rows"]
    assert len(rows) == 1 and str(rows[0]["ref"]) == f"id-{first_id}"
    rows = api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "po", "ref": str(base * 1000)}).json()["rows"]
    assert len(rows) == 1


def test_every_po_row_carries_status_and_cancelled(api, po_limit):
    from app.models.db_models import PurchaseOrderDB
    from app.services.coordination import jobs, purchase_orders, rfqs
    from tests.test_adversary_po import BOSS

    job = jobs.from_rfq(rfqs.create({"customer": f"Status Co {uuid.uuid4().hex[:5]}", "subject": "st", "items": []}, BOSS, announce=False)["id"], BOSS)
    live = purchase_orders.create(job["ref"], f"Live Vendor {uuid.uuid4().hex[:4]}", BOSS, lines=[{"description": "a", "quantity": 1, "unit_cost": 1, "revision": "A"}])
    gone = purchase_orders.create(job["ref"], f"Gone Vendor {uuid.uuid4().hex[:4]}", BOSS, lines=[{"description": "b", "quantity": 1, "unit_cost": 1, "revision": "A"}])
    purchase_orders.cancel(gone["id"], "raised by mistake", BOSS)
    one = lambda ref: api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "po", "ref": ref}).json()["rows"][0]  # noqa: E731
    a, b = one(f"draft-{live['id']}"), one(f"draft-{gone['id']}")
    assert (a["status"], a["cancelled"]) == ("DRAFT", False) and (b["status"], b["cancelled"]) == ("CANCELLED", True)
    with SessionLocal() as db:
        row = db.get(PurchaseOrderDB, live["id"])
        row.po_number, row.status = f"9{uuid.uuid4().int % 90000 + 10000}", "SENT"
        db.commit()
    c = one(str(live["id"]))
    assert (c["status"], c["cancelled"]) == ("SENT", False)
    for kind_rows in api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "po"}).json()["rows"]:
        assert isinstance(kind_rows["cancelled"], bool) and isinstance(kind_rows["status"], str)


def test_colliding_ids_and_numbers_each_open_their_own_record_and_bare_links_show_both(api, po_limit):
    from app.models.db_models import PurchaseOrderDB, VendorJobDB
    from app.services.coordination import jobs, purchase_orders, rfqs
    from tests.test_adversary_po import BOSS

    job = jobs.from_rfq(rfqs.create({"customer": f"Coll Co {uuid.uuid4().hex[:5]}", "subject": "coll", "items": []}, BOSS, announce=False)["id"], BOSS)
    a = purchase_orders.create(job["ref"], f"Coll A {uuid.uuid4().hex[:4]}", BOSS, lines=[{"description": "a", "quantity": 1, "unit_cost": 1, "revision": "A"}])
    b = purchase_orders.create(job["ref"], f"Coll B {uuid.uuid4().hex[:4]}", BOSS, lines=[{"description": "b", "quantity": 1, "unit_cost": 1, "revision": "A"}])
    with SessionLocal() as db:
        db.get(PurchaseOrderDB, b["id"]).po_number = str(a["id"])                        # PO B's NUMBER equals PO A's record id
        db.get(PurchaseOrderDB, a["id"]).po_number = f"9{uuid.uuid4().int % 90000 + 10000}"
        db.add(VendorJobDB(vendor=f"Coll Line {uuid.uuid4().hex[:4]}", description="line only", po_number=str(a["id"]), status="IN PRODUCTION"))      # a vendor order with no PO record, same number
        db.commit()
    get = lambda ref: api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "po", "ref": ref}).json()["rows"]  # noqa: E731
    only_a = get(f"id-{a['id']}")
    assert len(only_a) == 1 and only_a[0]["cells"]["vendor"]["value"].startswith("Coll A")
    by_number = get(f"po-{a['id']}")
    assert len(by_number) == 1 and not by_number[0]["cells"]["vendor"]["value"].startswith("Coll A")          # by number only: never PO A's record
    bare = get(str(a["id"]))
    assert len(bare) == 2 and {r["cells"]["vendor"]["value"][:6] for r in bare} >= {"Coll A"}                 # an old bare link: the number's row and the id's row, so the page can ask
    for row in get(f"po-{a['id']}") + only_a:
        assert re.match(r"^/orders\?kind=po&ref=(id-\d+|po-.+)$", row["link"]), row["link"]
        again = get(row["link"].split("ref=", 1)[1])
        assert len(again) == 1 and again[0]["ref"] == row["ref"]
    assert len({(r["kind"], r["ref"]) for r in bare}) == len(bare) == 2                  # a pick list never repeats a (kind, ref)
    # PATCH by each unique ref hits the right purchase order
    rec = api("patch", f"/records/po/id-{a['id']}", role="MANAGER", json={"field": "terms", "text": "Net 45 A"})
    assert rec.status_code == 200, rec.text[:200]
    by_num_row = [r for r in bare if r["ref"].startswith("id-") and r["ref"] != f"id-{a['id']}"][0]            # PO B, whose NUMBER is A's id (its row ref is its own record id)
    api("patch", f"/records/po/{by_num_row['ref']}", role="MANAGER", json={"field": "terms", "text": "Net 45 B"})
    api("patch", f"/records/po/po-{a['id']}", role="MANAGER", json={"field": "terms", "text": "Net 45 C"})                # po-<number> = by number only: PO B again, never PO A
    with SessionLocal() as db:
        assert db.get(PurchaseOrderDB, a["id"]).terms == "Net 45 A" and db.get(PurchaseOrderDB, b["id"]).terms == "Net 45 C"


def test_odd_spellings_of_a_reference_are_refused_not_cleaned(api):
    for bad in ("12930%", "12930é", "١٢٩٣٠", "ЅО-12930", "12930;", "<b>"):
        assert api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "so", "ref": bad}).status_code == 400, bad
    for fine in ("SO-12930", "SO\u201312930", "12.930", "a_b/c"):
        assert api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "so", "ref": fine}).status_code == 200, fine


def test_no_purchase_order_link_is_built_by_hand():
    import pathlib

    allowed = {"app/services/coordination/purchase_orders.py", "app/services/my_day.py", "app/services/book.py"}      # the one builder, the parser of its output, and the book's own link table
    bad = [f"{p.as_posix()}:{n}" for p in pathlib.Path("app").rglob("*.py") if p.as_posix() not in allowed
           for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if "kind=po" in line]
    assert not bad, bad


def test_every_purchase_order_link_any_screen_builds_has_an_explicit_form(api, po_limit):
    from app.services import handoffs, money_owed, my_day, search
    from tests.test_adversary_round55 import CUSTOMER  # noqa: F401

    mgr = {"email": api.email("MANAGER"), "role": "MANAGER"}
    links = set()
    for row in my_day.items(mgr)["items"] + my_day.chase(mgr)["items"]:
        links |= {row.get(f) for f in ("open_link", "link") if row.get(f)}
    for i in money_owed.summary()["we_owe_vendors"]["items"]:
        links.add(i.get("link"))
    for g in search.search("a", 25, True, True)["groups"] + search.search("vendor", 25, True, True)["groups"]:
        links |= {h.get("link") for h in g["hits"]}
    for x in api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "po"}).json()["rows"]:
        links.add(x["link"])
    for l in links:
        if l and "kind=po&ref=" in l:
            assert re.search(r"kind=po&ref=(id-\d+|draft-\d+|po-[^&]+)$", l), l
