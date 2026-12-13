"""Round 62 (adversary): re-check of the 60b fixes (manager-only from-rfq, owner notice, version, live statuses), the owner notice, /search sales_order (Sage invoices + open Sage SOs), time_saved per role.
Temp DB and fakes only; nothing is sent. Findings are inline pytest.xfail("ADV62-xx (severity) ...")."""
import json
import re
import uuid
from pathlib import Path

import pytest

from app.core.database import SessionLocal
from app.models.db_models import JobDB, NotificationDB, OrderDB, RfqDB, SageInvoiceDB, SageOpenOrderDB
from tests.test_adversary_round55 import CUSTOMER, api, client, nowhere, po_limit  # noqa: F401
from tests.test_adversary_round60 import _alert, _open, _rfq, _uniq
from tests.test_adversary_round60b import _job_count, _jobs_for, _preview, _set_rfq

SEARCH_CAP = 8


def _so():
    return f"{uuid.uuid4().int % 9000000 + 1000000}"


# ============================================================ (1) every from-rfq form, every role

FORMS = [("preview", {"confirm": False}), ("confirm", "CONFIRM"), ("nobody", None), ("empty", {}), ("string-true", {"confirm": "true"}), ("int-one", {"confirm": 1}), ("confirm-no-version", {"confirm": True})]


@pytest.mark.parametrize("role", ["OPERATOR", "VIEWER"])
def test_1_every_from_rfq_form_is_refused_for_operator_and_viewer_and_makes_nothing(api, role):
    r = _rfq(api, CUSTOMER, "b@a62-f.test")
    v = _preview(api, r["id"]).json()["version"]
    n0 = _job_count()
    ok = []
    for name, body in FORMS:
        body = {"confirm": True, "version": v} if body == "CONFIRM" else body
        resp = api("post", f"/jobs/from-rfq/{r['id']}", role=role, **({"json": body} if body is not None else {}))
        assert resp.status_code != 500, (name, resp.text[:100])
        if resp.status_code == 200:
            ok.append(name)
    assert _job_count() == n0 and _jobs_for(r["id"]) == []
    if ok:
        pytest.xfail(f"ADV62-1a (high) {role} got 200 on from-rfq forms {ok}")


@pytest.mark.parametrize("role", ["MANAGER", "ADMIN"])
def test_1_managers_and_admins_can_still_use_every_form(api, role):
    r = _rfq(api, CUSTOMER, "b@a62-m.test")
    assert _preview(api, r["id"], role).status_code == 200
    v = _preview(api, r["id"], role).json()["version"]
    assert api("post", f"/jobs/from-rfq/{r['id']}", role=role, json={"confirm": True, "version": v}).status_code == 200
    assert api("post", f"/jobs/from-rfq/{r['id']}", role=role).status_code == 200
    assert len(_jobs_for(r["id"])) == 1


def test_1_the_other_ways_to_make_a_job_are_also_manager_only(api):
    """Anything that creates a job from a request must not be a back door around the manager-only rule."""
    r = _rfq(api, CUSTOMER, "b@a62-bd.test")
    n0 = _job_count()
    tries = [("post", "/jobs", {"rfq_id": r["id"]}), ("post", "/jobs", {"customer": CUSTOMER, "title": "x", "rfq": r["number"]}), ("post", f"/rfqs/{r['id']}/job", None), ("post", f"/rfqs/{r['id']}/make-job", None)]
    opened = []
    for m, p, body in tries:
        resp = api(m, p, role="OPERATOR", **({"json": body} if body else {}))
        assert resp.status_code != 500, (p, resp.text[:100])
        if resp.status_code in (200, 201):
            opened.append(p)
    if _job_count() > n0:
        pytest.xfail(f"ADV62-1b (medium) an operator made a job from a request through {opened}")


def test_1_the_version_follows_contact_status_subject_and_customer(api):
    r = _rfq(api, CUSTOMER, "b@a62-v.test")
    seen = {_preview(api, r["id"]).json()["version"]}
    for kw in ({"contact_email": "c@a62-v.test"}, {"status": "LOST"}, {"subject": "new subject " + uuid.uuid4().hex[:4]}, {"customer": "Other " + uuid.uuid4().hex[:4]}):
        _set_rfq(r["id"], **kw)
        v = _preview(api, r["id"]).json()["version"]
        assert v not in seen, f"version did not change for {kw}"
        seen.add(v)


@pytest.mark.parametrize("status", ["SPAM", "CLOSED", "DECLINED", "CANCELLED", "JUNK", "NO BID", "NO_BID", "LOST", "lost", "Lost "])
def test_1_suggestions_never_come_from_a_dead_request(api, status):
    cust = _uniq("Dead") + " Co"
    old = _rfq(api, cust, "gone@a62-dead.test")
    _set_rfq(old["id"], status=status)
    from tests.test_adversary_round60 import _take

    j = _take(api, _rfq(api, cust)).json()
    if "a62-dead" in json.dumps(j):
        pytest.xfail(f"ADV62-1c (low) a {status!r} request's address is still offered: {json.dumps(j.get('address_suggestion'))[:120]}")


# ============================================================ (2) the owner notice

def _notes(key_like):
    with SessionLocal() as db:
        return [(n.dedup_key, n.title, n.body, n.recipients, n.link) for n in db.query(NotificationDB).filter(NotificationDB.dedup_key.like(key_like))]


def test_2_only_the_owner_is_told_and_nothing_of_the_customer_is_in_it(api):
    cust = "Hush Customer " + uuid.uuid4().hex[:5] + " Ltd"
    r = _rfq(api, cust, "secret.buyer@a62-hush.test")
    owner = api.email("OPERATOR")
    api("patch", f"/records/rfq/{r['id']}", role="MANAGER", json={"field": "owner_email", "text": owner})
    assert api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER").status_code == 200
    ns = _notes(f"job-from-request:{r['id']}%")
    assert len(ns) == 1, ns
    key, title, body, recips, link = ns[0]
    rec = [str(x).lower() for x in (recips or [])]
    assert rec in ([owner.lower()], []) or set(rec) == {owner.lower()}, recips
    text = f"{title} {body} {link}"
    if cust.split()[2] in text or "a62-hush" in text or "secret.buyer" in text:
        pytest.xfail("ADV62-2a (high) the owner notice names the customer or their address")
    assert link.startswith("/") and "//" not in link


def test_2_it_is_sent_once_not_per_confirm_and_never_to_the_maker_or_when_unowned(api):
    r = _rfq(api, CUSTOMER, "b@a62-once.test")
    api("patch", f"/records/rfq/{r['id']}", role="MANAGER", json={"field": "owner_email", "text": api.email("OPERATOR")})
    api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER")
    for _ in range(3):
        api("post", f"/jobs/from-rfq/{r['id']}", role="ADMIN")
    assert len(_notes(f"job-from-request:{r['id']}%")) == 1
    own = _rfq(api, CUSTOMER, "b@a62-own.test")
    api("patch", f"/records/rfq/{own['id']}", role="MANAGER", json={"field": "owner_email", "text": api.email("MANAGER")})
    api("post", f"/jobs/from-rfq/{own['id']}", role="MANAGER")
    assert _notes(f"job-from-request:{own['id']}%") == []
    free = _rfq(api, CUSTOMER, "b@a62-free.test")
    api("post", f"/jobs/from-rfq/{free['id']}", role="MANAGER")
    assert _notes(f"job-from-request:{free['id']}%") == []


def test_2_the_owners_alerts_stay_open_and_a_bad_owner_value_never_blocks_the_job(api):
    r = _rfq(api, CUSTOMER, "b@a62-bad.test")
    api("patch", f"/records/rfq/{r['id']}", role="MANAGER", json={"field": "owner_email", "text": api.email("OPERATOR")})
    a = _alert(f"rfq-new:{r['id']}:x")
    assert api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER").status_code == 200
    assert _open(a)
    for junk in ("not-an-email", "a@b.test, c@d.test", "x@y.test\nBcc: evil@z.test", "Dana <d@a62.test>"):
        q = _rfq(api, CUSTOMER, "b@a62-bad2.test")
        _set_rfq(q["id"], owner_email=junk)
        resp = api("post", f"/jobs/from-rfq/{q['id']}", role="MANAGER")
        assert resp.status_code == 200, (junk, resp.text[:120])
        # the owner box cannot hold these through the API (400); only a hand-edited database row could, so only "the job is still made" is asserted


def test_2_another_user_does_not_see_the_owners_notice_in_their_alerts(api):
    r = _rfq(api, CUSTOMER, "b@a62-vis.test")
    api("patch", f"/records/rfq/{r['id']}", role="MANAGER", json={"field": "owner_email", "text": api.email("OPERATOR")})
    api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER")
    for role in ("VIEWER",):
        for p in ("/my-day", "/notifications", "/me/counts"):
            resp = api("get", p, role=role)
            if resp.status_code == 200 and f"RFQ-" in resp.text and "from your request" in resp.text:
                pytest.xfail(f"ADV62-2b (medium) the owner-only notice shows on {p} for {role}")


# ============================================================ (3) /search sales_order

def _invoice(so, customer, total="12345.67", due="9876.54", number=None):
    with SessionLocal() as db:
        db.add(SageInvoiceDB(invoice_number=number or f"INV-{uuid.uuid4().hex[:8]}", customer_name=customer, invoice_date="2026-11-01", sales_order=so, total=total, amount_due=due))
        db.commit()


def _open_so(number, party, amount="23456.78", open_amount="11111.11", kind="SO"):
    with SessionLocal() as db:
        db.add(SageOpenOrderDB(kind=kind, number=number, party_name=party, order_date="2026-11-01", amount=amount, open_amount=open_amount))
        db.commit()


def _search(api, q, role):
    r = api("get", "/search", role=role, params={"q": q})
    assert r.status_code in (200, 400, 422), (q, role, r.status_code, r.text[:100])
    return r


def _so_hits(r):
    return [h for g in (r.json().get("groups") or []) if g["type"] == "sales_order" for h in g["hits"]] if r.status_code == 200 else []


def test_3_invoice_and_open_so_matches_staff_only_whole_and_part_and_all_forms_no_money(api):
    n1, n2 = _so(), _so()
    _invoice(n1, "Invoice Cust " + uuid.uuid4().hex[:4])
    _open_so(f"SO-{n2}", "OpenSO Cust " + uuid.uuid4().hex[:4])
    for q in (n1, n1[:5], f"SO-{n1}", f"SO {n1}", f"so#{n1}", f"SO:{n1}"):
        for role in ("OPERATOR", "MANAGER", "ADMIN"):
            hits = _so_hits(_search(api, q, role))
            assert any(n1 in h["title"] or n1 == h["ref"] for h in hits), (q, role, hits)
    for q in (n2, n2[:5], f"SO-{n2}", f"SO {n2}"):
        hits = _so_hits(_search(api, q, "OPERATOR"))
        if not any(n2 in h["title"] for h in hits):
            pytest.xfail(f"ADV62-3a (medium) open Sage SO {n2} not found by {q!r}")
    for role in ("OPERATOR", "MANAGER"):
        t = json.dumps(_search(api, n1, role).json().get("groups")) + json.dumps(_search(api, n2, role).json().get("groups"))
        if any(m in t for m in ("12345", "9876", "23456", "11111")):
            pytest.xfail(f"ADV62-3b (high) an amount from a Sage invoice or open SO shows in /search for {role}")


def test_3_viewers_see_nothing_of_it_not_even_by_probing(api):
    n1 = _so()
    _invoice(n1, "ViewerHidden Cust")
    _open_so(f"SO-{_so()}", "ViewerHidden2 Cust")
    for q in (n1, n1[:4], "ViewerHidden", "SO", "SO-"):
        r = _search(api, q, "VIEWER")
        t = r.text
        if r.status_code == 200 and (r.json().get("groups") or r.json().get("total")):
            pytest.xfail(f"ADV62-3c (high) a VIEWER can see or probe Sage invoice/open SO data with {q!r}")
    assert api("get", "/search", params={"q": n1}, role=None).status_code == 401


def test_3_one_or_two_characters_never_dump_every_order_and_the_group_is_capped(api):
    for i in range(14):
        _invoice(f"44{i:02d}{uuid.uuid4().int % 1000:03d}", f"Cap Cust {i}")
        _open_so(f"SO-55{i:02d}{uuid.uuid4().int % 1000:03d}", f"Cap Open {i}")
    for q in ("4", "44", "55", "SO", "SO-", "so#", "%", "_", "*", "1"):
        for role in ("OPERATOR", "MANAGER"):
            r = _search(api, q, role)
            hits = _so_hits(r)
            if len(hits) > SEARCH_CAP:
                pytest.xfail(f"ADV62-3d (medium) {q!r} returned {len(hits)} sales-order hits (cap is {SEARCH_CAP})")
            if q in ("4", "SO", "SO-", "so#", "%", "_", "*", "1") and r.status_code == 200 and hits:
                pytest.xfail(f"ADV62-3e (low) the query {q!r} (under 2 meaningful characters) matched {len(hits)} sales orders")
    r = api("get", "/search", role="OPERATOR", params={"q": "44", "limit": 25})
    assert len(_so_hits(r)) <= 25


@pytest.mark.parametrize("q", ["'", "\"", "%", "_", "\\", "' OR 1=1 --", "%' OR '1'='1", "<script>alert(1)</script>", "%00", "a" * 90, "SO\x00", "{{7*7}}", "; DROP TABLE sage_invoices;--", "*", "[", "(?i)", "SO-%", "SO-_", "SO-' OR '1'='1"])
def test_3_injection_strings_never_500_match_all_or_echo_unescaped(api, q):
    _invoice(_so(), "Inj Cust")
    for role in ("OPERATOR", "VIEWER"):
        r = api("get", "/search", role=role, params={"q": q})
        assert r.status_code in (200, 400, 422), (q, role, r.status_code, r.text[:120])
        if r.status_code == 200 and role == "OPERATOR" and q in ("SO-%", "SO-_", "SO-' OR '1'='1") and _so_hits(r):
            pytest.xfail(f"ADV62-3f (medium) {q!r} matches sales orders by wildcard/injection")


def test_3_dedupe_against_order_records_and_one_hit_per_number(api):
    n = _so()
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"O{uuid.uuid4().hex[:8]}", customer_po_number="P-" + n, sales_order_number=n, customer_id="C1", customer_name="Dupe Cust", total_revenue=5000, total_expense=3000, gross_margin_pct=40, status="PROCESSING", line_items=[]))
        db.commit()
    _invoice(n, "Dupe Cust")
    _open_so(n, "Dupe Cust")
    r = _search(api, n, "OPERATOR")
    groups = {g["type"]: g for g in r.json()["groups"]}
    assert any(n == h["ref"] for h in groups["order"]["hits"])
    if any(n == h["ref"] for h in groups.get("sales_order", {}).get("hits", [])):
        pytest.xfail("ADV62-3g (low) the same sales order shows in both the Orders and the Sales orders groups")
    m = _so()
    _invoice(m, "Twice Cust")
    _invoice(m, "Twice Cust")
    _open_so(m, "Twice Cust")
    refs = [h["ref"] for h in _so_hits(_search(api, m, "OPERATOR"))]
    assert refs.count(m) <= 1, refs


def test_3_another_customers_invoice_does_not_come_back_under_a_different_customers_search_term(api):
    a, b = "AlphaCust " + uuid.uuid4().hex[:4], "BetaCust " + uuid.uuid4().hex[:4]
    na, nb = _so(), _so()
    _invoice(na, a)
    _invoice(nb, b)
    hits = _so_hits(_search(api, na, "OPERATOR"))
    assert not any(b in h["title"] or nb in h["ref"] for h in hits)
    hits2 = _so_hits(_search(api, a, "OPERATOR"))
    assert not any(nb == h["ref"] for h in hits2)


def test_3_every_link_resolves_to_a_page_that_shows_that_sales_order(api):
    n_inv, n_open = _so(), _so()
    _invoice(n_inv, "Link Cust Inv")
    _open_so(f"SO-{n_open}", "Link Cust Open")
    jr = api("post", "/rfqs", json={"customer": "Link Cust Job", "subject": "x"}).json()
    ref = api("post", f"/jobs/from-rfq/{jr['id']}", role="MANAGER").json()["ref"]
    n_job = _so()
    with SessionLocal() as db:
        db.query(JobDB).filter(JobDB.ref == ref).update({"sales_order_number": n_job})
        db.commit()
    bad = []
    for n in (n_inv, n_open, n_job):
        hits = [h for h in _so_hits(_search(api, n, "OPERATOR")) if n in h["title"]]
        assert hits, n
        link = hits[0]["link"]
        assert link.startswith("/") and "//" not in link and " " not in link, link
        if link.startswith("/jobs/"):
            if api("get", link, role="OPERATOR").status_code != 200:
                bad.append((n, link, "job missing"))
        elif link.startswith("/orders?order="):
            num = link.split("=", 1)[1]
            if api("get", f"/orders/{num}", role="OPERATOR").status_code != 200:
                bad.append((n, link, "order record missing"))
        elif link.startswith("/orders?kind=so&ref="):
            num = link.split("ref=", 1)[1]
            rows = api("get", "/book", role="OPERATOR", params={"area": "orders", "kind": "so", "q": num})
            body = rows.json() if rows.status_code == 200 else {}
            if not any(str(x.get("ref")) in (num, num.removeprefix("SO-")) for x in body.get("rows", [])):
                bad.append((n, link, f"the page's data call /book?area=orders&kind=so&q={num} returns {body.get('count')} rows"))
    # does the page itself even read ref/kind? (static check of the frontend source)
    srcs = [p for p in Path("frontend/src/components/orders").glob("*.tsx")]            # the page and the component it mounts to open a linked record (linked-record.tsx reads kind and ref)
    reads_ref = any(re.search(r"useQueryStates?\(\s*'(ref|kind)'|useQueryStates\(\{[^}]*\b(ref|kind)\b", p.read_text(encoding="utf-8")) for p in srcs)
    if bad or not reads_ref:
        pytest.xfail(f"ADV62-3h (medium) /orders?kind=so&ref=N does not lead to that sales order: {bad[:3]}; the orders page reads a 'ref'/'kind' query param: {bool(reads_ref)} "
                     "(it reads only q, view, vendor, page and 'order'), so the link opens the generic Orders list and the Sage-only SO is not on it")


# ============================================================ (4) time_saved per role

@pytest.mark.parametrize("role", ["ADMIN", "MANAGER", "OPERATOR", "VIEWER"])
def test_4_time_saved_text_is_null_when_nothing_is_prepared_and_never_leaks_minutes_to_non_managers(api, role):
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"A62 {uuid.uuid4().hex[:5]}", "items": [{"description": "hose", "quantity": 1}]}).json()
    ref = api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()["ref"]
    j = api("get", f"/jobs/{ref}", role=role).json()
    ts = j.get("time_saved")
    if role in ("OPERATOR", "VIEWER"):
        assert not ts, (role, ts)
        return
    assert ts is None or isinstance(ts, dict)
    if isinstance(ts, dict):
        if ts.get("steps_prepared") == 0 and ts.get("text") not in (None, ""):
            pytest.xfail(f"ADV62-4a (low) {role}: time_saved text is {ts.get('text')!r} with nothing prepared")
        assert "minute" not in json.dumps(ts).lower() or ts.get("steps_prepared"), ts
    for p in ("/my-day", "/jobs"):
        r = api("get", p, role=role)
        if r.status_code == 200 and role in ("OPERATOR", "VIEWER"):
            assert "minutes" not in json.dumps((r.json() or {}).get("time_saved") or {}).lower()
    for p in ("/my-day",):
        r = api("get", p, role=role)
        if r.status_code == 200 and isinstance(r.json().get("time_saved"), dict):
            t = r.json()["time_saved"]
            if t.get("steps_prepared") in (0, None) and t.get("text") not in (None, ""):
                pytest.xfail(f"ADV62-4b (low) {role}: the Today time_saved text is {t.get('text')!r} with nothing prepared")
