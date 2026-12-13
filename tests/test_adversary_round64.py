"""Round 64 (adversary): the /book ref compromise (a bare number is read as a PO record id first), every PO link builder, app/core/refs.py fuzz, exact-before-limit.
Temp DB and fakes only. Findings are inline pytest.xfail("ADV64-xx (severity) ...")."""
import json
import uuid
from datetime import date

import pytest

from app.core import refs
from app.core.database import SessionLocal
from app.models.db_models import OrderDB, PurchaseOrderDB, VendorJobDB
from tests.test_adversary_round55 import CUSTOMER, api, client, nowhere, po_limit  # noqa: F401
from tests.test_adversary_round63 import _book, _order, _rows, _sage, _so
from tests.test_po_one_click import _draft_po


def _ident(row):
    return {k: str((v or {}).get("value") or "") for k, v in (row.get("cells") or {}).items()}


def _follow(api, link, role="MANAGER"):
    from urllib.parse import parse_qs, urlparse

    q = parse_qs(urlparse(link).query)
    return _rows(_book(api, role, kind=q["kind"][0], ref=q["ref"][0]))


def _set_number(pid, number):
    with SessionLocal() as db:
        db.get(PurchaseOrderDB, pid).po_number = number
        db.commit()


# ============================================================ (3) the compromise: does any link carry a NUMBER that is also another PO's id?

def test_3_a_book_row_for_a_vendor_order_without_a_po_record_links_by_number_and_opens_another_po(api, po_limit):
    v_real, v_vj = f"Real {uuid.uuid4().hex[:4]} Ltd", f"VJ {uuid.uuid4().hex[:4]} Ltd"
    _, pid = _draft_po(api, vendor=v_real)
    _set_number(pid, f"{pid}77")                                               # a numbered PO whose record id is `pid`
    with SessionLocal() as db:
        db.add(VendorJobDB(vendor=v_vj, description="plate", po_number=str(pid), promised_on=date.today().isoformat(), status="IN PRODUCTION"))   # a vendor order with PO NUMBER == that id, no PO record
        db.commit()
    rows = _rows(_book(api, "MANAGER", kind="po", q=v_vj))
    mine = [r for r in rows if v_vj in json.dumps(r)]
    assert mine, "the vendor-order-only PO is not listed"
    opened = _follow(api, mine[0]["link"])
    if not opened or v_vj not in json.dumps(opened) or v_real in json.dumps(opened):
        pytest.xfail(f"ADV64-3a (high) the row for {v_vj} (PO number {pid}) links to {mine[0]['link']}, which opens {[ (x['ref'], _ident(x).get('vendor')) for x in opened]}: the PO whose record id is {pid} ({v_real}), not this one")


def test_3_the_status_lookup_links_a_draft_by_a_bare_id(api, po_limit):
    from app.services import leader_pages

    vendor = f"Lookup {uuid.uuid4().hex[:5]} Ltd"
    _, draft = _draft_po(api, vendor=vendor)
    _, other = _draft_po(api, vendor=f"Other {uuid.uuid4().hex[:4]} Ltd")
    _set_number(other, str(draft))                                              # another PO whose NUMBER is the draft's id
    res = leader_pages.status_lookup(vendor)
    items = [x for x in (res.get("items") or res.get("matches") or res.get("results") or []) if vendor in json.dumps(x)]
    assert items, res
    link = items[0]["link"]
    rows = _follow(api, link)
    if not rows or vendor not in json.dumps(rows) or len(rows) != 1:
        pytest.xfail(f"ADV64-3b (high) the lookup links the DRAFT PO of {vendor} as {link} (bare id); it opens {[(x['ref'], _ident(x).get('vendor')) for x in rows]}, not the draft (draft links are ref=draft-<id>)")


def test_3_numbered_pos_whose_number_equals_another_pos_id_each_open_their_own_record(api, po_limit):
    va, vb = f"PoA {uuid.uuid4().hex[:4]} Ltd", f"PoB {uuid.uuid4().hex[:4]} Ltd"
    _, a = _draft_po(api, vendor=va)
    _, b = _draft_po(api, vendor=vb)
    _set_number(a, f"{a}00")
    _set_number(b, str(a))                                                      # B's NUMBER equals A's record id
    from app.services.coordination import purchase_orders

    la, lb = purchase_orders.po_link(a, f"{a}00", True), purchase_orders.po_link(b, str(a), True)
    assert _follow(api, la) and va in json.dumps(_follow(api, la)) and len(_follow(api, la)) == 1, la
    rows_b = _follow(api, lb)
    assert len(rows_b) == 1 and vb in json.dumps(rows_b), (lb, [x["ref"] for x in rows_b])
    # the builder that carries the NUMBER instead of the id would open A for B: the bare-number form is the documented compromise
    # a bare ref (an old bookmark) is the legacy form: the NUMBER's row first, then the record-id row, so the page can show a pick list (up to 2 rows, each distinct)
    bare = _rows(_book(api, "MANAGER", kind="po", ref=str(a)))
    vend = [_ident(x).get("vendor") for x in bare]
    if len(bare) != 2 or vend != [vb, va] or len({x["ref"] for x in bare}) != 2:
        pytest.xfail(f"ADV64-3c (medium) bare ref={a}: expected [number's row {vb}, id's row {va}], got {[(x['ref'], v) for x, v in zip(bare, vend)]}")


def test_3_every_link_builder_for_a_po_opens_exactly_that_po(api, po_limit):
    from app.services import money_owed, search
    from app.services.coordination import purchase_orders

    tag = uuid.uuid4().hex[:5]
    vendor = f"Builder {tag} Ltd"
    _, draft = _draft_po(api, vendor=vendor)
    _, numbered = _draft_po(api, vendor=f"Builder2 {tag} Ltd")
    _set_number(numbered, f"{draft}")                                          # collides with the draft's id on purpose
    wrong = []
    for q, vend in ((vendor, vendor), (f"Builder2 {tag}", f"Builder2 {tag}")):
        for g in search.search(q, 8, True, True)["groups"]:
            if g["type"] != "po":
                continue
            for h in g["hits"]:
                if vend not in json.dumps(h):
                    continue
                rows = _follow(api, h["link"])
                if len(rows) != 1 or vend not in json.dumps(rows):
                    wrong.append((h["link"], [(x["ref"], _ident(x).get("vendor")) for x in rows]))
    for role in ("OPERATOR", "MANAGER"):
        for r in _rows(_book(api, role, kind="po", q=f"Builder")):
            if f"{tag}" not in json.dumps(r):
                continue
            rows = _follow(api, r["link"], role)
            if len(rows) != 1 or r["ref"] != rows[0]["ref"]:
                wrong.append((r["link"], [(x["ref"], _ident(x).get("vendor")) for x in rows]))
    if wrong:
        pytest.xfail(f"ADV64-3d (high) PO links that do not open exactly their own record: {wrong[:3]}")


# ============================================================ (4) refs.py fuzz

@pytest.mark.parametrize("raw,expected", [("SO-12930", "12930"), ("so 12930", "12930"), ("SO#12930", "12930"), ("SO:12930", "12930"), ("SO.12930", "12930"), ("SO-SO-12930", "12930"), ("so-so- so 12930", "12930"),
                                          ("Sales Order 12930", "12930"), ("12930", "12930"), (" 12930 ", "12930")])
def test_4_the_documented_forms_normalise_to_one_value(raw, expected):
    assert refs.norm_ref(raw) == expected


@pytest.mark.parametrize("raw", ["", " ", "SO-", "so", "SO SO", "-", "%", "_", "'", "​", "\x00", "١٢٣", "ＳＯ－１２９３０", "٣٤٥", "  - - "])
def test_4_nothing_meaningful_left_normalises_to_empty(raw):
    assert refs.norm_ref(raw) == "", repr(raw)


def test_4_looks_alike_and_decorated_refs_never_open_a_different_record(api):
    so = _so()
    _order(so, "Fuzz Cust " + uuid.uuid4().hex[:4])
    cases = {"ЅО-" + so: "Cyrillic S/O", "SO–" + so: "en-dash", "SO—" + so: "em-dash", "S0-" + so: "zero for O", "S​O-" + so: "zero-width inside prefix", "SO-" + so[:3] + "​" + so[3:]: "zero-width inside number",
             "0" + so: "leading zero", so + "é": "trailing accent", "٣" + so: "Arabic digit", so[:3] + "-" + so[3:]: "hyphen inside", so[:3] + " " + so[3:]: "space inside", so[:3] + "." + so[3:]: "dot inside",
             "SO-SO-" + so: "repeated prefix", "so" + so: "no separator", "SO-" + so + "%": "percent", "SO-" + so + "'": "quote"}
    found = {}
    for ref, why in cases.items():
        r = _book(api, "OPERATOR", kind="so", ref=ref)
        assert r.status_code in (200, 400, 422), (why, r.status_code, r.text[:100])
        if r.status_code == 200 and _rows(r):
            found[why] = [x["ref"] for x in _rows(r)]
    assert found.get("repeated prefix") == [so] and found.get("no separator") == [so]
    odd = {w: v for w, v in found.items() if w in ("Cyrillic S/O", "S0 (zero for O)", "zero for O", "leading zero", "trailing accent", "Arabic digit", "hyphen inside", "space inside", "dot inside", "percent", "quote", "en-dash", "em-dash")}
    risky = {w: v for w, v in odd.items() if w not in ("en-dash", "em-dash")}
    missing = [w for w in ("en-dash", "em-dash") if w not in found]
    if risky:
        pytest.xfail(f"ADV64-4a (low) these decorated refs open the order although they are not its number: {sorted(risky)} (non-ASCII and punctuation are deleted, not rejected)")
    if missing:
        pytest.xfail(f"ADV64-4b (low) a pasted en/em-dash prefix 'SO–{so}' is not recognised ({missing})")


def test_4_punctuation_inside_a_number_does_not_merge_two_different_numbers(api, po_limit):
    """'A-12' and 'A12' are the same after normalising: two different real POs must not both come back for one link."""
    v1, v2 = f"Pn1 {uuid.uuid4().hex[:4]} Ltd", f"Pn2 {uuid.uuid4().hex[:4]} Ltd"
    _, a = _draft_po(api, vendor=v1)
    _, b = _draft_po(api, vendor=v2)
    n = uuid.uuid4().int % 90000 + 10000
    _set_number(a, f"X-{n}")
    _set_number(b, f"X{n}")
    rows = _rows(_book(api, "MANAGER", kind="po", ref=f"X-{n}"))
    if len(rows) != 1:
        pytest.xfail(f"ADV64-4c (medium) POs 'X-{n}' and 'X{n}' merge: ref=X-{n} returns {len(rows)} rows ({[_ident(x).get('vendor') for x in rows]})")


def test_4_the_so_prefix_is_not_stripped_from_other_kinds_numbers(api, po_limit):
    """A PO number that really starts with SO (SO7001) is not the same as 7001."""
    v1, v2 = f"So1 {uuid.uuid4().hex[:4]} Ltd", f"So2 {uuid.uuid4().hex[:4]} Ltd"
    _, a = _draft_po(api, vendor=v1)
    _, b = _draft_po(api, vendor=v2)
    n = uuid.uuid4().int % 90000 + 10000
    _set_number(a, f"SO{n}")
    _set_number(b, f"{n}")
    rows = _rows(_book(api, "MANAGER", kind="po", ref=str(n)))
    if len(rows) != 1 or v2 not in json.dumps(rows):
        pytest.xfail(f"ADV64-4d (medium) ref={n} for kind=po returns {len(rows)} rows ({[_ident(x).get('vendor') for x in rows]}): the 'SO' prefix is stripped from PO numbers too, so PO 'SO{n}' and PO '{n}' are one")
    rfq = api("post", "/rfqs", json={"customer": "SoPrefix Cust", "subject": "s"}).json()
    assert [x["ref"] for x in _rows(_book(api, "MANAGER", kind="rfq", ref=rfq["number"]))] == [rfq["number"]]


def test_4_leading_zeros_are_decided_and_a_wildcard_is_never_like(api):
    so = _so()
    _order(so, "Zero Cust")
    assert _rows(_book(api, "OPERATOR", kind="so", ref="0" + so)) in ([], _rows(_book(api, "OPERATOR", kind="so", ref=so)))     # decision recorded: either rule is fine, but it must be deterministic
    for ref in (so[:3] + "%", so[:3] + "_" * (len(so) - 3), "%" + so[3:], so[:-1] + "_"):
        got = _book(api, "OPERATOR", kind="so", ref=ref)
        assert got.status_code in (200, 400, 422)
        if got.status_code == 200 and any(x["ref"] == so for x in _rows(got)):
            pytest.xfail(f"ADV64-4e (high) ref={ref!r} found order {so} by wildcard (LIKE behaviour)")


@pytest.mark.parametrize("n", [99, 100, 101, 400, 5000])
def test_4_very_long_refs(api, n):
    r = _book(api, "OPERATOR", kind="so", ref="SO-" + "9" * (n - 3 if n > 3 else 1))
    assert r.status_code in (200, 400, 422), (n, r.status_code)
    if r.status_code == 200:
        assert _rows(r) == []
    assert _book(api, "OPERATOR", kind="all", ref="x" * n).status_code in (200, 400, 422)


# ============================================================ (5) exact before the limit; old paging; jobs

def test_5_an_exact_ref_is_found_beyond_the_row_limit_and_plain_paging_is_unchanged(api):
    base = "Page " + uuid.uuid4().hex[:4]
    sos = []
    for i in range(12):
        so = _so()
        sos.append(so)
        _order(so, f"{base} {i:02d}")
    first = _rows(_book(api, "MANAGER", kind="so", q=base, limit=3))
    assert len(first) == 3
    every = _rows(_book(api, "MANAGER", kind="so", q=base, limit=50))
    assert len(every) == 12 and {x["ref"] for x in every} == set(sos)
    assert [x["ref"] for x in first] == [x["ref"] for x in every][:3]                       # the same order as before: the limit only cuts
    for so in (sos[0], sos[-1]):
        got = _rows(_book(api, "MANAGER", kind="so", ref=so, limit=1))
        assert [x["ref"] for x in got] == [so], (so, [x["ref"] for x in got])
    got2 = _rows(_book(api, "MANAGER", kind="all", ref=sos[0], limit=1))
    assert any(x["ref"] == sos[0] for x in got2)
    srt = [x["ref"] for x in _rows(_book(api, "MANAGER", kind="so", q=base, sort="customer_name", desc=True, limit=50))]
    names = [_ident(x)["customer_name"] for x in _rows(_book(api, "MANAGER", kind="so", q=base, sort="customer_name", desc=True, limit=50))]
    assert names == sorted(names, reverse=True) and len(srt) == 12


def test_5_po_and_rfq_exact_refs_beyond_the_default_limit(api, po_limit):
    base = uuid.uuid4().hex[:4]
    nums = []
    for i in range(6):
        _, pid = _draft_po(api, vendor=f"Lim{base}{i} Ltd")
        n = f"{uuid.uuid4().int % 900000 + 100000}"
        _set_number(pid, n)
        nums.append((n, pid))
    for n, pid in nums:
        got = _rows(_book(api, "MANAGER", kind="po", ref=n, limit=1))
        assert [x["ref"] for x in got] == [f"id-{pid}"], (n, [x["ref"] for x in got])
    rfqs = [api("post", "/rfqs", json={"customer": f"LimR {base} {i}", "subject": "lim"}).json()["number"] for i in range(5)]
    for n in rfqs:
        assert [x["ref"] for x in _rows(_book(api, "MANAGER", kind="rfq", ref=n, limit=1))] == [n]


def test_5_area_jobs_with_a_ref_is_exact_and_odd_refs_do_not_dump(api):
    refs_ = []
    for i in range(3):
        rid = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"jb{i}"}).json()["id"]
        refs_.append(api("post", f"/jobs/from-rfq/{rid}", role="MANAGER").json()["ref"])
    for ref in refs_:
        assert [x["ref"] for x in _rows(_book(api, "OPERATOR", area="jobs", ref=ref, limit=1))] == [ref]
        assert [x["ref"] for x in _rows(_book(api, "OPERATOR", area="jobs", ref=ref.lower()))] in ([ref], [])
    for odd in ("SO-", "so", "%", "_", "'", "1", "JOB", "JOB-", "-"):
        r = _book(api, "OPERATOR", area="jobs", ref=odd)
        assert r.status_code in (200, 400, 422), (odd, r.status_code)
        if r.status_code == 200 and len(_rows(r)) > 3:
            pytest.xfail(f"ADV64-5a (high) area=jobs ref={odd!r} returned {len(_rows(r))} jobs")
    assert [x["ref"] for x in _rows(_book(api, "OPERATOR", area="jobs", ref=refs_[0][:-1]))] == []
