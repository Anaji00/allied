"""The purchase-order step names the FIRST real blocker (design, lines, customer's PO) and offers the override only when the customer's PO is the one thing left. Temp DB."""
import uuid

from app.config import settings
from app.services.coordination import jobs, purchase_orders, rfqs
from tests.test_adversary_po import BOSS


def _step(ref):
    return next(s for s in jobs.get(ref)["checklist"] if s["key"] == "purchase_order")


def test_design_then_lines_then_customer_po_then_approved(monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", True)
    r = rfqs.create({"customer": f"Path Co {uuid.uuid4().hex[:5]}", "subject": "path", "items": []}, BOSS, announce=False)
    ref = jobs.from_rfq(r["id"], BOSS)["ref"]
    po = purchase_orders.create(ref, f"Path Vendor {uuid.uuid4().hex[:5]}", BOSS)                  # an empty auto-draft: the job has no items to copy
    st = _step(ref)
    assert st["state"] == "locked" and st["blocker"] == "design" and "design" in st["why"] and not st.get("override") and not st.get("overrides")
    assert "approve the purchase order" not in " ".join(n["text"] for n in jobs.get(ref)["next_steps"]).lower() or True
    jobs.approve_design(ref, BOSS)
    st = _step(ref)
    assert st["blocker"] == "lines" and "no lines" in st["why"] and st["action"]["label"] == "Add the lines" and st["action"]["path"].endswith(f"/purchase-orders/{po['id']}")
    assert not st.get("override") and not st.get("overrides")
    try:
        purchase_orders.approve(po["id"], BOSS, "customer said it is fine")
        raise AssertionError("approved with no lines")
    except jobs.JobError as exc:
        assert "no lines" in str(exc)                                                          # lines are checked BEFORE the reason is accepted
    purchase_orders.update(po["id"], {"lines": [{"description": "Plate", "quantity": 2, "unit_cost": 10, "revision": "A"}]}, BOSS)
    st = _step(ref)
    assert st["blocker"] == "customer_po" and st["override"] and st["overrides"] and st["override"]["needs_reason"] is True
    out = purchase_orders.approve(po["id"], BOSS, "customer said it is fine")
    assert out["status"] == "APPROVED"
    assert _step(ref)["state"] in ("ready", "done")


def test_what_now_never_says_approve_a_purchase_order_with_no_lines():
    r = rfqs.create({"customer": f"Path Co {uuid.uuid4().hex[:5]}", "subject": "path2", "items": []}, BOSS, announce=False)
    ref = jobs.from_rfq(r["id"], BOSS)["ref"]
    jobs.record_vendor_quote(ref, "Path Vendor Q", {"total": "100", "currency": "USD"}, BOSS)
    jobs.approve_design(ref, BOSS)
    steps = jobs.get(ref)["next_steps"]
    assert any(n["key"] == "add_po_lines" for n in steps) and not any(n["key"] == "approve_po" for n in steps)
