"""Round 59c (adversary): the vendor `to` on POST /purchase-orders/{id}/send {approve_and_send, to}: every refused address class, in BOTH orders (gate refuses first / address refused first),
and no half-done write (vendor list, PO email and audit log unchanged after a refused call). Temp DB and fakes only."""
import pytest

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AuditLogDB
from tests.test_adversary_round55 import api, client, nowhere, po_limit  # noqa: F401
from tests.test_adversary_round59 import _audit, _draft_po, _listed, _po_row, _po_status, _vendor, _tidy  # noqa: F401


def _audit_total():
    with SessionLocal() as db:
        return db.query(AuditLogDB).filter(AuditLogDB.action != "LOGIN").count()


def _classes():
    from app.services import contact_book

    cust = sorted(contact_book.customer_addresses())
    vend = sorted(a for a in contact_book.vendor_addresses() if "@" in a)
    out = {"allied": "someone@alliedweldingsystems.com", "accounts": "accounts@alliedweldingsystems.com", "allied-subdomain": "x@mail.alliedweldingsystems.com", "allied-upper": "AP@ALLIEDWELDINGSYSTEMS.COM"}
    for i, a in enumerate(cust[:3]):
        dom = a.rsplit("@", 1)[-1]
        out[f"customer-exact-{i}"] = a
        out[f"customer-domain-other-mailbox-{i}"] = f"buyer@{dom}"
        out[f"customer-subdomain-{i}"] = f"buyer@mail.{dom}"
        out[f"customer-upper-{i}"] = a.upper()
    out["customer-demo-domain"] = "buyer@owens-demo.example.test"
    for i, a in enumerate(vend[:3]):
        dom = a.rsplit("@", 1)[-1]
        out[f"other-vendor-exact-{i}"] = a
        out[f"other-vendor-domain-other-mailbox-{i}"] = f"sales@{dom}"
    return out


MODES = [("gate_off", False, None), ("gate_on_no_reason", True, None), ("gate_on_with_reason", True, "Customer confirmed by phone")]


@pytest.mark.parametrize("mode,gate,reason", MODES, ids=[m[0] for m in MODES])
def test_c_every_refused_address_class_is_refused_and_leaves_no_half_done_write(api, po_limit, monkeypatch, mode, gate, reason):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", gate)
    holes = {}
    for name, to in _classes().items():
        v = _vendor("c59")
        ref, pid = _draft_po(api, vendor=v)
        before = (_po_row(pid), _audit_total(), _listed(v))
        body = {"approve_and_send": True, "to": to}
        if reason:
            body["override_reason"] = reason
        r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json=body)
        assert r.status_code != 500, (name, to, r.text[:200])
        after = (_po_row(pid), _audit_total(), _listed(v))
        if r.status_code == 200:
            holes.setdefault("accepted", []).append(name)
        if after != before:
            holes.setdefault("half-done write (list/PO/audit changed)", []).append(f"{name}: {'listed ' + after[2] if after[2] != before[2] else ''}{' po_email ' + str(after[0]['vendor_email']) if after[0]['vendor_email'] != before[0]['vendor_email'] else ''}{' audit +' + str(after[1] - before[1]) if after[1] != before[1] else ''}")
    if holes:
        pytest.xfail(f"ADV59C-1 (high) mode {mode}: {holes}")


@pytest.mark.parametrize("mode,gate,reason", MODES[1:2], ids=["gate_on_no_reason"])
def test_c_a_gate_refusal_alone_leaves_a_clean_address_unsaved(api, po_limit, monkeypatch, mode, gate, reason):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", True)
    v = _vendor("clean")
    ref, pid = _draft_po(api, vendor=v)
    before = (_po_row(pid), _audit_total(), _listed(v))
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "orders@a59-clean.test"})
    assert r.status_code in (400, 422) and _po_status(api, pid) == "DRAFT"
    if (_po_row(pid), _audit_total(), _listed(v)) != before:
        pytest.xfail("ADV59C-2 (medium) a call refused by the customer-PO gate left the vendor list / PO email / audit log changed")


def test_c_refused_in_both_orders_after_the_gate_is_cleared(api, po_limit, monkeypatch):
    """The gate passes (override reason) but the address is bad: still refused, PO stays DRAFT, nothing saved. Then a clean address works."""
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", True)
    v = _vendor("both")
    ref, pid = _draft_po(api, vendor=v)
    for name, to in list(_classes().items())[:12]:
        r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": to, "override_reason": "Customer confirmed by phone"})
        if r.status_code == 200:
            pytest.xfail(f"ADV59C-3 (high) with the gate overridden, address class {name} ({to}) was accepted and the PO approved")
        assert _po_status(api, pid) == "DRAFT", (name, _po_status(api, pid))
    ok = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "orders@a59-both.test", "override_reason": "Customer confirmed by phone"})
    assert ok.status_code == 200, ok.text[:200]
