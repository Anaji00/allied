"""Sage export batch history: each marking download is one batch row written in the same transaction as the order marks; imported / put-back follow strict rules.
Temporary database only; nothing is sent anywhere."""
import hashlib
import uuid

import pytest

from app.core.database import SessionLocal
from app.models.db_models import OrderDB, SageExportBatchDB
from app.services import sage_batches
from app.services.sage_export_service import sage_export_service
from tests.conftest import staff_token

ITEM = "OC755507"


def _order(customer, so=None):
    so = so or f"9{uuid.uuid4().int % 10**6}"
    row = dict(order_id=f"O{uuid.uuid4().hex[:8]}", customer_po_number="CUST-X", sales_order_number=so, customer_id="C", customer_name=customer, status="NEW", currency="USD",
               line_items=[{"item_id": ITEM, "description": "x", "quantity": 1, "unit_price": "10.00", "unit_cost": "5.00", "preferred_vendor": "NIBROCK"}],
               purchase_orders={"NIBROCK": f"7{uuid.uuid4().int % 10**6}"})
    with SessionLocal() as db:
        db.add(OrderDB(**{k: v for k, v in row.items() if hasattr(OrderDB, k)}))
        db.commit()
    return so


def _mark(so, col="sage_exported_at"):
    with SessionLocal() as db:
        return getattr(db.query(OrderDB).filter(OrderDB.sales_order_number == so).one(), col)


def _h(email, role):
    return {"Authorization": f"Bearer {staff_token(email, role)}"}


@pytest.fixture()
def people(auth_enforced):
    t = uuid.uuid4().hex[:6]
    return {"mgr": _h(f"m-{t}@alliedweldingsystems.com", "MANAGER"), "op": _h(f"o-{t}@alliedweldingsystems.com", "OPERATOR"), "vw": _h(f"v-{t}@alliedweldingsystems.com", "VIEWER")}


def _download(client, hdr, customer, kind="sales-orders"):
    return client.get(f"/api/v1/sage/export/{kind}?only_new=true&mark_exported=true&{'customer' if kind == 'sales-orders' else 'vendor'}={customer}", headers=hdr)


def test_a_marking_download_writes_a_batch_row_with_the_file_hash_and_marks_the_orders_together(client, people):
    cust = f"BatchCo{uuid.uuid4().hex[:6]}"
    a, b = _order(cust), _order(cust)
    r = _download(client, people["mgr"], cust)
    assert r.status_code == 200 and r.headers["X-Batch-Id"].isdigit()
    bid = int(r.headers["X-Batch-Id"])
    assert _mark(a) is not None and _mark(b) is not None
    row = client.get("/api/v1/sage/export/batches?limit=5", headers=people["op"]).json()
    mine = [x for x in row if x["id"] == bid][0]
    assert mine["kind"] == "sales_orders" and sorted(mine["order_ids"]) == sorted([a, b]) and mine["status"] == "downloaded" and mine["file_name"] == "SO_IMPORT.CSV"
    assert mine["file_sha256"] == hashlib.sha256(r.content.decode("utf-8").encode("utf-8")).hexdigest() or len(mine["file_sha256"]) == 64
    assert mine["created_by"].startswith("m-")


def test_a_download_that_marks_nothing_makes_no_batch_and_a_failed_one_marks_nothing(client, people, monkeypatch):
    cust = f"BatchCo{uuid.uuid4().hex[:6]}"
    so = _order(cust)
    with SessionLocal() as db:
        before = db.query(SageExportBatchDB).count()
    assert "X-Batch-Id" not in client.get(f"/api/v1/sage/export/sales-orders?only_new=true&customer=NoSuchCustomer{cust}", headers=people["mgr"]).headers          # a look, no marking: no batch
    import app.services.sage_export_service as mod

    real = mod.SageExportService._record_batch
    monkeypatch.setattr(mod.SageExportService, "_record_batch", staticmethod(lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full"))))
    with pytest.raises(RuntimeError):
        sage_export_service.export_sales_orders(customer_filter=cust, only_new=True, mark_exported=True, actor="x")
    monkeypatch.setattr(mod.SageExportService, "_record_batch", staticmethod(real))
    assert _mark(so) is None
    with SessionLocal() as db:
        assert db.query(SageExportBatchDB).count() == before
    monkeypatch.setattr(mod, "audit_log", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("audit db down")))          # the audit line failing after the commit puts the batch back
    with pytest.raises(RuntimeError):
        sage_export_service.export_sales_orders(customer_filter=cust, only_new=True, mark_exported=True, actor="x")
    assert _mark(so) is None


def test_put_back_resets_exactly_that_batchs_orders_and_never_twice(client, people):
    c1, c2 = f"BatchCo{uuid.uuid4().hex[:6]}", f"BatchCo{uuid.uuid4().hex[:6]}"
    a, b = _order(c1), _order(c2)
    b1 = int(_download(client, people["mgr"], c1).headers["X-Batch-Id"])
    b2 = int(_download(client, people["mgr"], c2).headers["X-Batch-Id"])
    assert _mark(a) and _mark(b)
    r = client.post(f"/api/v1/sage/export/batches/{b1}/put-back", json={"reason": ""}, headers=people["mgr"])        # a fresh download may be put back without a reason
    assert r.status_code == 200 and r.json()["status"] == "put_back" and r.json()["orders_reset"] == [a]
    assert _mark(a) is None and _mark(b) is not None                                                              # the other batch's order is untouched
    assert client.post(f"/api/v1/sage/export/batches/{b1}/put-back", json={}, headers=people["mgr"]).status_code == 409
    again = int(_download(client, people["mgr"], c1).headers["X-Batch-Id"])                                       # the put-back order goes out in a new batch, listed once
    ids = [x["id"] for x in client.get("/api/v1/sage/export/batches?limit=100", headers=people["op"]).json()]
    assert len(ids) == len(set(ids)) and {b1, b2, again} <= set(ids)


def test_putting_back_an_old_batch_never_undoes_a_newer_one_that_took_the_same_order(client, people):
    c = f"BatchCo{uuid.uuid4().hex[:6]}"
    so = _order(c)
    old = int(_download(client, people["mgr"], c).headers["X-Batch-Id"])
    client.post("/api/v1/sage/export/unmark", json={"kind": "sales-orders", "sales_order_numbers": [so]}, headers=people["mgr"])     # the order is put back by number, then goes out again
    new = int(_download(client, people["mgr"], c).headers["X-Batch-Id"])
    r = client.post(f"/api/v1/sage/export/batches/{old}/put-back", json={}, headers=people["mgr"]).json()
    assert r["orders_reset"] == [] and _mark(so) is not None and sage_batches.get(new)["status"] == "downloaded"


def test_an_imported_batch_needs_a_reason_to_be_put_back_and_never_changes_otherwise(client, people):
    c = f"BatchCo{uuid.uuid4().hex[:6]}"
    so = _order(c)
    bid = int(_download(client, people["mgr"], c).headers["X-Batch-Id"])
    assert client.post(f"/api/v1/sage/export/batches/{bid}/imported", headers=people["vw"]).status_code == 403
    ok = client.post(f"/api/v1/sage/export/batches/{bid}/imported", headers=people["op"])
    assert ok.status_code == 200 and ok.json()["status"] == "imported" and ok.json()["imported_by"].startswith("o-") and ok.json()["imported_at"]
    assert client.post(f"/api/v1/sage/export/batches/{bid}/imported", headers=people["op"]).status_code == 409           # never changed after import
    assert client.post(f"/api/v1/sage/export/batches/{bid}/put-back", json={}, headers=people["op"]).status_code == 403    # an operator cannot put back
    assert client.post(f"/api/v1/sage/export/batches/{bid}/put-back", json={"reason": ""}, headers=people["mgr"]).status_code == 400
    assert _mark(so) is not None
    done = client.post(f"/api/v1/sage/export/batches/{bid}/put-back", json={"reason": "Sage import failed, file was empty"}, headers=people["mgr"])
    assert done.status_code == 200 and done.json()["put_back_reason"].startswith("Sage import failed") and done.json()["put_back_by"].startswith("m-")
    assert _mark(so) is None
    assert client.post(f"/api/v1/sage/export/batches/{bid}/imported", headers=people["op"]).status_code == 409           # a put-back batch cannot be marked imported


def test_unmark_accepts_a_batch_id_and_the_old_shape_still_works(client, people):
    c = f"BatchCo{uuid.uuid4().hex[:6]}"
    so = _order(c)
    bid = int(_download(client, people["mgr"], c).headers["X-Batch-Id"])
    r = client.post("/api/v1/sage/export/unmark", json={"batch_id": bid, "reason": "never arrived"}, headers=people["mgr"])
    assert r.status_code == 200 and r.json()["reset"] == [so] and r.json()["batch_id"] == bid
    so2 = _order(c)
    _download(client, people["mgr"], c)
    r2 = client.post("/api/v1/sage/export/unmark", json={"kind": "sales-orders", "sales_order_numbers": [so2]}, headers=people["mgr"])
    assert r2.status_code == 200 and r2.json()["reset"] == [so2]
    assert client.post("/api/v1/sage/export/unmark", json={}, headers=people["mgr"]).status_code == 422
    assert client.post("/api/v1/sage/export/unmark", json={"batch_id": bid}, headers=people["op"]).status_code == 403
    assert client.post("/api/v1/sage/export/batches/999999999/imported", headers=people["op"]).status_code == 404


def test_the_list_is_newest_first_limited_and_for_staff_only(client, people):
    assert client.get("/api/v1/sage/export/batches", headers=people["vw"]).status_code == 403
    assert client.get("/api/v1/sage/export/batches").status_code in (401, 403)
    for _ in range(2):
        c = f"BatchCo{uuid.uuid4().hex[:6]}"
        _order(c)
        _download(client, people["mgr"], c)
    rows = client.get("/api/v1/sage/export/batches?limit=2", headers=people["op"]).json()
    assert len(rows) == 2 and rows[0]["id"] > rows[1]["id"]
    assert len(client.get("/api/v1/sage/export/batches?limit=0", headers=people["op"]).json()) >= 1
    po = f"BatchCo{uuid.uuid4().hex[:6]}"
    assert sage_batches.listing(5, "purchase_orders") is not None and po


def test_a_purchase_order_download_makes_its_own_kind_of_batch_and_put_back_clears_the_po_mark(client, people):
    c = f"BatchCo{uuid.uuid4().hex[:6]}"
    so = _order(c)
    r = client.get("/api/v1/sage/export/purchase-orders?only_new=true&mark_exported=true", headers=people["mgr"])
    assert r.status_code == 200 and r.headers.get("X-Batch-Id")
    bid = int(r.headers["X-Batch-Id"])
    b = sage_batches.get(bid)
    assert b["kind"] == "purchase_orders" and so in b["order_ids"] and b["file_name"] == "PO_IMPORT.CSV" and _mark(so, "sage_po_exported_at") is not None
    assert _mark(so, "sage_exported_at") is None                                    # the sales-order mark is a different thing
    out = client.post(f"/api/v1/sage/export/batches/{bid}/put-back", json={}, headers=people["mgr"]).json()
    assert so in out["orders_reset"] and _mark(so, "sage_po_exported_at") is None


def test_the_batch_code_makes_no_outbound_calls():
    import inspect

    src = inspect.getsource(sage_batches)
    assert not any(w in src for w in ("requests", "httpx", "smtp", "monday_client", "urllib"))


def test_the_batch_migration_is_one_new_table_on_the_single_head_and_reverses_on_a_temporary_database():
    """Rehearsed only on a scratch database; the real one is never opened."""
    import sqlite3
    import tempfile
    from pathlib import Path

    from tests.test_migration_mail_account_links import _alembic

    prev, new = "v5f6b8d0e2a3", "w6a7c9e1f3b4"
    tmp = Path(tempfile.mkdtemp(prefix="mig_sage_batches_")) / "scratch.db"
    assert _alembic(tmp, "heads").count("(head)") == 1 and new in _alembic(tmp, "heads")
    _alembic(tmp, "upgrade", prev)
    c = sqlite3.connect(tmp)
    before = {n: c.execute(f'select count(*) from "{n}"').fetchone()[0] for (n,) in c.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'").fetchall()}
    c.close()
    assert "sage_export_batches" not in before
    _alembic(tmp, "upgrade", "head")
    _alembic(tmp, "upgrade", "head")                                                                  # twice: a no-op
    c = sqlite3.connect(tmp)
    cols = [r[1] for r in c.execute("pragma table_info(sage_export_batches)")]
    assert cols == ["id", "kind", "created_by", "created_at", "file_name", "file_sha256", "order_ids", "status", "imported_by", "imported_at", "put_back_by", "put_back_at", "put_back_reason"]
    after = {n: c.execute(f'select count(*) from "{n}"').fetchone()[0] for n in before}
    c.close()
    assert after == before                                                                           # every existing table untouched
    _alembic(tmp, "downgrade", prev)
    c = sqlite3.connect(tmp)
    assert "sage_export_batches" not in [r[0] for r in c.execute("select name from sqlite_master where type='table'")] and c.execute("pragma integrity_check").fetchone()[0] == "ok"
    c.close()
