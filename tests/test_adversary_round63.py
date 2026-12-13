"""Round 63 (adversary): GET /book with kind + exact `ref`, sage_only sales orders, draft POs. Roles/money, odd refs (match-all risk), old behaviour, id-vs-number collisions, links open the RIGHT record.
Temp DB and fakes only. Findings are inline pytest.xfail("ADV63-xx (severity) ...")."""
import json
import re
import uuid
from datetime import date
from urllib.parse import parse_qs, urlparse

import pytest

from app.core.database import SessionLocal
from app.models.db_models import OrderDB, PurchaseOrderDB, SageInvoiceDB, SageOpenOrderDB
from tests.test_adversary_round55 import CUSTOMER, api, client, nowhere, po_limit  # noqa: F401
from tests.test_po_one_click import _draft_po

COSTS = ["2731.19", "2,731.19", "5462.38", "5,462.38"]


def _book(api, role="MANAGER", **params):
    params.setdefault("area", "orders")
    return api("get", "/book", role=role, params=params)


def _rows(r):
    return r.json().get("rows", []) if r.status_code == 200 else []


def _so():
    return f"{uuid.uuid4().int % 9000000 + 1000000}"


def _order(so, customer, revenue=7654.32):
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"O{uuid.uuid4().hex[:8]}", customer_po_number=f"CP-{so}", sales_order_number=so, customer_id="C1", customer_name=customer, total_revenue=revenue, total_expense=3000, gross_margin_pct=40,
                       status="PROCESSING", line_items=[]))
        db.commit()


def _sage(so, customer, total=1270.55, open_order=False):
    with SessionLocal() as db:
        if open_order:
            db.add(SageOpenOrderDB(kind="SO", number=so, party_name=customer, order_date=date.today().isoformat(), amount=total, open_amount=total))
        else:
            db.add(SageInvoiceDB(invoice_number=f"INV-{uuid.uuid4().hex[:8]}", customer_name=customer, invoice_date=date.today().isoformat(), sales_order=so, total=total, amount_due=total))
        db.commit()


def _ident(row):
    return {k: str((v or {}).get("value") or "") for k, v in (row.get("cells") or {}).items()}


# ============================================================ (1) roles and money

def test_1_viewers_and_anonymous_get_nothing_from_book_with_any_kind_or_ref(api):
    so = _so()
    _sage(so, "ViewerBook Cust")
    for kind in ("so", "rfq", "po", "all"):
        for ref in (so, "1", "SO-", ""):
            assert _book(api, "VIEWER", kind=kind, ref=ref).status_code == 403, (kind, ref)
            assert _book(api, None, kind=kind, ref=ref).status_code == 401


def test_1_operators_see_no_money_on_sage_only_rows_and_the_row_carries_no_amounts(api):
    so, so2 = _so(), _so()
    _sage(so, "Sage Op Cust", 1270.55)
    _sage(so2, "Sage Open Cust", 8888.77, open_order=True)
    for n in (so, so2):
        for params in ({"kind": "so", "ref": n}, {"kind": "so", "ref": f"SO-{n}"}, {"kind": "so", "q": n}, {"kind": "all", "ref": n}, {"kind": "so"}):
            rows = [x for x in _rows(_book(api, "OPERATOR", **params)) if x.get("sage_only")]
            blob = json.dumps(rows)
            if any(m in blob for m in ("1270", "8888", "1,270", "8,888")):
                pytest.xfail(f"ADV63-1a (high) an operator sees a Sage amount on a sage_only row with {params}")
            for x in rows:
                assert (x["cells"]["total_revenue"]["value"] in ("", None)), x["cells"]["total_revenue"]
                assert "None" not in x["cells"]["total_revenue"]["text"]
    mgr = [x for x in _rows(_book(api, "MANAGER", kind="so", ref=so))]
    assert mgr and mgr[0]["cells"]["total_revenue"]["value"] not in ("", None)


def test_1_operators_see_no_revenue_on_ordinary_order_rows_either_when_orders_hides_it(api):
    so = _so()
    _order(so, "Revenue Cust " + uuid.uuid4().hex[:4], 7654.32)
    plain = api("get", f"/orders/{so}", role="OPERATOR")
    orders_shows = plain.status_code == 200 and "7654" in plain.text
    rows = _rows(_book(api, "OPERATOR", kind="so", ref=so))
    assert rows, "the order is not found by exact ref"
    if "7654" in json.dumps(rows) and not orders_shows:
        pytest.xfail("ADV63-1b (high) /book shows an operator the order's total revenue although /orders/{so} hides it")


def test_1_draft_po_rows_carry_no_price_for_anyone_and_the_vendor_only_for_staff(api, po_limit):
    vendor = f"Drafty {uuid.uuid4().hex[:5]} Ltd"
    ref, pid = _draft_po(api, vendor=vendor, cost="2731.19")
    for role in ("OPERATOR", "MANAGER"):
        for params in ({"kind": "po", "ref": f"draft-{pid}"}, {"kind": "po", "q": vendor}, {"kind": "all", "ref": f"draft-{pid}"}):
            r = _book(api, role, **params)
            assert r.status_code == 200, (role, params, r.text[:100])
            blob = json.dumps(r.json())
            if any(c in blob for c in COSTS):
                pytest.xfail(f"ADV63-1c (high) a draft PO row shows its price to {role} ({params})")
    rows = _rows(_book(api, "OPERATOR", kind="po", ref=f"draft-{pid}"))          # a draft opens by draft-<id> (a bare id is only ever a numbered PO's record)
    assert len(rows) == 1 and rows[0]["ref"] == f"draft-{pid}", rows          # row refs are unique and explicit: draft-<id>
    assert _book(api, "VIEWER", kind="po", ref=f"draft-{pid}").status_code == 403


# ============================================================ (2) odd refs

def _matches(row, ref):
    want = ref.casefold().removeprefix("so-")
    return str(row["ref"]).casefold().removeprefix("so-") == want or _ident(row).get("po_number", "").casefold() == want


ODD = ["'", "' OR 1=1 --", "%", "_", "*", "SO-", "so-", "SO-SO-1", " ", "1", "12", "\x00", "../etc", "١٢٣", "ＳＯ-１２３", "\\", "<script>", "{{7*7}}", "SO- ", "-", "so", "SO"]


@pytest.mark.parametrize("ref", ODD)
@pytest.mark.parametrize("kind", ["so", "rfq", "po", "all"])
def test_2_an_odd_ref_never_500s_never_dumps_and_only_returns_rows_whose_own_ref_is_that_ref(api, kind, ref):
    n = _so()
    _order(n, "Dump Cust " + uuid.uuid4().hex[:4])
    _sage(_so(), "Dump Sage Cust")
    api("post", "/rfqs", json={"customer": "Dump RFQ Cust", "subject": "dump"})
    r = _book(api, "OPERATOR", kind=kind, ref=ref)
    assert r.status_code in (200, 400, 422), (kind, ref, r.status_code, r.text[:120])
    if r.status_code != 200 or not ref.strip():
        return
    rows = _rows(r)
    bad = [x["ref"] for x in rows if not _matches(x, ref)]
    if bad or len(rows) > 5:
        pytest.xfail(f"ADV63-2a (high) kind={kind} ref={ref!r} returned {len(rows)} rows, {len(bad)} that are not that ref (match-all)")


def test_2_a_bare_so_prefix_does_not_match_everything(api):
    """'SO-' strips to '' and every row without a po_number cell has an empty po_number value; check the dump directly, with money in the data."""
    n = _so()
    _order(n, "Prefix Cust", 7654.32)
    _sage(_so(), "Prefix Sage Cust", 1270.55)
    api("post", "/rfqs", json={"customer": "Prefix RFQ Cust", "subject": "prefix"})
    for role in ("OPERATOR", "MANAGER"):
        for ref in ("SO-", "so-", "So-"):
            rows = _rows(_book(api, role, kind="so", ref=ref))
            if rows:
                blob = json.dumps(rows)
                pytest.xfail(f"ADV63-2b (high) {role}: kind=so ref={ref!r} returns {len(rows)} sales orders (everything){' including the 7654 revenue' if '7654' in blob else ''}")


def test_2_the_exact_ref_does_not_match_a_part_of_a_number_or_the_wrong_kind(api, po_limit):
    so = _so()
    _order(so, "Exact Cust")
    for part in (so[:-1], so[1:], so[2:5], so + "0", "0" + so, f"SO-{so[:-1]}"):
        assert [x for x in _rows(_book(api, "MANAGER", kind="so", ref=part)) if not _matches(x, part)] == [], part
        assert _rows(_book(api, "MANAGER", kind="so", ref=part)) == [], part
    assert [x["ref"] for x in _rows(_book(api, "MANAGER", kind="so", ref=so))] == [so]
    assert [x["ref"] for x in _rows(_book(api, "MANAGER", kind="so", ref=f"SO-{so}"))] == [so]
    ref, pid = _draft_po(api, vendor=f"Kind {uuid.uuid4().hex[:4]} Ltd")
    assert _rows(_book(api, "MANAGER", kind="so", ref=str(pid))) == [] or all(x["kind"] == "so" for x in _rows(_book(api, "MANAGER", kind="so", ref=str(pid))))
    assert all(x["kind"] == "po" for x in _rows(_book(api, "MANAGER", kind="po", ref=str(pid))))
    rfq_no = api("post", "/rfqs", json={"customer": "Kind RFQ Cust", "subject": "k"}).json()["number"]
    assert _rows(_book(api, "MANAGER", kind="po", ref=rfq_no)) == [] and _rows(_book(api, "MANAGER", kind="so", ref=rfq_no)) == []
    assert [x["ref"] for x in _rows(_book(api, "MANAGER", kind="rfq", ref=rfq_no))] == [rfq_no]


def test_2_a_ref_over_the_cap_is_refused_not_truncated_into_a_match(api):
    so = _so()
    _order(so, "Long Cust")
    r = _book(api, "OPERATOR", kind="so", ref=so + "x" * 200)
    assert r.status_code in (400, 422), r.status_code
    r2 = _book(api, "OPERATOR", kind="so", ref=so + " " * 90 + "zz")
    assert r2.status_code in (200, 400, 422)
    if r2.status_code == 200 and _rows(r2):
        pytest.xfail("ADV63-2c (low) a ref with padding whitespace and trailing junk still matches (whitespace is collapsed, the junk was cut at 100 chars?)")


def test_2_another_customers_records_are_never_mixed_into_one_exact_lookup(api):
    a, b = "MixA " + uuid.uuid4().hex[:4], "MixB " + uuid.uuid4().hex[:4]
    na, nb = _so(), _so()
    _order(na, a)
    _sage(nb, b)
    for ref, who, other in ((na, a, b), (nb, b, a)):
        rows = _rows(_book(api, "OPERATOR", kind="all", ref=ref))
        assert len(rows) == 1 and who in json.dumps(rows) and other not in json.dumps(rows), rows


# ============================================================ (3) old behaviour

def test_3_no_ref_behaves_as_before_q_partial_limit_sort_status(api):
    base = "OldBook " + uuid.uuid4().hex[:4]
    for i in range(5):
        _order(_so(), f"{base} {i}")
    all_rows = _rows(_book(api, "MANAGER", kind="so", q=base))
    assert len(all_rows) == 5
    assert len(_rows(_book(api, "MANAGER", kind="so", q=base, limit=2))) == 2
    assert len(_rows(_book(api, "MANAGER", kind="so", q=base.lower()[:8]))) >= 5
    assert _rows(_book(api, "MANAGER", kind="so", q="no-such-" + uuid.uuid4().hex)) == []
    srt = _rows(_book(api, "MANAGER", kind="so", q=base, sort="customer_name", desc=True))
    names = [_ident(x)["customer_name"] for x in srt]
    assert names == sorted(names, reverse=True)
    assert _book(api, "MANAGER", kind="so", q=base, sort="nonsense").status_code == 400
    assert _book(api, "MANAGER", kind="so", q=base, limit=0).status_code == 422 and _book(api, "MANAGER", kind="so", q=base, limit=501).status_code == 422


@pytest.mark.parametrize("kind", ["product", "shipment", "invoice", "job", "", "ALL", "so ", "so;", "x" * 9, "%", "null", "rfq,so"])
@pytest.mark.parametrize("area", ["orders", "jobs", "nope", ""])
def test_3_unknown_kinds_and_areas_are_a_clean_error_never_500(api, kind, area):
    for ref in ("", "5", "SO-"):
        r = api("get", "/book", role="OPERATOR", params={"area": area, "kind": kind, "ref": ref})
        assert r.status_code in (200, 400, 422), (area, kind, ref, r.status_code, r.text[:100])


def test_3_area_jobs_with_a_ref_is_exact_and_never_dumps(api):
    ref = api("post", f"/jobs/from-rfq/{api('post', '/rfqs', json={'customer': CUSTOMER, 'subject': 'jb'}).json()['id']}", role="MANAGER").json()["ref"]
    rows = _rows(_book(api, "OPERATOR", area="jobs", ref=ref))
    assert [x["ref"] for x in rows] == [ref]
    for odd in ("SO-", "so-", "%", "'", "1"):
        rr = _rows(_book(api, "OPERATOR", area="jobs", ref=odd))
        if len(rr) > 3:
            pytest.xfail(f"ADV63-3a (high) area=jobs ref={odd!r} returned {len(rr)} jobs")


# ============================================================ (4) draft POs, ids and numbers

def _set_po_number(pid, number):
    with SessionLocal() as db:
        db.get(PurchaseOrderDB, pid).po_number = number
        db.commit()


def test_4_a_draft_po_id_that_equals_another_pos_number_is_not_ambiguous(api, po_limit):
    v1, v2 = f"IdA {uuid.uuid4().hex[:4]} Ltd", f"NumB {uuid.uuid4().hex[:4]} Ltd"
    _, draft = _draft_po(api, vendor=v1)
    _, other = _draft_po(api, vendor=v2)
    _set_po_number(other, str(draft))                                          # PO number "N" on row `other`, while row `draft` has id N and no number yet
    rows = _rows(_book(api, "MANAGER", kind="po", ref=str(draft)))
    refs = sorted(x["ref"] for x in rows)
    vend = sorted(_ident(x).get("vendor", "") for x in rows)
    if len(rows) != 1:
        pytest.xfail(f"ADV63-4a (medium) ref={draft} means both draft PO id {draft} and PO number {draft} on id {other}: {len(rows)} rows come back ({refs}, {vend}); the link /orders?kind=po&ref={draft} cannot say which")
    # determinism: same answer twice
    assert sorted(x["ref"] for x in _rows(_book(api, "MANAGER", kind="po", ref=str(draft)))) == refs
    # each link form finds its own record: by id (draft) and by PO number (other)
    assert any(x["ref"] in (f"id-{other}", f"draft-{draft}", str(other), str(draft)) for x in rows)


def test_4_cancelled_and_other_vendors_drafts_are_found_only_by_their_own_id_or_matching_q(api, po_limit):
    v_ok, v_other = f"Keep {uuid.uuid4().hex[:4]} Ltd", f"Gone {uuid.uuid4().hex[:4]} Ltd"
    _, keep = _draft_po(api, vendor=v_ok)
    _, gone = _draft_po(api, vendor=v_other)
    cx = api("post", f"/purchase-orders/{gone}/cancel", role="MANAGER", json={"reason": "adversary: cancel this draft to test how it shows in the book"})
    assert cx.status_code == 200, cx.text[:200]          # a real cancel (the call needs a reason); otherwise this test would not test a cancelled draft
    by_q = _rows(_book(api, "MANAGER", kind="po", q=v_ok))
    assert [x["ref"] for x in by_q] == [f"draft-{keep}"], by_q
    assert all(v_other not in json.dumps(x) for x in by_q)
    gone_rows = _rows(_book(api, "MANAGER", kind="po", ref=f"draft-{gone}"))
    if gone_rows and "cancel" not in json.dumps(gone_rows).lower():
        pytest.xfail(f"ADV63-4b (low) a CANCELLED draft PO is listed by its id as a plain draft ({_ident(gone_rows[0]).get('status')!r})")
    q_other = _rows(_book(api, "MANAGER", kind="po", q=v_other))
    if q_other and all(_ident(x).get("status", "").upper() != "CANCELLED" for x in q_other):
        pytest.xfail("ADV63-4c (low) a cancelled draft PO appears in the PO list by vendor search without saying it is cancelled")


def test_4_a_draft_po_ref_that_is_not_a_draft_or_that_is_a_number_never_resolves_to_a_wrong_row(api, po_limit):
    _, pid = _draft_po(api, vendor=f"Wrong {uuid.uuid4().hex[:4]} Ltd")
    for ref in (str(pid + 100000), "0", "-1", f"{pid}.0", f" {pid} ".strip() + "x", f"PO-{pid}"):
        rows = _rows(_book(api, "MANAGER", kind="po", ref=ref))
        assert all(_matches(x, ref) for x in rows), (ref, [x["ref"] for x in rows])


# ============================================================ (5) every link form opens the RIGHT record

def _follow(api, link, role="MANAGER"):
    q = parse_qs(urlparse(link).query)
    return _rows(_book(api, role, kind=q["kind"][0], ref=q["ref"][0]))


def test_5_each_link_form_returns_exactly_its_own_record_not_another_with_the_same_number(api, po_limit):
    from app.services import search

    tag = uuid.uuid4().hex[:5]
    so_order, so_inv, so_open = _so(), _so(), _so()
    _order(so_order, f"LinkOrder {tag}")
    _sage(so_inv, f"LinkInv {tag}")
    _sage(f"SO-{so_open}", f"LinkOpen {tag}", open_order=True)
    ref, pid = _draft_po(api, vendor=f"LinkVend {tag} Ltd")
    rfq = api("post", "/rfqs", json={"customer": f"LinkRfq {tag}", "subject": "links"}).json()
    cases = [("so", so_order, f"LinkOrder {tag}"), ("so", so_inv, f"LinkInv {tag}"), ("so", so_open, f"LinkOpen {tag}"), ("po", f"draft-{pid}", f"LinkVend {tag}"), ("rfq", rfq["number"], f"LinkRfq {tag}")]
    wrong = []
    for kind, n, who in cases:
        link = f"/orders?kind={kind}&ref={n}"
        rows = _follow(api, link)
        if len(rows) != 1 or who not in json.dumps(rows):
            wrong.append((link, len(rows), [x["ref"] for x in rows][:3]))
        if kind == "so":
            link2 = f"/orders?kind=so&ref=SO-{n}"
            r2 = _follow(api, link2)
            if len(r2) != 1 or who not in json.dumps(r2):
                wrong.append((link2, len(r2)))
    # the links that search itself builds
    for q, who in ((so_inv, f"LinkInv {tag}"), (so_open, f"LinkOpen {tag}"), (rfq["number"], f"LinkRfq {tag}"), (f"LinkVend {tag}", f"LinkVend {tag}")):
        for g in search.search(q, 8, True, True)["groups"]:
            for h in g["hits"]:
                m = re.match(r"^/orders\?kind=(so|rfq|po)&ref=", h.get("link") or "")
                if m and who in json.dumps(h):
                    rows = _follow(api, h["link"])
                    if len(rows) != 1 or who not in json.dumps(rows):
                        wrong.append((h["link"], len(rows), "from search"))
    if wrong:
        pytest.xfail(f"ADV63-5a (high) links that do not open exactly their own record: {wrong[:4]}")


def test_5_the_order_link_and_the_job_link_forms_still_open_their_records(api):
    so = _so()
    _order(so, "OrderLink Cust")
    assert api("get", f"/orders/{so}", role="OPERATOR").status_code == 200
    rfq = api("post", "/rfqs", json={"customer": "JobLink Cust", "subject": "j"}).json()
    ref = api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()["ref"]
    assert api("get", f"/jobs/{ref}", role="OPERATOR").status_code == 200


def test_5_a_sage_only_so_that_later_becomes_an_order_resolves_to_the_order_once(api):
    so = _so()
    _sage(so, "Became Sage Cust")
    assert [x.get("sage_only") for x in _rows(_book(api, "MANAGER", kind="so", ref=so))] == [True]
    _order(so, "Became Order Cust")
    rows = _rows(_book(api, "MANAGER", kind="so", ref=so))
    if len(rows) != 1 or rows[0].get("sage_only") or "Became Order" not in json.dumps(rows):
        pytest.xfail(f"ADV63-5b (medium) once the order exists the link still gives {len(rows)} row(s), sage_only={[x.get('sage_only') for x in rows]}")
