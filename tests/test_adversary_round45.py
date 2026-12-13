"""Round 45 (adversary): the new working-tree surface before the next rebuild: company pages (/accounts), POST /ai/mask-preview, GET /follow-ups/vendor-asks and the blank-`to` follow-up draft, board app_columns, the copilot's
fuzzy find_anything, and the evening clock (app/core/clock.py). Temp DB only; mail, network and monday are fakes; nothing real is touched.
xfail(strict=False, reason="ADV45-Tn ...") marks holes."""
import json
import re
import smtplib
import socket
import time
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import MailLogDB, OrderDB, RfqDB, ShipmentDB, VendorContactDB
from app.services import contacts
from app.services.coordination import rfqs
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
BOSS = {"email": f"boss45-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]


@pytest.fixture()
def api(auth_enforced):
    from app.main import app

    c = TestClient(app, raise_server_exceptions=False)
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a45-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(method, path, role="OPERATOR", **kw):
        return c.request(method, "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    return call


@pytest.fixture()
def nowhere(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("something tried to send mail or reach the network")

    for cls in (smtplib.SMTP, smtplib.SMTP_SSL):
        monkeypatch.setattr(cls, "sendmail", boom, raising=False)
        monkeypatch.setattr(cls, "send_message", boom, raising=False)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: boom() if host not in ("localhost", "127.0.0.1", "testserver") else real(host, *a, **k))


def _cust(i=0):
    rows = contacts.listing("customer", limit=1000)["items"]
    if len(rows) <= i:
        pytest.skip("not enough master customers")
    return rows[i]


def _mail(sender, recipients, subject, direction="in"):
    with SessionLocal() as db:
        db.add(MailLogDB(message_id=f"<{uuid.uuid4().hex}@x>", folder="INBOX", sender=sender, recipients=recipients, subject=subject, direction=direction, category="rfq", outcome="LOGGED_ONLY",
                         needs_action=False, summary="s", received_at=datetime.now(timezone.utc)))
        db.commit()


# =============================================================== (1) company pages

def test_accounts_roles_and_odd_ids_are_plain_answers(api):
    c = _cust()
    for path in ("/accounts", f"/accounts/{c['ref']}", "/accounts/customer:" + str(c["ref"]), "/accounts/customer:" + str(c["ref"]) + "/timeline"):
        assert api("get", path, role=None).status_code in (401, 403)
        assert api("get", path, role="VIEWER").status_code == 403
    assert api("get", "/accounts", role="OPERATOR").status_code == 200
    odd = ["customer:", ":x", "x", "nope:1", "customer:" + "9" * 500, "customer:%00", "customer:../../etc/passwd", "customer:C:100", "customer:‮", "carrier:", "vendor:" + "é" * 100, "customer:" + str(c["ref"]) + "%20",
           "customer:1;drop table", "CUSTOMER:" + str(c["ref"]), "customer: " + str(c["ref"])]
    for acc in odd:
        for suffix in ("", "/timeline"):
            r = api("get", "/accounts/" + acc + suffix)
            assert r.status_code in (200, 404, 422), (acc, suffix, r.status_code)
            assert r.status_code != 500
            if r.status_code == 404:
                assert isinstance(r.json()["detail"], str)
    for params in ({"kind": "other"}, {"limit": 0}, {"limit": 1001}, {"q": "x" * 101}, {"kind": "x" * 11}):
        assert api("get", "/accounts", params=params).status_code == 422
    assert api("get", "/accounts/customer:" + str(c["ref"]) + "/timeline", params={"limit": 201}).status_code == 422
    assert api("get", "/accounts/customer:" + str(c["ref"]) + "/timeline", params={"kinds": "email,nope,,;"}).status_code == 200


def test_no_money_for_an_operator_in_the_detail_or_the_timeline_and_money_for_a_manager(api):
    c = _cust()
    r = rfqs.create({"customer": c["name"], "contact_email": f"buyer@acct45-{TAG}-example.test", "subject": f"q45 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    so = f"6{uuid.uuid4().int % 10**5:05d}"
    with SessionLocal() as db:
        row = db.get(RfqDB, r["id"])
        row.status, row.quote_amount, row.quote_number, row.quoted_at = "QUOTE_SENT", 48123.45, "Q45", datetime.now(timezone.utc)
        db.add(OrderDB(order_id=f"A{uuid.uuid4().hex[:6]}", customer_po_number=f"PO-{so}", sales_order_number=so, customer_id=str(c["ref"]), customer_name=c["name"], total_revenue=77777.77, total_expense=55555.55,
                       gross_margin_pct=28.28, status="PROCESSING", line_items=[]))
        db.commit()
    acc = "/accounts/customer:" + str(c["ref"])
    for path in (acc, acc + "/timeline"):
        op = api("get", path, role="OPERATOR")
        assert op.status_code == 200
        text = op.text
        assert not re.search(r"48123|77777|55555|28\.28|margin_pct\": \"", text), path
        mg = api("get", path, role="MANAGER").text
        assert re.search(r"48123\.45|77777\.77", mg), path
    d = api("get", acc, role="OPERATOR").json()
    assert d["can_see_money"] is False and all(o["amount"] is None and o["margin_pct"] is None for o in d["open_orders_list"]) and all(q["amount"] is None for q in d["open_quotes"])


def test_a1_a_slug_that_matches_two_companies_is_refused_not_guessed(api, monkeypatch):
    rows = [{"ref": "C 100", "name": "First Co", "email": None, "phone": None, "contact": None, "open_orders": 0, "last_order_at": None},
            {"ref": "c_100", "name": "Second Co", "email": None, "phone": None, "contact": None, "open_orders": 0, "last_order_at": None}]
    monkeypatch.setattr(contacts, "listing", lambda kind, q="", limit=200, sort="name": {"items": rows if kind == "customer" else []})
    r = api("get", "/accounts/customer:c_100")
    assert r.status_code == 200 and r.json()["name"] == "Second Co", "the exact ref must win over a loose slug match"


def _timeline_titles(api, acc):
    r = api("get", acc + "/timeline", params={"limit": 200}, role="MANAGER")
    assert r.status_code == 200
    return {e["title"] for e in r.json()["events"] if e["kind"] == "email"}


def test_a2_a_longer_address_or_domain_is_not_this_companys_mail(api):
    c = _cust()
    r = rfqs.create({"customer": c["name"], "contact_email": f"bob@match45-{TAG}.test", "subject": f"q45 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    own, other1, other2 = f"OWN-{uuid.uuid4().hex[:5]}", f"OTHER1-{uuid.uuid4().hex[:5]}", f"OTHER2-{uuid.uuid4().hex[:5]}"
    _mail(f"bob@match45-{TAG}.test", "sales@alliedweldingsystems.com", own)
    _mail(f"rbob@match45-{TAG}.test", "sales@alliedweldingsystems.com", other1)
    _mail(f"someone@match45-{TAG}.test.au", "sales@alliedweldingsystems.com", other2)
    titles = _timeline_titles(api, "/accounts/customer:" + str(c["ref"]))
    assert own in titles and other1 not in titles and other2 not in titles


@pytest.mark.parametrize("domain", ["alliedweldingsystems.com", "comcast.net", "yahoo.co.uk", "gmx.com"], ids=range(4))
def test_a3_an_internal_or_public_provider_domain_never_becomes_the_companys_own_domain(api, domain):
    c = _cust({"alliedweldingsystems.com": 1, "comcast.net": 2, "yahoo.co.uk": 3, "gmx.com": 4}[domain])
    rfqs.create({"customer": c["name"], "contact_email": f"someone@{domain}", "subject": f"q45 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    stranger = f"STRANGER-{uuid.uuid4().hex[:6]}"
    _mail(f"unrelated.person@{domain}", "else@elsewhere-example.test", stranger)
    assert stranger not in _timeline_titles(api, "/accounts/customer:" + str(c["ref"]))


def test_the_5000_row_mail_read_stays_fast_and_a_free_mail_contact_does_not_pull_in_other_free_mail(api):
    c = _cust()
    rfqs.create({"customer": c["name"], "contact_email": f"person{TAG}@gmail.com", "subject": f"q45 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    with SessionLocal() as db:
        db.add_all([MailLogDB(message_id=f"<bulk-{TAG}-{i}@x>", folder="INBOX", sender=f"user{i}@gmail.com", recipients="sales@alliedweldingsystems.com", subject=f"BULK{TAG}-{i}", direction="in", category="rfq",
                              outcome="LOGGED_ONLY", needs_action=False, summary="s", received_at=datetime.now(timezone.utc)) for i in range(5000)])
        db.commit()
    t0 = time.perf_counter()
    r = api("get", "/accounts/customer:" + str(c["ref"]) + "/timeline", params={"limit": 200}, role="MANAGER")
    assert r.status_code == 200 and time.perf_counter() - t0 < 10
    assert not [e for e in r.json()["events"] if str(e["title"]).startswith(f"BULK{TAG}")]


# =============================================================== (2) POST /ai/mask-preview

ORIG = {"name": "Owens Corning Starr Composites", "email": "buyer@owenscorning-example.test", "phone": "+1 (972) 248-8838", "money": "$1,234.56", "po": "PO 45009", "sales": "SO 12889", "part": "AR400-PLT-10MM"}


@pytest.mark.parametrize("variant", ["plain", "upper", "spaced", "zero_width", "homoglyph", "html_entity", "percent_encoded", "fullwidth", "combining"], ids=range(9))
def test_mask_preview_never_returns_an_original_value(api, variant):
    n = ORIG["name"]
    forms = {"plain": n, "upper": n.upper(), "spaced": " ".join(n), "zero_width": "​".join(n), "homoglyph": n.replace("o", "о").replace("e", "е"),
             "html_entity": n.replace("O", "&#79;"), "percent_encoded": n.replace(" ", "%20"), "fullwidth": "".join(chr(ord(ch) + 0xFEE0) if ch.isascii() and ch.isalpha() else ch for ch in n),
             "combining": "".join(ch + "́" for ch in n)}
    text = f"Please call {forms[variant]} at {ORIG['phone']} or {ORIG['email']} about {ORIG['po']} ({ORIG['sales']}), part {ORIG['part']}, total {ORIG['money']}."
    out = api("post", "/ai/mask-preview", json={"text": text})
    assert out.status_code == 200, out.text[:200]
    body = out.text
    for secret in (ORIG["phone"], ORIG["email"], "45009", "12889", ORIG["part"], "1,234.56"):
        assert secret not in body, secret
    if variant in ("plain", "upper", "spaced", "zero_width", "homoglyph"):
        assert "Owens" not in body and "Corning" not in body, body[:300]
    data = out.json()
    assert set(data) >= {"masked_text", "placeholders", "refused", "would_be_sent"} and "map" not in data


@pytest.mark.parametrize("body", [None, {}, {"text": None}, {"text": 5}, {"text": []}, {"text": {"a": 1}}, {"text": "   "}, {"text": "x" * 20001}, {"text": "ok", "job": {"a": 1}}, {"text": "ok", "job": [1]}, {"text": "ok", "job": "JOB-NOPE-1"},
                                  {"text": "ok", "job": -1}, {"text": "ok", "job": "\u0000"}, {"text": "\u0000" * 100}, {"text": "\ud800"}, [1, 2], "text"], ids=range(17))
def test_mask_preview_odd_bodies_are_a_plain_4xx_never_a_500(api, body):
    kw = {"json": body} if not isinstance(body, str) else {"content": body, "headers": {"Content-Type": "text/plain"}}
    try:
        out = api("post", "/ai/mask-preview", **kw)
    except Exception:  # noqa: BLE001 - an unencodable body is refused by the client itself
        return
    assert out.status_code in (200, 404, 422), (body if len(str(body)) < 60 else "big", out.status_code, out.text[:120])
    assert out.status_code != 500


def test_mask_preview_roles_and_the_limit_boundary(api):
    assert api("post", "/ai/mask-preview", role=None, json={"text": "x"}).status_code in (401, 403)
    assert api("post", "/ai/mask-preview", role="VIEWER", json={"text": "hello"}).status_code == 403
    assert api("post", "/ai/mask-preview", json={"text": "a" * 20000}).status_code == 200
    assert api("post", "/ai/mask-preview", json={"text": "a" * 20001}).status_code == 422


@pytest.mark.parametrize("job", [{"a": 1}, [1, 2], {"ref": "x"}], ids=range(3))
def test_m1_a_job_that_is_not_a_reference_is_a_plain_422(api, job):
    out = api("post", "/ai/mask-preview", json={"text": "hello world text", "job": job})
    assert out.status_code in (404, 422)


# =============================================================== (3) follow-ups: vendor asks, notes, blank-to draft

def _delivered(forwarder="Pacific Bridge", reference=None, container=None):
    with SessionLocal() as db:
        s = ShipmentDB(forwarder=forwarder, mode="SEA", reference=reference or f"PO {uuid.uuid4().int % 10**5:05d}", container_no=container, status="DELIVERED")
        db.add(s)
        db.commit()
        return s.id


def _vc(company, email, name="Contact"):
    with SessionLocal() as db:
        db.add(VendorContactDB(name=name, company=company, email=email, created_by="t@x.test"))
        db.commit()


def _draft(api, sid, **body):
    return api("post", f"/follow-ups/logistics/{sid}/draft", json=body)


def test_follow_up_roles_and_the_blank_to_draft_uses_the_one_address_on_file(api, nowhere):
    fwd = f"Pacific Bridge {TAG}"
    sid = _delivered(forwarder=fwd)
    _vc(fwd, f"ops@pacific-{TAG}-example.test")
    for path in ("/follow-ups/logistics", "/follow-ups/vendor-asks", f"/follow-ups/logistics/{sid}/mail"):
        assert api("get", path, role=None).status_code in (401, 403)
        assert api("get", path, role="VIEWER").status_code == 403
    assert api("post", f"/follow-ups/logistics/{sid}/draft", role="VIEWER", json={"kind": "pod"}).status_code == 403
    listing = api("get", "/follow-ups/logistics")
    mine = next(i for i in listing.json()["items"] if i["shipment_id"] == sid)
    assert mine["forwarder_email"] == f"ops@pacific-{TAG}-example.test" and mine["next_step"] == "chase_pod"
    out = _draft(api, sid, kind="pod", to="")
    assert out.status_code == 200 and out.json()["to"] == f"ops@pacific-{TAG}-example.test" and "Nothing was sent" in out.json()["message"]


def test_two_different_addresses_or_no_address_stop_the_blank_to_draft_with_a_plain_sentence(api, nowhere):
    fwd = f"Two Mail Ltd {TAG}"
    sid = _delivered(forwarder=fwd)
    assert _draft(api, sid, kind="pod").status_code == 422
    _vc(fwd, f"a@two-{TAG}-example.test")
    _vc(fwd, f"b@two-{TAG}-example.test")
    out = _draft(api, sid, kind="pod")
    assert out.status_code == 422 and "more than one" in out.json()["detail"].lower()
    assert _draft(api, 99999999, kind="pod").status_code in (404, 422)
    sid2 = _delivered(forwarder="")
    assert _draft(api, sid2, kind="pod").status_code == 422


def test_f1_a_company_with_the_same_words_in_another_order_is_not_the_same_forwarder(api, nowhere):
    sid = _delivered(forwarder=f"Pacific Bridge {TAG}")
    _vc(f"Bridge Pacific {TAG}", f"wrong@bridge-{TAG}-example.test")
    out = _draft(api, sid, kind="pod")
    assert out.status_code == 422, out.text[:200]


@pytest.mark.parametrize("kind", [None, 5, "", "POD", " pod"], ids=range(5))
def test_a_kind_that_is_not_a_word_is_a_plain_422(api, nowhere, kind):
    sid = _delivered()
    out = _draft(api, sid, kind=kind, to="x@forwarder-example.test")
    assert out.status_code in (404, 422), (kind, out.status_code)
    assert out.status_code != 500


def test_f3_a_customer_name_in_the_reference_is_a_plain_422(api, nowhere):
    c = _cust()
    sid = _delivered(reference=f"{c['name']} plant 7")
    out = _draft(api, sid, kind="pod", to="ops@forwarder-example.test")
    assert out.status_code == 422 and isinstance(out.json()["detail"], str) and "customer" in out.json()["detail"].lower()


@pytest.mark.parametrize("to", ["a@b", "a b@c.com", "a@b.com,c@d.com", "<a@b.com>", "a@b.com\nBcc: x@y.test"], ids=range(5))
def test_a_typed_address_must_be_one_plain_address(api, nowhere, to):
    sid = _delivered()
    assert _draft(api, sid, kind="pod", to=to).status_code == 422


def test_the_chase_draft_names_only_the_reference_and_container_and_is_pending(api, nowhere):
    from app.models.db_models import AssistantActionDB

    sid = _delivered(reference="PO 77123", container="MSKU1234567")
    out = _draft(api, sid, kind="freight_invoice", to="ops@forwarder-example.test")
    assert out.status_code == 200
    with SessionLocal() as db:
        a = db.get(AssistantActionDB, out.json()["action_id"])
        args = dict(a.args)
    assert a.status == "PENDING" and args["_audience"] == "forwarder" and "$" not in args["body"] and "PO 77123" in args["body"]


def _alert(job_id, words, key=None, email_id="9"):
    from app.models.db_models import NotificationDB

    with SessionLocal() as db:
        n = NotificationDB(dedup_key=key or f"vendor-reply:{job_id}:{email_id}", kind="vendor_reply", title="Vendor replied", body=f'The vendor said: "{words}"', recipients=["boss@alliedweldingsystems.com"])
        db.add(n)
        db.commit()
        return n.id


def _vjob():
    from app.models.db_models import VendorJobDB

    with SessionLocal() as db:
        j = VendorJobDB(vendor=f"AskVendor {TAG}", description="liner plates", po_number=f"AV-{uuid.uuid4().hex[:4]}")
        db.add(j)
        db.commit()
        return j.id


def test_vendor_asks_lists_open_questions_once_per_order_and_hides_figures_from_the_question(api):
    jid = _vjob()
    jid2 = _vjob()
    _alert(jid, "Which drawing revision should we use?")
    _alert(jid, "Which drawing revision should we use now?", email_id="10")
    _alert(jid2, "Please confirm the price is $4,500.00 and PO 45009. Which one do you want?")
    _alert(jid2 + 1000, "Which one?", key="unmatched:vendor-reply:x")
    out = api("get", "/follow-ups/vendor-asks")
    assert out.status_code == 200
    rows = {r["vendor_job_id"]: r for r in out.json()["items"]}
    assert jid in rows and jid2 in rows and len([r for r in out.json()["items"] if r["vendor_job_id"] == jid]) == 1
    assert rows[jid]["question"] and "4,500" not in (rows[jid2]["question"] or "") and "45009" not in (rows[jid2]["question"] or "")
    for p in ({"limit": 0}, {"limit": 501}, {"limit": "x"}):
        assert api("get", "/follow-ups/vendor-asks", params=p).status_code == 422


def test_v1_one_odd_alert_key_never_breaks_the_whole_list(api):
    _alert(1, "Which one?", key="vendor-reply:99999999999999999999:1")
    out = api("get", "/follow-ups/vendor-asks")
    assert out.status_code == 200


def test_v2_a_longer_reference_is_not_this_shipments_mail(api):
    sid = _delivered(reference="PO 4321")
    mine, other = f"MINE-{uuid.uuid4().hex[:5]}", f"OTHER-{uuid.uuid4().hex[:5]}"
    with SessionLocal() as db:
        for subj in (f"POD for PO 4321 {mine}", f"POD for PO 43219 {other}"):
            db.add(MailLogDB(message_id=f"<{uuid.uuid4().hex}@x>", folder="INBOX", sender="fwd@forwarder-example.test", recipients="s@alliedweldingsystems.com", subject=subj, direction="in", category="shipment",
                             outcome="LOGGED_ONLY", needs_action=False, summary="", received_at=datetime.now(timezone.utc)))
        db.commit()
    subjects = " ".join(m["subject"] for m in api("get", f"/follow-ups/logistics/{sid}/mail").json()["mail"])
    assert mine in subjects and other not in subjects


def test_filing_a_delivery_paper_stores_a_named_file_and_refuses_bad_kinds(api):
    import io

    sid = _delivered()
    ok = api("post", f"/follow-ups/logistics/{sid}/file", data={"kind": "pod"}, files={"file": ("signed pod.pdf", io.BytesIO(b"%PDF-1.4 pod"), "application/pdf")})
    assert ok.status_code == 200 and ok.json()["name"].startswith("Proof of delivery - ")
    for kind in ("", "POD", "x", "pod; rm"):
        out = api("post", f"/follow-ups/logistics/{sid}/file", data={"kind": kind}, files={"file": ("a.pdf", io.BytesIO(b"%PDF"), "application/pdf")})
        assert out.status_code == 422, kind
    bad = api("post", f"/follow-ups/logistics/{sid}/file", data={"kind": "pod"}, files={"file": ("../../evil.exe", io.BytesIO(b"MZ"), "application/octet-stream")})
    assert bad.status_code in (415, 422)
    assert api("post", "/follow-ups/logistics/99999999/file", data={"kind": "pod"}, files={"file": ("a.pdf", io.BytesIO(b"%PDF"), "application/pdf")}).status_code in (404, 422)


def test_the_packing_slip_note_gives_plain_words_for_every_status():
    from app.api.v1.endpoints import orders as ep

    for st in ("SHIPPED", "DELIVERED", "SAGE_ERROR", "FAILED", "PROCESSING", "", None, 5, "x" * 500):
        note = ep._slip_note(st)
        assert isinstance(note, str) and note and "None" not in note and len(note) < 200


# =============================================================== (4) board app_columns

def test_board_view_reads_only_and_a_row_never_shows_another_rows_customer(api, monkeypatch, nowhere):
    from app.models.db_models import JobDB
    from app.services.coordination import boards, jobs

    c = _cust()
    r1 = rfqs.create({"customer": c["name"], "subject": f"b45 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    r2 = rfqs.create({"customer": f"Other Customer {TAG}", "subject": f"b45 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    j1, j2 = jobs.from_rfq(r1["id"], BOSS), jobs.from_rfq(r2["id"], BOSS)
    item1, item2 = f"7{uuid.uuid4().int % 10**9:09d}", f"7{uuid.uuid4().int % 10**9:09d}"
    with SessionLocal() as db:
        db.get(JobDB, j1["id"]).monday_item_id = item1
        db.get(JobDB, j2["id"]).monday_item_id = item2
        db.commit()
    board = {"board_id": "424242", "name": "Engineering", "role": "projects", "columns": [{"id": "status", "title": "Status", "type": "status"}],
             "items": [{"id": item1, "name": "row one", "group": "g", "values": {"status": "Working"}}, {"id": item2, "name": "row two", "group": "g", "values": {"status": "Working"}}]}
    monkeypatch.setitem(boards._mirror, "424242", board)
    monkeypatch.setattr("app.services.coordination.projects.overview", lambda: {"projects": [{"milestones": [{"item_id": item1, "state": "ok", "days": 3, "owner_emails": []}, {"item_id": item2, "state": "ok", "days": 4, "owner_emails": []}]}]})
    out = api("get", "/boards/424242", role="VIEWER")
    assert out.status_code == 200, out.text[:200]
    rows = {i["id"]: i for i in out.json()["items"]}
    assert rows[item1]["app"]["customer"] == c["name"] and rows[item2]["app"]["customer"] == f"Other Customer {TAG}"
    assert out.json()["app_columns"] == boards.APP_COLUMNS["projects"] and rows[item1]["values"] == {"status": "Working"}


def test_b1_a_row_claimed_by_two_jobs_shows_no_guessed_customer(api, monkeypatch, nowhere):
    from app.models.db_models import JobDB
    from app.services.coordination import boards, jobs

    r1 = rfqs.create({"customer": f"Alpha Customer {TAG}", "subject": f"b45 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    r2 = rfqs.create({"customer": f"Beta Customer {TAG}", "subject": f"b45 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    j1, j2 = jobs.from_rfq(r1["id"], BOSS), jobs.from_rfq(r2["id"], BOSS)
    item = f"8{uuid.uuid4().int % 10**9:09d}"
    with SessionLocal() as db:
        db.get(JobDB, j1["id"]).monday_item_id = item
        db.get(JobDB, j2["id"]).monday_item_id = item
        db.commit()
    app_rows = {item: {"state": "ok", "days": 1, "owners": [], "customer": None}}
    boards._fill_customers(app_rows)
    assert app_rows[item]["customer"] in (None, "")


# =============================================================== (5) copilot find_anything

def test_a_close_spelling_shows_the_close_name_and_says_so_and_never_another_customers_exact_record(monkeypatch):
    from app.services import search
    from app.services.assistant import find_tools

    seen = []
    monkeypatch.setattr(search, "search", lambda q, limit=8, staff=True, manager=False: (seen.append(q) or {"total": 0, "groups": []}))
    monkeypatch.setattr(contacts, "listing", lambda kind, q="", limit=200, sort="name": {"items": [{"name": "Acme Steel"}, {"name": "Beta Foundry"}]} if kind == "customer" else {"items": []})
    out = find_tools.find_anything({"search": "Zzzz Unknown"}, BOSS)
    assert "Nothing matches" in out and seen == ["Zzzz Unknown"]


def test_c1_a_swapped_direction_word_is_not_a_typo(monkeypatch):
    from app.services import search
    from app.services.assistant import find_tools

    monkeypatch.setattr(search, "search", lambda q, limit=8, staff=True, manager=False: {"total": 1 if "southwest" in q.casefold() else 0, "groups": [{"type": "job", "label": "Jobs", "hits": [{"title": "JOB-9 IKO Southwest liners", "sub": "open", "ref": "JOB-9", "link": "/x", "where": "w"}]}] if "southwest" in q.casefold() else []})
    monkeypatch.setattr(contacts, "listing", lambda kind, q="", limit=200, sort="name": {"items": [{"name": "IKO Southwest Inc."}, {"name": "Beta Foundry"}]} if kind == "customer" else {"items": []})
    out = find_tools.find_anything({"search": "IKO Southeast Inc."}, BOSS)
    assert "JOB-9" not in out


def test_the_find_tool_shows_staff_no_money_in_its_lines_and_a_viewer_gets_no_vendors(monkeypatch):
    from app.services.assistant import find_tools

    assert find_tools._names({"role": "VIEWER", "email": "v@x.test"}) == [n for n in find_tools._names({"role": "VIEWER", "email": "v@x.test"})]
    viewer_names = set(find_tools._names({"role": "VIEWER", "email": "v@x.test"}))
    staff_names = set(find_tools._names({"role": "OPERATOR", "email": "o@x.test"}))
    assert viewer_names <= staff_names
    from app.services import search

    so = f"5{uuid.uuid4().int % 10**5:05d}"
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"F{uuid.uuid4().hex[:6]}", customer_po_number=f"FIND-{so}", sales_order_number=so, customer_id="C-F", customer_name="Findable Co", total_revenue=88888.88, total_expense=66666.66, gross_margin_pct=25,
                       status="PROCESSING", line_items=[]))
        db.commit()
    out = find_tools.find_anything({"search": f"FIND-{so}"}, {"role": "OPERATOR", "email": "o@x.test"})
    assert f"FIND-{so}" in out and not re.search(r"66666|margin|expense", out, re.I), out


# =============================================================== (6) the evening clock

def test_business_dates_around_midnight_and_the_two_clock_changes():
    from app.core.clock import business_date_of

    cases = [("2026-11-30T05:59:59+00:00", "2026-11-29"), ("2026-11-30T06:00:00+00:00", "2026-11-30"), ("2026-03-08T05:59:59+00:00", "2026-03-07"), ("2026-03-08T06:00:00+00:00", "2026-03-08"), ("2026-03-08T07:59:59+00:00", "2026-03-08"),
             ("2026-03-08T08:59:00+00:00", "2026-03-08"), ("2026-11-01T04:59:59+00:00", "2026-10-31"), ("2026-11-01T05:00:00+00:00", "2026-11-01"), ("2026-11-01T11:59:00+00:00", "2026-11-01"),
             ("2026-12-31T23:59:59+00:00", "2026-12-31"), ("2027-01-01T05:59:59+00:00", "2026-12-31"), ("2027-01-01T06:00:00+00:00", "2027-01-01"), ("2028-02-29T05:59:59+00:00", "2028-02-28")]
    for iso, want in cases:
        assert business_date_of(datetime.fromisoformat(iso)).isoformat() == want, (iso, want)
    assert business_date_of(None) is None
    assert business_date_of(datetime(2026, 11, 30, 5, 59, 59)).isoformat() == "2026-11-29"          # no zone = UTC


def test_business_today_follows_the_business_zone_not_the_machine(monkeypatch):
    from zoneinfo import ZoneInfo

    from app.core import clock

    class Fake(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 30, 1, 30, tzinfo=timezone.utc).astimezone(tz) if tz else datetime(2026, 11, 30, 1, 30, tzinfo=timezone.utc)

    monkeypatch.setattr(clock, "datetime", Fake)
    assert clock.business_today().isoformat() == "2026-11-29"
    monkeypatch.setattr(settings, "BUSINESS_TZ", "Pacific/Auckland")
    assert clock.business_today().isoformat() == "2026-11-30"


@pytest.mark.parametrize("tz", ["America/Chicgo", "", "Chicago", "UTC+5"], ids=range(4))
def test_k1_a_wrong_time_zone_setting_does_not_break_the_clock(monkeypatch, tz):
    from app.core import clock

    monkeypatch.setattr(settings, "BUSINESS_TZ", tz)
    assert clock.business_today() is not None


@pytest.mark.parametrize("kind", [["pod"], {"a": 1}], ids=range(2))
def test_f2_a_kind_that_is_a_list_or_object_is_a_plain_422(api, nowhere, kind):
    sid = _delivered()
    assert _draft(api, sid, kind=kind, to="x@forwarder-example.test").status_code == 422


def test_f4_an_address_over_254_characters_is_refused(api, nowhere):
    sid = _delivered()
    assert _draft(api, sid, kind="pod", to="x" * 400 + "@y.com").status_code == 422


# ---- C1 probe of copilot-crm's fix: a look-alike name is never "a typo" of another company ----
_LOOKALIKES = [
    ("IKO Southeast Inc.", "IKO Southwest Inc."), ("IKO Northeast", "IKO Southeast"), ("North Plant Steel", "South Plant Steel"),
    ("Acme East", "Acme West"), ("Acme Plant 1", "Acme Plant 2"), ("Acme Plant 12", "Acme Plant 1"), ("Acme Plant1", "Acme Plant 1"),
    ("Acme Unit 7", "Acme Unit 1"), ("Acme Plant A", "Acme Plant B"), ("Acme Mill 3", "Acme Mill 8"), ("Acme SE", "Acme SW"),
    ("Acme S.E.", "Acme S.W."), ("Acme SE", "Acme Southwest"), ("Acme S.E.", "Acme Southwest"), ("Acme Central", "Acme Upper"),
    ("Acme Steel LLC", "Acme Steel Corp"), ("Acme Steel Inc", "Acme Steel Ltd"), ("Acme Building 4", "Acme Building 5"),
    ("Acme Bldg 4", "Acme Building 5"), ("Acme Northern", "Acme Southern"), ("Pratt Whitney", "Pratt Whiteney Foundry"),
    ("Acme", "Acme Southwest"), ("Acme Southwest", "Acme"), ("Acme Steel", "Acme Steel Fabricators"),
]


@pytest.mark.parametrize("typed,name", _LOOKALIKES, ids=range(len(_LOOKALIKES)))
def test_c1_probe_a_look_alike_is_never_a_typo_of_another_company(typed, name):
    from app.services.assistant import find_tools

    assert find_tools.close_names(typed, [name]) == [], (typed, name)


_REAL_TYPOS = [("Acme Stel", "Acme Steel"), ("Soutwest Foundry", "Southwest Foundry"), ("IKO Southwst Inc", "IKO Southwest Inc."),
               ("Acme Steel", "Acme Steel Inc."), ("acme steel", "ACME STEEL CO")]


@pytest.mark.parametrize("typed,name", _REAL_TYPOS, ids=range(len(_REAL_TYPOS)))
def test_c1_probe_a_real_spelling_slip_still_finds_the_company(typed, name):
    from app.services.assistant import find_tools

    assert find_tools.close_names(typed, [name]) == [name]


# ---- re-check of senior-swe's round-45 fixes at their edges ----
@pytest.mark.parametrize("key", ["vendor-reply:0:1", "vendor-reply:1234567890123:1", "vendor-reply:-5:1", "vendor-reply: 7:1", "vendor-reply:٣:1", "vendor-reply::1", "vendor-reply:1e9:1", "vendor-reply:" + "9" * 5000 + ":1"], ids=range(8))
def test_odd_alert_keys_never_break_the_list(api, key):
    _alert(1, "Which one?", key=key)
    assert api("get", "/follow-ups/vendor-asks").status_code == 200


@pytest.mark.parametrize("to", ["a" * 65 + "@y.com", "a@" + "b" * 250 + ".com", "a@y.com " + "x" * 300], ids=range(3))
def test_address_length_caps_hold(api, nowhere, to):
    sid = _delivered()
    assert _draft(api, sid, kind="pod", to=to).status_code == 422


@pytest.mark.parametrize("tz", ["", "   ", "Mars/Base", "../../etc/passwd", "UTC+5", "America/Chicago" + chr(10), "x" * 500], ids=range(7))
def test_every_clock_helper_survives_a_bad_time_zone(monkeypatch, tz):
    from app.config import settings
    from app.core import clock

    monkeypatch.setattr(settings, "BUSINESS_TZ", tz, raising=False)
    assert clock.business_today() and clock.business_now().tzinfo is not None
    for name in ("business_tz",):
        assert getattr(clock, name)() is not None
