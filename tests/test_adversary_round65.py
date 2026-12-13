"""Round 65 (adversary): explicit PO link forms (id-<id>, draft-<id>, po-<number>, legacy bare), the "no hand-built PO link" grep test, refs.py fuzz (NFKC, #, :), the bare-ref pick list and who sees it.
Temp DB and fakes only. Findings are inline pytest.xfail("ADV65-xx (severity) ...")."""
import json
import pathlib
import re
import uuid
from datetime import date

import pytest

from app.core import refs
from app.core.database import SessionLocal
from app.models.db_models import PurchaseOrderDB, VendorJobDB
from tests.test_adversary_round55 import CUSTOMER, api, client, nowhere, po_limit  # noqa: F401
from tests.test_adversary_round63 import _book, _order, _rows, _so
from tests.test_po_one_click import _draft_po

COSTS = ["2731.19", "2,731.19", "5462.38", "5,462.38"]


def _ident(row):
    return {k: str((v or {}).get("value") or "") for k, v in (row.get("cells") or {}).items()}


def _po(ref, role="MANAGER"):
    return _book(api_holder[0], role, kind="po", ref=ref)


api_holder = [None]


def _set(pid, **kw):
    with SessionLocal() as db:
        row = db.get(PurchaseOrderDB, pid)
        for k, v in kw.items():
            setattr(row, k, v)
        db.commit()


def _vendor_of(rows):
    return [_ident(x).get("vendor", "") for x in rows]


# ============================================================ (1) every explicit form resolves to exactly one row, the right one

def test_1_explicit_forms_resolve_to_exactly_one_right_row_with_colliding_ids_and_numbers(api, po_limit):
    api_holder[0] = api
    t = uuid.uuid4().hex[:4]
    vA, vB, vC, vD, vV = (f"{n} {t} Ltd" for n in ("FormA", "FormB", "FormC", "FormD", "FormV"))
    _, a = _draft_po(api, vendor=vA)
    _, b = _draft_po(api, vendor=vB)
    _, c = _draft_po(api, vendor=vC)
    _, d = _draft_po(api, vendor=vD)
    _set(a, po_number=f"A-{a}{t}")
    _set(b, po_number=str(a))                                                  # B's NUMBER is A's record id
    _set(c, po_number=str(d))                                                  # C's NUMBER is the DRAFT's id
    cx = api("post", f"/purchase-orders/{c}/cancel", role="MANAGER", json={"reason": "adversary: cancelled numbered PO with a colliding number"})
    with SessionLocal() as db:
        db.add(VendorJobDB(vendor=vV, description="plate", po_number=f"V{t}", promised_on=date.today().isoformat(), status="IN PRODUCTION"))   # vendor-line-only order, no PO record
        db.commit()
    expect = {f"id-{a}": vA, f"id-{b}": vB, f"id-{c}": vC, f"draft-{d}": vD, f"po-A-{a}{t}": vA, f"po-{a}": vB, f"po-{d}": vC, f"po-V{t}": vV}
    bad = []
    for ref, vendor in expect.items():
        for role in ("MANAGER", "OPERATOR"):
            rows = _rows(_book(api, role, kind="po", ref=ref))
            if len(rows) != 1 or vendor not in _vendor_of(rows)[0]:
                bad.append((role, ref, _vendor_of(rows)))
    # forms that must NOT open another record
    never = {f"po-{b}": "a PO NUMBER form never matches a record id (b's id is not any PO's number)", f"id-{d}": "id form on a draft", f"po-{c}": "po-form with a record id"}
    leaks = []
    for ref, why in never.items():
        rows = _rows(_book(api, "MANAGER", kind="po", ref=ref))
        owners = _vendor_of(rows)
        if rows and not (ref == f"id-{d}" and owners == [vD]):
            leaks.append((ref, owners, why))
    if bad or leaks:
        pytest.xfail(f"ADV65-1a (high) explicit PO forms resolve wrongly: wrong={bad[:4]} leaks={leaks[:4]}")
    assert cx.status_code == 200, cx.text[:150]
    assert "CANCEL" in json.dumps(_rows(_book(api, "MANAGER", kind="po", ref=f"id-{c}"))).upper()


@pytest.mark.parametrize("ref", ["ID-1", " id-1 ", "Id-1", "PO-x", "pO-X-1", "id-", "id-0", "id-00", "id-99999999999999", "draft-", "draft-0", "draft-99999999999999", "po-", "po- ", "id--1", "id-1.5", "id-1e3",
                                 "id-١", "draft-١", "id-1%", "id-1;", "po-'", "po-%", "po-_", "id-1 id-2", "draft-1,draft-2", "id-1/../2", "po-" + "9" * 95])
def test_1_malformed_explicit_forms_never_500_and_never_open_a_row_that_is_not_theirs(api, po_limit, ref):
    _, pid = _draft_po(api, vendor=f"Mal {uuid.uuid4().hex[:4]} Ltd")
    r = _book(api, "OPERATOR", kind="po", ref=ref)
    assert r.status_code in (200, 400, 422), (ref, r.status_code, r.text[:100])
    rows = _rows(r)
    if len(rows) > 1:
        pytest.xfail(f"ADV65-1b (medium) ref={ref!r} returned {len(rows)} PO rows")


def test_1_two_pos_with_one_number_each_open_by_their_id_and_the_number_form_gives_both_or_a_clear_answer(api, po_limit):
    t = uuid.uuid4().hex[:4]
    _, a = _draft_po(api, vendor=f"Dup1 {t} Ltd")
    _, b = _draft_po(api, vendor=f"Dup2 {t} Ltd")
    n = f"DUP-{t}"
    try:
        _set(a, po_number=n)
        _set(b, po_number=n)
    except Exception:
        pytest.skip("the database refuses two POs with one number (good)")
    for pid, v in ((a, "Dup1"), (b, "Dup2")):
        rows = _rows(_book(api, "MANAGER", kind="po", ref=f"id-{pid}"))
        assert len(rows) == 1 and v in _vendor_of(rows)[0], (pid, _vendor_of(rows))
    rows = _rows(_book(api, "MANAGER", kind="po", ref=f"po-{n}"))
    if len(rows) != 1:
        pytest.xfail(f"ADV65-1c (low) two POs share the number {n}: the number link returns {len(rows)} row(s) ({_vendor_of(rows)}); the id links are exact")


def test_1_a_po_number_with_a_non_ascii_character_still_opens_by_its_own_link(api, po_limit):
    from urllib.parse import parse_qs, urlparse

    from app.services.coordination import purchase_orders

    v = f"Uni {uuid.uuid4().hex[:4]} Ltd"
    _, pid = _draft_po(api, vendor=v)
    for num in (f"Müller-{pid}", f"É-{pid}"):
        _set(pid, po_number=num)
        link = purchase_orders.po_number_link(num)
        ref = parse_qs(urlparse(link).query)["ref"][0]
        r = _book(api, "MANAGER", kind="po", ref=ref)
        rows = _rows(r)
        if r.status_code != 200 or len(rows) != 1:
            pytest.xfail(f"ADV65-1d (low) a PO numbered {num!r} cannot be opened by its own number link {link!r} ({r.status_code}: {r.text[:80]}); the id link {purchase_orders.po_link(pid, num, True)} still works")
        assert len(_rows(_book(api, "MANAGER", kind="po", ref=f"id-{pid}"))) == 1


# ============================================================ (2) the grep test: can it be defeated?

def _scan_py(pred):
    out = []
    for p in pathlib.Path("app").rglob("*.py"):
        for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if pred(line):
                out.append(f"{p.as_posix()}:{n}")
    return out


def test_2_the_grep_tests_literal_match_misses_these_spellings_and_the_tree_has_none_of_them(api):
    """The senior-swe test looks for the literal 'kind=po' in app/**/*.py outside two file NAMES. List what it cannot see."""
    ok_files = {"purchase_orders.py", "my_day.py", "book.py"}
    pats = {
        "kind with a variable (generic builder)": re.compile(r"/orders\?kind=\{"),
        "split literal": re.compile(r"""["']/orders\?kind=["']\s*(\+|%|\.format)|["']kind=["']\s*\+\s*["']po"""),
        "dict/urlencode": re.compile(r"""urlencode\(.*["']kind["']|["']kind["']\s*:\s*["']po["']"""),
        "spaced or quoted": re.compile(r"""kind\s*=\s*["']?po\b|kind%3[dD]po"""),
        "ref built for a po by f-string with kind variable": re.compile(r"""f["']/orders\?[^"']*\{kind\}|f["']/orders\?[^"']*kind=\{"""),
    }
    hits = {}
    for p in pathlib.Path("app").rglob("*.py"):
        if p.name in ok_files:
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        for why, rx in pats.items():
            for m in rx.finditer(txt):
                line = txt.count("\n", 0, m.start()) + 1
                src_line = txt.splitlines()[line - 1]
                if "kind=po" in src_line or "/orders" not in src_line:
                    continue                                                      # the original test already catches the plain literal
                hits.setdefault(why, []).append(f"{p.as_posix()}:{line}")
    if hits:
        pytest.xfail(f"ADV65-2a (medium) PO links can be built in ways the grep test cannot see; present now in the tree: {dict(list(hits.items())[:3])}")


def test_2_the_grep_test_exempts_by_file_name_so_any_file_with_those_names_is_unchecked(api):
    names = {"purchase_orders.py": [], "my_day.py": [], "book.py": []}
    for p in pathlib.Path("app").rglob("*.py"):
        if p.name in names:
            names[p.name].append(p.as_posix())
    dup = {k: v for k, v in names.items() if len(v) > 1}
    if dup:
        pytest.xfail(f"ADV65-2b (low) the grep test allows files by NAME only; these names exist in more than one place, so a hand-built link in the second one is not seen: {dup}")


def test_2_the_grep_test_misses_builders_outside_app_py_files_and_the_tree_has_none(api):
    roots = [pathlib.Path(x) for x in ("scripts", "tools", "workers", "worker", "jobs", "cli", "migrations", "alembic", "templates") if pathlib.Path(x).exists()]
    hits = []
    for root in roots:
        for p in root.rglob("*"):
            if p.is_file() and p.suffix in (".py", ".html", ".txt", ".md", ".json", ".yaml", ".yml", ".jinja", ".j2"):
                try:
                    txt = p.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue
                code = "\n".join(l for l in txt.splitlines() if not l.strip().startswith("#") and not re.search(r"\s#\s.*orders\?kind=po", l) or ("f\"" in l or "f'" in l))
                if re.search(r"""["'`]/orders\?kind=po""", code):
                    hits.append(p.as_posix())
    other = [p.as_posix() for p in pathlib.Path("app").rglob("*") if p.is_file() and p.suffix not in (".py", ".pyc") and "__pycache__" not in p.as_posix()
             and p.suffix in (".html", ".json", ".yaml", ".yml", ".txt", ".md", ".jinja", ".j2", ".sql") and re.search(r"orders\?kind=po", p.read_text(encoding="utf-8", errors="replace"))]
    if hits or other:
        pytest.xfail(f"ADV65-2c (low) a hand-built PO link outside app/*.py (the grep test never looks): {hits + other}")


def test_2_runtime_check_every_po_link_in_every_service_output_is_one_of_the_four_forms(api, po_limit):
    """Stronger than grep: collect the PO links the app actually produces and check their shape."""
    from app.services import money_owed, my_day, search

    t = uuid.uuid4().hex[:4]
    _, pid = _draft_po(api, vendor=f"Shape {t} Ltd")
    mgr = {"email": api.email("MANAGER"), "role": "MANAGER"}
    links = set()
    for g in search.search(f"Shape {t}", 8, True, True)["groups"]:
        links |= {h["link"] for h in g["hits"] if h.get("link")}
    for row in my_day.items(mgr)["items"] + my_day.chase(mgr)["items"]:
        links |= {row.get(f) for f in ("open_link", "link") if row.get(f)}
    for i in money_owed.summary()["we_owe_vendors"].get("items", []):
        if i.get("link"):
            links.add(i["link"])
    for r in _rows(_book(api, "MANAGER", kind="po", q=f"Shape {t}")):
        links.add(r["link"])
    po = [l for l in links if "kind=po" in l and "ref=" in l]
    bad = [l for l in po if not re.match(r"^/orders\?kind=po&ref=(id-\d+|draft-\d+|po-[^&]+)$", l)]
    if bad:
        pytest.xfail(f"ADV65-2d (medium) PO links in a form that is not id-/draft-/po-: {bad[:4]}")
    assert any(f"draft-{pid}" in l for l in po), po


# ============================================================ (3) refs.py

@pytest.mark.parametrize("raw,expected", [("SO#12930", "12930"), ("SO:12930", "12930"), ("so # 12930", "12930"), ("SO-SO#12930", "12930"), ("12930", "12930"), ("SO–12930", "12930"), ("SO—12930", "12930")])
def test_3_hash_and_colon_forms_for_sales_orders(raw, expected):
    assert refs.norm_ref(raw) == expected


@pytest.mark.parametrize("raw", ["SO#", "SO:", "#", ":", "SO-#", "..", "/", "SO/", "# ", " : ", "#:", "SO#:"])
def test_3_nothing_left_after_the_prefix_is_empty(raw):
    if refs.norm_ref(raw) != "":
        pytest.xfail(f"ADV65-3c (low) norm_ref({raw!r}) = {refs.norm_ref(raw)!r}, not empty: '#' and ':' are allowed characters but never trimmed, so a ref that is only '#' or ':' is searched instead of refused (no real record is numbered that)")


def test_3_other_kinds_keep_so_and_punctuation_exact(api):
    assert refs.norm_ref("SO123", so=False) == "so123" and refs.norm_ref("X-79576", so=False) != refs.norm_ref("X79576", so=False)
    assert refs.norm_ref("12.930") != refs.norm_ref("12930") and refs.norm_ref("12/930") != refs.norm_ref("12930")


def test_3_exact_punctuation_through_the_api(api, po_limit):
    so = _so()
    _order(so, "Punct Cust")
    for ref in (f"{so[:2]}.{so[2:]}", f"{so[:2]}-{so[2:]}", f"{so[:2]} {so[2:]}", f"{so[:2]}/{so[2:]}", f"{so[:2]}_{so[2:]}"):
        assert _rows(_book(api, "OPERATOR", kind="so", ref=ref)) == [], ref
    t = uuid.uuid4().hex[:4]
    _, a = _draft_po(api, vendor=f"Px1 {t} Ltd")
    _, b = _draft_po(api, vendor=f"Px2 {t} Ltd")
    n = uuid.uuid4().int % 90000 + 10000
    _set(a, po_number=f"X-{n}")
    _set(b, po_number=f"X{n}")
    ra, rb = _rows(_book(api, "MANAGER", kind="po", ref=f"po-X-{n}")), _rows(_book(api, "MANAGER", kind="po", ref=f"po-X{n}"))
    assert len(ra) == 1 and "Px1" in _vendor_of(ra)[0] and len(rb) == 1 and "Px2" in _vendor_of(rb)[0]
    assert _rows(_book(api, "MANAGER", kind="po", ref=f"po-X.{n}")) == []


def test_3_nfkc_folds_exotic_characters_onto_real_references(api):
    """Decision test: after NFKC the fullwidth/circled/ligature spellings are read as plain ones. Report which real references they open."""
    so = _so()
    _order(so, "Nfkc Cust")
    fullwidth = "".join(chr(ord(c) + 0xFEE0) if c.isdigit() else c for c in f"SO-{so}").replace("S", "Ｓ").replace("O", "Ｏ")
    opened = {}
    for why, ref in (("fullwidth SO-n", fullwidth), ("circled digit", "①"), ("superscript", so[0] + "²"), ("roman numeral", "Ⅻ"), ("ligature fi", "ﬁ"), ("kg sign", "㎏"), ("arabic digit", "١"),
                     ("cyrillic", "ЅО-" + so), ("combining mark", so + "́"), ("rtl mark", so + "‏"), ("zero width", so[:3] + "​" + so[3:]), ("null byte", so + "\x00"), ("bom", "﻿" + so)):
        r = _book(api, "OPERATOR", kind="so", ref=ref)
        assert r.status_code in (200, 400, 422), (why, r.status_code, r.text[:100])
        if r.status_code == 200 and _rows(r):
            opened[why] = [x["ref"] for x in _rows(r)][:2]
    dangerous = {k: v for k, v in opened.items() if k != "fullwidth SO-n"}
    if dangerous:
        pytest.xfail(f"ADV65-3a (low) look-alike/exotic spellings open real orders: {dangerous}")
    if "fullwidth SO-n" in opened:
        assert opened["fullwidth SO-n"] == [so]                                # fullwidth SO-n opening the order is the intended NFKC behaviour; recorded as accepted


def test_3_nfkc_folding_can_make_a_non_reference_equal_a_real_po_number(api, po_limit):
    t = uuid.uuid4().hex[:4]
    _, pid = _draft_po(api, vendor=f"Fold {t} Ltd")
    _set(pid, po_number="FI-7")
    rows = _rows(_book(api, "MANAGER", kind="po", ref="po-ﬁ-7"))               # "ﬁ-7" (ligature)
    if rows:
        pytest.xfail(f"ADV65-3b (low) the ligature ref 'po-\\ufb01-7' opens PO 'FI-7' ({_vendor_of(rows)}) because NFKC folds it; harmless but not exact")


@pytest.mark.parametrize("n", [10_000])
def test_3_huge_refs_are_refused_by_length_not_processed(api, n):
    r = _book(api, "OPERATOR", kind="so", ref="9" * n)
    assert r.status_code in (400, 414, 422), r.status_code
    r2 = _book(api, "OPERATOR", kind="po", ref="po-" + "9" * n)
    assert r2.status_code in (400, 414, 422), r2.status_code


# ============================================================ (4) the legacy bare-ref pick list

def test_4_a_bare_ref_gives_up_to_two_distinct_rows_number_first_and_leaks_nothing_extra(api, po_limit):
    t = uuid.uuid4().hex[:4]
    vA, vB = f"PickA {t} Ltd", f"PickB {t} Ltd"
    _, a = _draft_po(api, vendor=vA, cost="2731.19")
    _, b = _draft_po(api, vendor=vB, cost="5462.38")
    _set(a, po_number=f"PA-{a}{t}")
    _set(b, po_number=str(a))
    for role in ("MANAGER", "OPERATOR"):
        rows = _rows(_book(api, role, kind="po", ref=str(a)))
        assert len(rows) == 2 and len({x["ref"] for x in rows}) == 2, (role, [(x["ref"], v) for x, v in zip(rows, _vendor_of(rows))])
        assert vB in _vendor_of(rows)[0] and vA in _vendor_of(rows)[1], _vendor_of(rows)
        blob = json.dumps(rows)
        if any(c in blob for c in COSTS):
            pytest.xfail(f"ADV65-4a (high) the pick-list rows carry a price for {role}")
    assert len(_rows(_book(api, "MANAGER", kind="po", ref=f"po-{a}"))) == 1
    assert _book(api, "VIEWER", kind="po", ref=str(a)).status_code == 403
    assert _book(api, None, kind="po", ref=str(a)).status_code == 401
    rows_all = _rows(_book(api, "OPERATOR", kind="all", ref=str(a)))
    assert len(rows_all) <= 4, [(x["kind"], x["ref"]) for x in rows_all]


def test_4_a_bare_ref_never_matches_a_draft_by_id_and_never_lists_more_than_two_pos(api, po_limit):
    t = uuid.uuid4().hex[:4]
    _, d = _draft_po(api, vendor=f"BareDraft {t} Ltd")
    rows = _rows(_book(api, "MANAGER", kind="po", ref=str(d)))
    if any("BareDraft" in json.dumps(x) for x in rows):
        pytest.xfail(f"ADV65-4b (medium) a bare ref={d} matched the DRAFT PO by id (drafts are only opened by draft-<id>)")
    _, x1 = _draft_po(api, vendor=f"Bare1 {t} Ltd")
    _, x2 = _draft_po(api, vendor=f"Bare2 {t} Ltd")
    _, x3 = _draft_po(api, vendor=f"Bare3 {t} Ltd")
    _set(x2, po_number=str(x1))                                                # x2's NUMBER is x1's id; x3 untouched (the database refuses two POs with one number)
    got = _rows(_book(api, "MANAGER", kind="po", ref=str(x1)))
    assert len(got) <= 2, [(x["link"]) for x in got]
    with pytest.raises(Exception):
        _set(x3, po_number=str(x1))


def test_4_vendor_line_only_and_cancelled_rows_in_the_pick_list_show_what_they_are(api, po_limit):
    t = uuid.uuid4().hex[:4]
    _, a = _draft_po(api, vendor=f"PickC {t} Ltd")
    _set(a, po_number=f"PC-{t}")
    api("post", f"/purchase-orders/{a}/cancel", role="MANAGER", json={"reason": "adversary: cancelled for the pick list test"})
    rows = _rows(_book(api, "OPERATOR", kind="po", ref=f"id-{a}"))
    assert len(rows) == 1 and "CANCEL" in json.dumps(rows).upper()
    with SessionLocal() as db:
        db.add(VendorJobDB(vendor=f"PickV {t} Ltd", description="plate", po_number=str(a), promised_on=date.today().isoformat(), status="IN PRODUCTION"))
        db.commit()
    bare = _rows(_book(api, "OPERATOR", kind="po", ref=str(a)))
    assert 1 <= len(bare) <= 2 and len({x["link"] for x in bare}) == len(bare)
    if len({x["ref"] for x in bare}) != len(bare):
        pytest.xfail(f"ADV65-4d (medium) the two pick-list rows share one `ref` ({[x['ref'] for x in bare]}) though they are two records ({[x['link'] for x in bare]}): the grid keys rows by kind+ref (React duplicate key) and PATCH /records/po/{{ref}} cannot tell them apart")
