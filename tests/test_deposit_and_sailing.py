"""Vendor deposit flag (master list column starts_after_deposit) and sailing visibility. Temp master list, temp DB, no real data."""
from datetime import date

import pytest

from app.config import settings
from app.services import deposit_wait, master_vendors, sailing_view


@pytest.fixture()
def master(tmp_path, monkeypatch):
    f = tmp_path / "master_vendors.csv"

    def write(text):
        f.write_text(text, encoding="utf-8")
        master_vendors._cache["stamp"] = None

    monkeypatch.setattr(settings, "MASTER_VENDORS_PATH", str(f))
    write("vendor_id,vendor_name,vendor_address,payment_terms,email,phone,po_special_instructions,starts_after_deposit\n"
          'ZIBO,Zibo Ceramic,"Zibo, Shandong, China",Net 45 Days,h@z.cn,,,yes\nNIB,Nibrock,"Mobile, AL, USA",Net 30 Days,d@n.com,,,\n')
    yield write
    master_vendors._cache["stamp"] = None


def test_flag_reads_yes_and_blank_and_missing_column(master):
    assert master_vendors.starts_after_deposit("ZIBO") is True
    assert master_vendors.starts_after_deposit("Zibo Ceramic") is True
    assert master_vendors.starts_after_deposit("NIB") is False
    assert master_vendors.starts_after_deposit("nobody") is False
    master("vendor_id,vendor_name,vendor_address,payment_terms,email,phone,po_special_instructions\nZIBO,Zibo Ceramic,China,Net 45,h@z.cn,,\n")
    assert master_vendors.starts_after_deposit("ZIBO") is False                 # an old file without the column keeps working


def test_status_without_schedule_is_waiting(master):
    s = deposit_wait.status("ZIBO", po_id=None, po_number=None)
    assert s["applies"] and s["waiting"] and s["deposit_paid"] is None
    assert deposit_wait.status("NIB")["waiting"] is False


def test_sailing_facts_ready_wed_sails_thu(monkeypatch):
    monkeypatch.setattr("app.services.coordination.sailing.applies", lambda j: True)
    j = {"expected": "2026-12-09", "need_by": "2026-12-20", "state": "on_track"}    # 9 Dec 2026 is a Wednesday
    f = sailing_view.of_assessed(j)
    assert f["expected_sailing"] == "2026-12-10" and f["makes_customer_date"] is True
    assert f["if_missed_sails_on"] == "2026-12-17" and f["weeks_behind_if_missed"] == 1
    assert f["sentence"].startswith("Ready Wed Dec 9, sails Thu Dec 10. Miss it and it sails Thu Dec 17.")
    late = sailing_view.of_assessed({"expected": "2026-12-09", "need_by": "2026-12-08", "state": "will_miss"})
    assert late["makes_customer_date"] is False


def test_sailing_not_applicable_is_null(monkeypatch):
    monkeypatch.setattr("app.services.coordination.sailing.applies", lambda j: False)
    f = sailing_view.of_assessed({"expected": "2026-12-09", "need_by": "2026-12-20", "state": "on_track"})
    assert f["expected_sailing"] is None and f["weeks_behind_if_missed"] is None and f["makes_customer_date"] is True


def test_waiting_state_and_early_chase(master):
    from app.services.coordination import vendors

    j = {"vendor": "ZIBO", "ordered_on": "2026-12-01", "quoted_lead_days": 40, "mode": "SEA", "waiting_for_deposit": True, "history": []}
    out = vendors.assess(j, None, None, date(2026, 12, 3))
    assert out["state"] == "waiting_for_deposit"
    assert vendors.first_follow_up(j) == date(2026, 12, 4)
    j2 = dict(j, waiting_for_deposit=False)
    assert vendors.first_follow_up(j2) == date(2027, 1, 10)


def test_deposit_paid_after_first_tranche_paid(master):
    from app.core.database import SessionLocal
    from app.models.db_models import PaymentScheduleDB, PaymentTrancheDB, PurchaseOrderDB

    with SessionLocal() as db:
        po = PurchaseOrderDB(job_id=1, vendor="Zibo Ceramic", status="APPROVED", po_number="9901", lines=[])
        db.add(po)
        db.flush()
        s = PaymentScheduleDB(po_id=po.id, vendor="Zibo Ceramic", total=100, terms_code="30/70", status="ACTIVE")
        db.add(s)
        db.flush()
        t1 = PaymentTrancheDB(schedule_id=s.id, seq=1, label="Deposit", percent=30, amount=30, trigger="PO_ISSUED", status="DUE")
        db.add_all([t1, PaymentTrancheDB(schedule_id=s.id, seq=2, label="Balance", percent=70, amount=70, trigger="DELIVERY_CONFIRMED", status="PENDING")])
        db.commit()
        pid = po.id
    assert deposit_wait.status("ZIBO", po_id=pid)["waiting"] is True
    with SessionLocal() as db:
        db.query(PaymentTrancheDB).filter(PaymentTrancheDB.seq == 1).update({"status": "PAID"})
        db.commit()
    got = deposit_wait.status("ZIBO", po_number="9901")
    assert got["waiting"] is False and got["deposit_paid"] is True


def test_deposit_field_is_manager_only_on_a_vendor_record():
    from app.services import records

    with pytest.raises(PermissionError):
        records.check_role("vendor", "starts_after_deposit", {"role": "OPERATOR"})
    records.check_role("vendor", "starts_after_deposit", {"role": "MANAGER"})
    assert any(f["field"] == "starts_after_deposit" and f["choices"] == ["yes", "no"] for f in records._schema("vendor"))
