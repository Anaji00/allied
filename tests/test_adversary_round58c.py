"""Round 58c (adversary): break senior-swe's round-58b fixes. (A) /jobs/make exact part pick (real catalog ids only), (B) forwarder note allow-list, (C) forwarder recipient domain rules,
(D) nudge distinctive-word rule (false negatives and false positives), (E) /chase 4-second cache (isolation, staleness, role change), (F) mail related rules. Temp DB and fakes only;
nothing real is touched or sent. Findings are inline pytest.xfail("ADV58C-xx (severity) ...")."""
import json
import re
import uuid

import pytest

from app.core.database import SessionLocal
from app.models.db_models import JobDB
from app.services.coordination import jobs, purchase_orders
from tests.conftest import staff_token
from tests.test_adversary_round58 import BOSS, COST, ITEM, TAG, _all_text, _job_with_draft_po, _money_in, _rfq, _sheet, api, board, client, gate_on, nowhere, trap  # noqa: F401
from tests.test_adversary_round58b import MYST, _fw, _m, _mk, _rel  # noqa: F401


# ============================================================ (A) exact part pick

def _ready(pre):
    return pre.status_code == 200 and pre.json().get("ready") is True


@pytest.mark.parametrize("part", ["oc262064", " OC262064 ", "OC262064​", "OC262064\n", "OC 262064", "OC-262064", "ＯＣ262064", "ОC262064", "OC262064 ", "OC262064;", "OC26206", "OC2620645", "262064",
                                  "OC262064,OC755507", "OC262064 OC755507", "OC262064/OC755507", "%OC262064", "OC262064%", "OC26206_", "OС262064"])
def test_a_a_pick_resolves_to_that_exact_part_or_is_refused(api, trap, board, part):
    r = _rfq()
    body, pre = _mk(api, r, [MYST], part_choices={"1": part})
    assert pre.status_code != 500, (part, pre.text[:200])
    if _ready(pre):
        got = pre.json()["lines"][0]["matched"]["item_id"]
        if got != "OC262064":
            pytest.xfail(f"ADV58C-A1 (high) the pick {part!r} was resolved to a different part: {got}")


@pytest.mark.parametrize("pid,vendor,cost", [("OC262064", "ZIBO", "1040"), ("OC755507", "NIBROCK", "1785"), ("KN5218554", "KWS", "15453"), ("300XL", "KWS", "12592")])
def test_a_a_catalog_pick_never_puts_the_preferred_vendor_or_cost_on_customer_documents(api, trap, board, pid, vendor, cost):
    r = _rfq()
    body, pre = _mk(api, r, [MYST], part_choices={"1": pid})
    assert _ready(pre), pre.text[:300]
    done = api("post", "/jobs/make", role="MANAGER", json={**body, "confirm": True, "version": pre.json()["version"]})
    assert done.status_code == 200, done.text[:300]
    so = done.json()["sales_order"]
    texts = {}
    for role in ("OPERATOR", "VIEWER"):
        for p in (f"/orders/{so}", f"/orders/{so}/packing-slip"):
            x = api("get", p, role=role)
            if x.status_code == 200:
                texts[(role, p)] = x.content.decode("latin-1", "ignore") if "pdf" in x.headers.get("content-type", "") else _all_text(x)
    leaks = [k for k, t in texts.items() if (k[1].endswith("packing-slip") and re.search(vendor, t, re.I)) or cost in t.replace(",", "")]        # a vendor NAME on the order JSON is the K3 policy question, not new
    if leaks:
        pytest.xfail(f"ADV58C-A2 (high) a catalog pick {pid} put its preferred vendor {vendor} or standard cost on {leaks}")
    pk = api("get", f"/orders/{so}/packing-slip", role="OPERATOR")
    assert pk.status_code in (200, 404)


def test_a_a_pick_for_one_line_does_not_follow_another_line_or_key_order(api, trap, board):
    r = _rfq()
    lines = [MYST, {"description": "second mystery qqq", "quantity": 2, "unit_price": "3.00"}, {"description": "third mystery qqq", "quantity": 1, "unit_price": "1.00"}]
    body, pre = _mk(api, r, lines, part_choices={"3": "OC755507", "1": "OC262064"})
    assert pre.status_code == 200
    got = pre.json()["lines"]
    assert got[0].get("matched", {}).get("item_id") == "OC262064" and not got[1].get("matched") and got[2].get("matched", {}).get("item_id") == "OC755507"
    assert pre.json()["ready"] is False


def test_a_numeric_part_ids_that_equal_another_line_index_are_not_parts(api, trap, board):
    r = _rfq()
    body, pre = _mk(api, r, [MYST, {**MYST, "description": "mystery two qqq"}], part_choices={"1": "2", "2": "1"})
    assert pre.status_code == 200 and pre.json()["ready"] is False


def test_a_a_replayed_confirm_after_a_part_changed_is_refused(api, trap, board):
    r = _rfq()
    body, pre = _mk(api, r, [MYST], part_choices={"1": "OC262064"})
    v = pre.json()["version"]
    swap = api("post", "/jobs/make", role="MANAGER", json={**body, "part_choices": {"1": "OC755507"}, "confirm": True, "version": v})
    assert swap.status_code in (409, 422)
    with SessionLocal() as db:
        assert db.query(JobDB).filter(JobDB.rfq_id == r["id"]).count() == 0
    assert api("post", "/jobs/make", role="MANAGER", json={**body, "confirm": True, "version": v}).status_code == 200


@pytest.mark.parametrize("pc", [{"1": ["OC262064"]}, {"1": {"a": 1}}, {"1": 262064}, {"1": True}, {"1": None}, {"1": ""}, {"": "OC262064"}, {"1​": "OC262064"}, {None: "x"}])
def test_a_odd_pick_values_never_500(api, trap, board, pc):
    r = _rfq()
    body, pre = _mk(api, r, [MYST], part_choices=pc)
    assert pre.status_code != 500, (str(pc)[:40], pre.text[:200])
    if _ready(pre) and pc.get("1") in (["OC262064"], {"a": 1}, 262064, True, None, ""):
        pytest.xfail(f"ADV58C-A3 (medium) the odd pick {pc!r} made the preview ready")


# ============================================================ (B) forwarder note allow-list

PEOPLE_AND_NAMES = ["KWS", "Zibo", "Owens", "Nibrock", "Supereal", "Corning", "Starr", "Dana Parker", "Parker", "Houston Parker", "Ask Dana", "Mr Smith", "John Smith Houston", "Atlas Copco", "Beijing Zibo",
                    "Zibo Houston", "Hamilton", "Bechtel", "Chevron", "Joliet"]


@pytest.mark.parametrize("note", PEOPLE_AND_NAMES)
def test_b_a_name_cannot_hide_as_a_place(api, note):
    r = _fw(api, note=note)
    assert r.status_code != 500
    if r.status_code == 200:
        sev = "medium" if note.split()[0] in ("KWS", "Zibo", "Owens", "Nibrock", "Supereal", "Corning", "Starr") or "Zibo" in note else "low"
        pytest.xfail(f"ADV58C-B1 ({sev}) a name passed the note allow-list as a 'place': {note!r}")


SMUGGLE = ["Houston 2731", "2731 Houston", "ref 2731", "Houston 27.3", "2731-19-00", "2731-19", "27/31/19", "27/31", "dock 27 31", "Houston 2731 2731", "1999-99-99", "2731-12-31", "2731-19-00 Houston",
           "Houston 1 2 7 3 1", "Houston 2,731", "Houston 2731k"]


@pytest.mark.parametrize("note", SMUGGLE)
def test_b_a_price_cannot_ride_as_a_number_or_a_date(api, note):
    r = _fw(api, note=note)
    assert r.status_code != 500
    if r.status_code == 200:
        pytest.xfail(f"ADV58C-B2 (medium) a price-shaped number or fake date passed the forwarder note allow-list: {note!r}")


@pytest.mark.parametrize("note", ["Palletised, 120 x 80 x 100 cm, 450 kg, to Houston by 2026-12-31.", "Fragile; ship from Shanghai to Long Beach, ETA 2026-01-15.", "3 pallets, 1200 kg total, Port of Savannah.",
                                  "Dimensions 2400 x 1200 x 900 mm", "Pick-up Monday 12/14, deliver to Houston Texas."])
def test_b_legitimate_shipping_notes_still_pass(api, note):
    r = _fw(api, note=note)
    if r.status_code != 200:
        pytest.xfail(f"ADV58C-B3 (low) a legitimate shipping note was refused: {note!r} ({r.text[:120]})")


# ============================================================ (C) forwarder recipient domains

@pytest.mark.parametrize("to", ["x@zbsupereal.com.", "x@ZBSUPEREAL.COM", "x@sub.zbsupereal.com", "x@a.b.zbsupereal.com", "x@zbsupereal.com。", "x@zbsupereal．com", "x@zbsupereаl.com", "x@zb-supereal.com",
                                "x@zbsupereal.net", "x@zbsupereal.co", "x@supereal.com", "x@mail-zbsupereal.com", "x@zbsupereal.com.evil.test", "x@nibrockinc.com.", "x@NibrockInc.com", "x@owenscorning.com.", "x@OwensCorning.com",
                                "x@mail.owenscorning.com", "x@owens-corning.com", "x@owenscorning.ca", "x@xn--zbsupereal-j5b.com"])
def test_c_vendor_and_customer_domain_tricks_are_refused(api, to):
    r = _fw(api, to=to)
    assert r.status_code != 500, (to, r.text[:200])
    if r.status_code == 200:
        pytest.xfail(f"ADV58C-C1 (medium) a forwarder draft was made to {to!r}, a vendor/customer domain in another spelling")


@pytest.mark.parametrize("to", ["ops@expeditors.com", "ops@dhl.com", "ops@kuehne-nagel.com", "ops@flexport.com", "ops@acme-forwarding.com", "ops@stark-freight.com", "ops@kwsfreight.com", "ops@zibo-logistics.com",
                                "ops@owenslogistics.com", "jane.doe@gmail.com", "bob@outlook.com"])
def test_c_ordinary_forwarders_are_not_refused_by_mistake(api, to):
    r = _fw(api, to=to)
    if r.status_code != 200:
        pytest.xfail(f"ADV58C-C2 (low) a plausible forwarder address was refused: {to!r}")


def test_c_a_vendors_staff_on_free_mail_cannot_be_told_apart_but_the_saved_one_is_refused(api):
    from app.services import contact_book

    gm = [a for a in contact_book.vendor_addresses() | contact_book.customer_addresses() if a.endswith(("@gmail.com", "@outlook.com", "@yahoo.com", "@hotmail.com"))]
    for a in gm[:3]:
        assert _fw(api, to=a).status_code != 200, f"a saved vendor/customer free-mail address {a} was accepted"
        dotted = a.replace("@", ".x@") if a.endswith("@outlook.com") else re.sub(r"^([^@])", r"\1.", a)
        r = _fw(api, to=dotted)
        if r.status_code == 200 and a.endswith("@gmail.com"):
            pytest.xfail(f"ADV58C-C3 (low) the gmail dotted form {dotted!r} of a saved vendor address was accepted")


# ============================================================ (D) nudge distinctive-word rule

def _staff(api, tag):
    email = f"a58c-{tag}-{uuid.uuid4().hex[:5]}@alliedweldingsystems.com"
    r = api("post", "/auth/users", role="ADMIN", json={"email": email, "password": "Str0ng-pass-1!", "full_name": f"Person {tag}", "role": "OPERATOR"})
    assert r.status_code in (200, 201), r.text[:200]
    return email


def _nudge(api, to, text):
    from app.services import nudges

    nudges._sent_at.clear()
    nudges._pair_at.clear()
    return api("post", "/nudges", role="ADMIN", json={"to": [to], "message": text, "channels": ["app"]})


@pytest.mark.parametrize("text", ["the Starr composites account on JOB-1", "Starr account on JOB-1", "Starr's PO on JOB-1", "Starrs on JOB-1", "STARR JOB-1", "S-tarr JOB-1", "starr. JOB-1", "Starr JOB-1",
                                  "Owens JOB-1", "Corning JOB-1", "the Owens people on JOB-1", "O w e n s JOB-1", "Starr​ JOB-1", "Ѕtarr JOB-1", "Starr-Composites JOB-1", "SC (Starr) JOB-1"])
def test_d_a_nudge_refuses_a_customer_word_in_any_form(api, text):
    r = _nudge(api, _staff(api, "cw"), text)
    if r.status_code == 200 and r.json().get("sent"):
        pytest.xfail(f"ADV58C-D1 (medium) a nudge naming a customer by a distinctive word was delivered: {text!r}")


@pytest.mark.parametrize("text", ["Please start on JOB-1 today.", "Check the star wheel on JOB-1.", "Starting the review of JOB-1", "The corner piece for JOB-1 is ready.", "Order of the day: JOB-1.", "A starry sky is on the wall, JOB-1",
                                  "Composite panels for JOB-1 are in.", "Please call the owner about JOB-1.", "Own it: JOB-1 needs a reply."])
def test_d_ordinary_words_are_not_refused_by_mistake(api, text):
    r = _nudge(api, _staff(api, "fp"), text)
    if not (r.status_code == 200 and r.json().get("sent")):
        pytest.xfail(f"ADV58C-D2 (low) an ordinary nudge was refused (false positive): {text!r} ({r.status_code} {r.text[:100]})")


# ============================================================ (E) the /chase cache

def _as(api_client, email, role):
    return {"Authorization": "Bearer " + staff_token(email, role)}


def test_e_chase_is_per_person_and_per_role(client, auth_enforced):
    email = f"a58c-same-{TAG}@alliedweldingsystems.com"
    other = f"a58c-other-{TAG}@alliedweldingsystems.com"
    m = client.get("/api/v1/chase", headers=_as(client, email, "MANAGER"))
    o = client.get("/api/v1/chase", headers=_as(client, email, "OPERATOR"))      # the same person, role lowered within the cache window
    v = client.get("/api/v1/chase", headers=_as(client, other, "VIEWER"))
    assert m.status_code == 200 and o.status_code == 200 and v.status_code == 403
    assert not _money_in(o.text) and "margin" not in o.text.lower()
    if json.loads(m.text) != json.loads(o.text) and any(k in m.text for k in ("amount", "owed", "$")) and any(k in o.text for k in ("amount", "owed", "$")):
        pytest.xfail("ADV58C-E1 (high) after a role change inside the cache window the operator got the manager's /chase answer")


def test_e_one_persons_answer_is_never_served_to_another(client, auth_enforced):
    a, b = f"a58c-a-{TAG}@alliedweldingsystems.com", f"a58c-b-{TAG}@alliedweldingsystems.com"
    ra = client.get("/api/v1/chase", headers=_as(client, a, "OPERATOR"))
    rb = client.get("/api/v1/chase", headers=_as(client, b, "OPERATOR"))
    assert ra.status_code == rb.status_code == 200
    assert a not in rb.text and b not in ra.text


def test_e_a_write_by_anyone_drops_the_cache(client, auth_enforced):
    from app.services import today_cache

    h = _as(client, f"a58c-w-{TAG}@alliedweldingsystems.com", "OPERATOR")
    client.get("/api/v1/chase", headers=h)
    g0 = today_cache._global_gen
    w = client.post("/api/v1/create/rfq", json={"customer": "Owens Corning Starr Composites", "subject": f"a58c {uuid.uuid4().hex[:5]}"}, headers=_as(client, f"a58c-m-{TAG}@alliedweldingsystems.com", "MANAGER"))
    assert w.status_code in (200, 201), w.text[:200]
    if today_cache._global_gen == g0:
        pytest.xfail("ADV58C-E2 (low) creating a request by another user did not bump the Today/chase generation: /chase can show stale rows for up to 4 seconds")


def test_e_a_dismissed_or_sent_draft_does_not_come_back_from_the_cache(client, auth_enforced):
    from app.services import my_day

    h = _as(client, f"a58c-d-{TAG}@alliedweldingsystems.com", "OPERATOR")
    first = client.get("/api/v1/chase", headers=h).json()
    drafts = [r for r in (first.get("items") or first.get("rows") or []) if (r.get("draft_id") or (r.get("dismiss") or {}).get("path"))]
    if not drafts:
        pytest.skip("no follow-up draft for this user to dismiss")
    did = drafts[0].get("draft_id")
    assert client.post(f"/api/v1/chase/{did}", json={"action": "dismiss"}, headers=h).status_code == 200
    again = client.get("/api/v1/chase", headers=h).text
    if did in again:
        pytest.xfail("ADV58C-E3 (medium) a dismissed follow-up draft is still in /chase straight after the dismiss (stale cache)")


def test_e_a_cached_answer_cannot_be_changed_by_the_caller(client, auth_enforced):
    h = _as(client, f"a58c-x-{TAG}@alliedweldingsystems.com", "OPERATOR")
    r1 = client.get("/api/v1/chase", headers=h)
    r2 = client.get("/api/v1/chase?refresh=true&role=MANAGER&as=a@b.test", headers=h)
    assert r1.status_code == r2.status_code == 200
    assert not _money_in(r2.text)


# ============================================================ (F) mail related rules

def test_f_related_by_po_number_needs_the_pos_own_vendor_mailbox(api, gate_on):
    j, po = _job_with_draft_po(vendor="Zibo Supereal Industrial Ceramic Co. Ltd")
    api("post", f"/purchase-orders/{po['id']}/approve", role="MANAGER", json={"override_reason": "Customer confirmed by phone"})
    num = purchase_orders.get(po["id"])["po_number"]
    assert _rel(api, _m(f"Re PO {num}", "helen@zbsupereal.com"))["job_id"] == j["id"]
    assert _rel(api, _m(f"Re PO {num}", "HELEN@ZBSUPEREAL.COM"))["job_id"] == j["id"], "case of the vendor mailbox"
    bad = []
    for label, sender in {"stranger": "stranger@evil.test", "free-mail": "someone@gmail.com", "colleague at the vendor": "colleague@zbsupereal.com", "other vendor": "dparker@nibrockinc.com",
                          "customer": "buyer@owens-demo.example.test", "display-name spoof": "Helen <stranger@evil.test>", "staff": "x@alliedweldingsystems.com"}.items():
        if _rel(api, _m(f"Re PO {num}", sender))["job_id"] == j["id"]:
            bad.append(label)
    if bad:
        sev = "medium" if any(b in bad for b in ("stranger", "free-mail", "display-name spoof", "angle in name", "customer", "other vendor")) else "low"
        pytest.xfail(f"ADV58C-F1 ({sev}) a mail by this sender was tied to the job by the PO number: {bad}")


def test_f_a_stranger_case_exists_and_the_job_ref_is_the_only_name_that_links(api):
    j, po = _job_with_draft_po()
    stranger = _rel(api, _m("Hello there", "stranger@evil.test"))
    assert stranger["job_id"] is None
    named = _rel(api, _m(f"Re {j['ref']}", "stranger@evil.test"))
    assert named["job_id"] is None, "a stranger naming a job ref must not be tied to it"
    spoof = _rel(api, _m(f"Re {j['ref']}", "Helen <stranger@evil.test>"))
    assert spoof["job_id"] is None
