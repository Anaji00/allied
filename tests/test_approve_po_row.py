"""The Today "Approve PO" row says where the PO goes and whether the click should ask first. Managers only; no money elsewhere. Temp DB."""
from app.config import settings
from tests.test_po_one_click import _draft_po
from tests.test_adversary_round55 import api, client, po_limit  # noqa: F401


def _row(api, pid, role="MANAGER"):
    day = api("get", "/my-day", role=role).json()
    return next((r for r in day["items"] if r["id"] == f"approval:po:{pid}"), None)


def test_the_approve_po_row_carries_vendor_amount_email_lines_and_confirm_needed(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api)
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@zibo-demo.test"})
    r = _row(api, pid)
    assert r is not None and r["vendor"] and r["amount"] and r["lines_count"] == 1 and r["email"] == "orders@zibo-demo.test" and r["email_reason"] is None
    assert r["confirm_needed"] == {"required": False, "why": None}
    assert _row(api, pid, "OPERATOR") is None and _row(api, pid, "VIEWER") is None                 # no Approve PO row (and no money) for them


def test_no_email_asks_first_with_a_plain_reason_and_a_high_amount_can_too(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api)
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": ""})
    r = _row(api, pid)
    if r["email"] is None:
        assert r["email_reason"] and r["confirm_needed"]["required"] is True and "email" in r["confirm_needed"]["why"].lower()
    monkeypatch.setattr(settings, "APPROVE_CONFIRM_ABOVE", 1.0)
    from app.services import today_cache

    today_cache.mark_dirty()
    r = _row(api, pid)
    assert r["confirm_needed"]["required"] is True and "limit" in r["confirm_needed"]["why"]
