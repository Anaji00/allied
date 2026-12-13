"""A purchase order the team sent by hand (own email, phone, portal): marked as sent, the deposit can then be recorded, and the job says what is waiting. Temp DB only; nothing is sent."""
from tests.conftest import staff_token
from tests.test_adversary_po import BOSS, OP


def H(role, who="sbh"):
    return {"Authorization": "Bearer " + staff_token(f"{who}-{role.lower()}@alliedweldingsystems.com", role)}


def _setup():
    """An approved PO with a payment schedule whose first payment waits for the PO to be issued, made by the operator OP."""
    from app.services import payments
    from app.services.coordination import jobs, purchase_orders, rfqs
    import uuid

    r = rfqs.create({"customer": "Hand Co", "subject": f"hand {uuid.uuid4().hex[:5]}", "items": [{"description": "liner", "quantity": 2}]}, OP, announce=False)
    j = jobs.from_rfq(r["id"], OP)
    jobs.approve_design(j["ref"], BOSS)
    po = purchase_orders.create(j["ref"], "Hand Vendor Ltd", OP, lines=[{"description": "liner", "quantity": 2, "unit_cost": 100, "revision": "A"}])
    purchase_orders.update(po["id"], {"vendor_email": "orders@hand-vendor.example.test"}, BOSS)
    po = purchase_orders.approve(po["id"], BOSS)
    payments.create_schedule(po["id"], "30/70", BOSS, currency="USD")
    return j["ref"], po


def test_marked_sent_by_hand_then_the_deposit_can_be_recorded(client, auth_enforced):
    from app.services import payments

    ref, po = _setup()
    job = client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json()
    step = next(s for s in job["next_steps"] if s["key"] == "mark_po_sent")
    assert step["action"]["label"] == "I already sent this purchase order myself" and step["action"]["path"].endswith(f"/{po['id']}/mark-sent")
    r = client.post(f"/api/v1/purchase-orders/{po['id']}/mark-sent", json={"how": "phone", "note": "Called Dave", "version": job["version"]}, headers=H("MANAGER"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "SENT" and r.json()["sent_by_hand"]["how"] == "phone"
    again = client.post(f"/api/v1/purchase-orders/{po['id']}/mark-sent", json={"how": "email"}, headers=H("MANAGER"))
    assert again.status_code == 400 and "already been sent" in again.text
    job2 = client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json()
    dep = next(w for w in job2["waiting"] if w.get("kind") == "record_deposit")
    assert dep["who"] == "us" and dep["amount_due"] == 60.0
    op_view = client.get(f"/api/v1/jobs/{ref}", headers=H("OPERATOR")).json()
    assert all("amount_due" not in w for w in op_view["waiting"])
    from app.services import vendor_payments

    got = vendor_payments.record(dep["tranche_id"], BOSS, paid_on="2026-12-01", reference="WIRE-HAND-1")                 # the deposit can be recorded now
    assert got["payment"]["reference"] == "WIRE-HAND-1"


def test_rights_stale_version_and_bad_input(client, auth_enforced):
    ref, po = _setup()
    url = f"/api/v1/purchase-orders/{po['id']}/mark-sent"
    assert client.post(url, json={"how": "email"}, headers=H("VIEWER")).status_code == 403
    other = client.post(url, json={"how": "email"}, headers=H("OPERATOR", "someoneelse"))
    assert other.status_code == 403
    assert client.post(url, json={"how": "carrier pigeon"}, headers=H("MANAGER")).status_code == 400
    assert client.post(url, json={"how": "email", "version": "deadbeef0000"}, headers=H("MANAGER")).status_code == 409
    assert client.post(url, json={"how": "email", "when": "2999-01-01"}, headers=H("MANAGER")).status_code == 400


def test_sage_not_ready_names_a_job_with_a_po_and_no_sales_order(client, auth_enforced):
    ref, po = _setup()
    out = client.get("/api/v1/sage/export/overview", headers=H("MANAGER")).json()
    row = next(n for n in out["not_ready"] if n.get("job_ref") == ref)
    assert row["kind"] == "job" and "no sales order yet: make the sales order" in row["text"] and ref in out["not_ready_text"]


def test_send_the_purchase_order_is_one_action_that_shows_then_sends_and_clears_the_waiting(client, auth_enforced, monkeypatch):
    from app.services.outbound_email_service import outbound_email_service
    from tests.test_adversary_po import FakeMail

    fake = FakeMail()
    monkeypatch.setattr(outbound_email_service, "send_purchase_order", fake.send_purchase_order)
    ref, po = _setup()
    job = client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json()
    step = job["next_steps"][0]
    assert step["key"] == "send_po" and step["action"]["path"].endswith(f"/purchase-orders/{po['id']}/send") and step["action"]["body"]["version"]
    shown = client.post(f"/api/v1/purchase-orders/{po['id']}/send", json={"version": job["version"]}, headers=H("MANAGER")).json()
    assert shown["sent"] is False and shown["draft"]["to"] and "Allied Welding Systems" in shown["draft"]["body"] and fake.sent == []
    done = client.post(f"/api/v1/purchase-orders/{po['id']}/send", json=shown["confirm"]["body"], headers=H("MANAGER"))
    assert done.status_code == 200, done.text
    out = done.json()
    assert out["sent"] is True and out["status"] == "SENT" and len(fake.sent) == 1
    assert not any(s["key"] in ("send_po", "mark_po_sent") for s in out["next_steps"])
    again = client.post(f"/api/v1/purchase-orders/{po['id']}/send", json={}, headers=H("MANAGER"))
    assert again.status_code in (400, 409, 422)


def test_confirm_with_email_off_says_queued_and_what_now_stops_offering_send(client, auth_enforced, monkeypatch):
    from app.services.outbound_email_service import outbound_email_service
    from tests.test_adversary_po import FakeMail

    fake = FakeMail(status="DRAFTED")                                        # email off: the message is only saved as a draft
    monkeypatch.setattr(outbound_email_service, "send_purchase_order", fake.send_purchase_order)
    monkeypatch.setattr(outbound_email_service, "status", lambda: {"mode": "DRAFT_ONLY", "redirect_to": None, "detail": "off"}, raising=False)
    ref, po = _setup()
    shown = client.post(f"/api/v1/purchase-orders/{po['id']}/send", json={}, headers=H("MANAGER")).json()
    out = client.post(f"/api/v1/purchase-orders/{po['id']}/send", json=shown["confirm"]["body"], headers=H("MANAGER")).json()
    assert out["sent"] is False and out["outcome"] == "queued_email_off" and out["status"] == "APPROVED" and "email is off" in out["message"] and out["email_mode"].startswith("Draft only")
    assert out["po"]["send_queued"]["by"]
    keys = [s["key"] for s in out["next_steps"]]
    assert "waiting_to_send" in keys and "send_po" not in keys
    job = client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json()
    assert [s["key"] for s in job["next_steps"]][0] == "waiting_to_send" and job["next_steps"][0]["action"] is None
    row = client.get(f"/api/v1/purchase-orders/{po['id']}", headers=H("MANAGER")).json()
    assert row["status"] == "APPROVED" and row["send_queued"]
    # once email is on again the purchase order is offered for sending as before
    monkeypatch.setattr(outbound_email_service, "status", lambda: {"mode": "LIVE", "redirect_to": None, "detail": "live"}, raising=False)
    job = client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json()
    assert [s["key"] for s in job["next_steps"]][0] == "send_po"
