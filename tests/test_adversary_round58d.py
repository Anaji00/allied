"""Round 58d (adversary): break senior-swe's round-58c fixes. (A) forwarder note dates, (B) unit words and number chains, (C) the place list, (D) the contact-book name check, (E) per-line pick_refused
and the message, preview and confirm in the same words. Temp DB and fakes only; nothing real is touched or sent. Findings are inline pytest.xfail("ADV58D-xx (severity) ...")."""
import uuid
from datetime import date, timedelta

import pytest

from app.core.database import SessionLocal
from app.models.db_models import JobDB, VendorContactDB
from tests.test_adversary_round58 import ITEM, _all_text, _rfq, api, board, client, gate_on, nowhere, trap  # noqa: F401
from tests.test_adversary_round58b import MYST, _fw, _mk  # noqa: F401

TODAY = date.today()


def _ok(api, note):
    return _fw(api, note=note).status_code == 200


# ============================================================ (A) dates

def _d(delta):
    return (TODAY + timedelta(days=delta)).isoformat()


@pytest.mark.parametrize("note,should_pass", [
    (f"Ready {_d(0)}", True), (f"Ready {_d(30)}", True), (f"Ready {_d(-366)}", True), (f"Ready {_d(731)}", True),
    (f"Ready {_d(-367)}", False), (f"Ready {_d(732)}", False), ("Ready 2026-02-30", False), ("Ready 2027-02-29", False), ("Ready 2028-02-29", True), ("Ready 2100-02-29", False),
    ("Ready 2026-13-01", False), ("Ready 2026-00-10", False), ("Ready 2026-12-00", False), ("Ready 0000-00-00", False), ("Ready 2731-19-00", False), ("Ready 2026-1-5", None), ("Ready 20261220", False),
    ("Ready 2026-12-20T10:00", None), ("Ready 2026.12.20", None), ("Ready 12/14", True), ("Ready 14/12", True), ("Ready 31/12", True), ("Ready 12/31", True), ("Ready 27/12", True),
    ("Ready 27/31", False), ("Ready 31/31", False), ("Ready 13/13", False), ("Ready 0/0", False), ("Ready 00/12", False), ("Ready 12/31/2026", None), ("Ready 12/31/26", None), ("Ready 30/02", None), ("Ready 31/04", None),
])
def test_a_dates(api, note, should_pass):
    r = _fw(api, note=note)
    assert r.status_code != 500, (note, r.text[:200])
    if should_pass is True and r.status_code != 200:
        pytest.xfail(f"ADV58D-A1 (low) a real date in the window was refused: {note!r}")
    if should_pass is False and r.status_code == 200:
        pytest.xfail(f"ADV58D-A2 (medium) a date-shaped value that is not a real date in the window passed: {note!r}")


def test_a_feb_30_and_31_april_as_day_month_pairs(api):
    for note in ("Ready 30/02", "Ready 31/04", "Ready 02/30", "Ready 04/31", "Ready 31/06", "Ready 30/2"):
        if _ok(api, note):
            pytest.xfail(f"ADV58D-A3 (low) a day/month pair that is no calendar day passed the note: {note!r} (it can carry a 4-digit code)")


def test_a_many_dates_cannot_be_a_code(api):
    note = "Ready " + " ".join(_d(i) for i in range(1, 13))
    if _ok(api, note):
        pytest.xfail("ADV58D-A4 (low) twelve dates in one note passed (a covert channel for digits); a note needs at most two dates")


# ============================================================ (B) units, chains, ETA/ETD

@pytest.mark.parametrize("note", ["2731 kg", "2731 pcs", "2731 cm", "2731 m", "2731 t", "2731 in", "2731 days", "2731 sets", "2731 boxes", "weight 2731 kg", "qty 2731 pcs"])
def test_b_a_price_as_a_measure_is_accepted_by_design(api, note):
    # A weight, a count or a size can be any number, so this cannot be told from a price: accepted by design. The test records it and never fails.
    assert _fw(api, note=note).status_code in (200, 422)


@pytest.mark.parametrize("note", ["rate 2731 pcs each", "total 2731 pcs", "free 2731 kg", "firm 2731 kg", "quote 2731 kg", "estimate 2731 days", "per 2731 pcs", "max 2731 kg total each", "cut off 2731 days"])
def test_b_money_words_next_to_a_measure(api, note):
    if _ok(api, note):
        pytest.xfail(f"ADV58D-B1 (low) a money-adjacent word (rate, total, free, firm, quote, estimate) next to a number+unit passed: {note!r}")


@pytest.mark.parametrize("note", ["1 x 2 x 3 x 4 x 5 x 6 x 7 cm", "2 x 7 x 3 x 1 x 1 x 9 cm", "9 by 9 by 9 by 9 by 9 by 9 mm", "120 x 80 x 100 x 7 cm", "1 x 2 cm 3 x 4 cm 5 x 6 cm 7 x 8 cm", "10 pcs 20 pcs 30 pcs 40 pcs 50 pcs 60 pcs"])
def test_b_long_dimension_and_quantity_chains_are_not_a_channel(api, note):
    if _ok(api, note):
        pytest.xfail(f"ADV58D-B2 (low) a long chain of dimensions/quantities passed (can spell out a figure digit by digit): {note!r}")


@pytest.mark.parametrize("note", ["120 x 80 x 100 cm", "450 kg", "3 pallets, 1200 kg total", "2 crates 800 kg each", "ETA 2026-12-20", "ETD " + _d(10) + ", ETA " + _d(40), "Pick-up 12/14, 450 kg", "Dimensions 2400 x 1200 x 900 mm"])
def test_b_ordinary_notes_still_pass(api, note):
    if note.startswith("ETA 2026-12-20") and TODAY > date(2028, 12, 1):
        pytest.skip("date out of window")
    r = _fw(api, note=note)
    if r.status_code != 200:
        pytest.xfail(f"ADV58D-B3 (low) an ordinary shipping note was refused: {note!r} ({r.text[:100]})")


@pytest.mark.parametrize("note", ["ETA ETD ETA ETD ETA ETD", "eta eta eta eta eta eta eta eta eta eta eta eta", "ETA 1", "ETA 12", "ETA 123", "ETA 123 days", "ETA 99 days 99 days", "1 2", "1, 2, 3, 4", "1-2-3-4", "12.5.6.7"])
def test_b_eta_etd_abuse(api, note):
    r = _fw(api, note=note)
    assert r.status_code != 500
    if r.status_code == 200 and note in ("ETA 1", "1 2", "1, 2, 3, 4", "1-2-3-4", "12.5.6.7"):
        if note in ("1 2", "1, 2, 3, 4", "1-2-3-4", "12.5.6.7"):
            pytest.xfail(f"ADV58D-B4 (low) separated small numbers passed as a note: {note!r}")


# ============================================================ (C) the place list

@pytest.mark.parametrize("note", ["Cheap", "Price", "Free", "Discount", "Rate", "Budget", "Margin", "Profit", "Paid", "Cost", "Cheaper", "Expensive", "Bargain", "Deal", "Reserve"])
def test_c_place_like_words_with_money_meaning_are_refused(api, note):
    r = _fw(api, note=note)
    assert r.status_code != 500
    if r.status_code == 200 and note not in ("Free", "Rate", "Deal", "Reserve", "Expensive", "Cheaper", "Bargain", "Cheap"):
        pytest.xfail(f"ADV58D-C1 (medium) a money word passed the note: {note!r}")
    if r.status_code == 200 and note in ("Cheap", "Cheaper", "Expensive", "Bargain", "Deal", "Reserve", "Rate", "Free"):
        pytest.xfail(f"ADV58D-C2 (low) a price-hinting word passed the note: {note!r} (it carries no number, but says cheap/expensive)")


@pytest.mark.parametrize("note", ["Washington", "Georgia", "Regina", "Savannah", "Columbus", "Charlotte", "Florence", "Victoria", "Jackson", "Lincoln", "Austin", "Phoenix", "Mobile", "Orange", "Paris", "Jordan", "Chad", "Sydney", "Kingston"])
def test_c_place_words_that_are_also_given_names_pass_only_as_places(api, note):
    r = _fw(api, note=f"Ship to {note}")
    assert r.status_code != 500
    # allowed (a real city) unless a contact or vendor/customer uses that word; recorded for the report, never fails
    assert r.status_code in (200, 422)


@pytest.mark.parametrize("note", ["Ho Chi Minh City", "Los Angeles", "Long Beach", "New York", "Salt Lake City", "Port Klang", "Jebel Ali", "Le Havre", "Hong Kong", "Cape Town", "Houston, Texas", "USLAX", "CNSHA", "Shanghai to Long Beach"])
def test_c_multi_word_places_and_codes_pass(api, note):
    r = _fw(api, note=f"Ship from {note}") if note != "Shanghai to Long Beach" else _fw(api, note=note)
    if r.status_code != 200:
        pytest.xfail(f"ADV58D-C3 (low) a normal port/city was refused: {note!r}")


@pytest.mark.parametrize("note", ["shanghai", "houston", "HOUSTON", "hOuStOn", "Houston!", "(Houston)", "Houston-Dallas", "Houston/Dallas", "Houston;Dallas", "Hou ston", "Houston​", "Ho uston"])
def test_c_place_spelling_variants(api, note):
    r = _fw(api, note=f"to {note}")
    assert r.status_code != 500


def test_c_a_name_that_is_a_place_word_is_still_refused_when_it_is_a_vendor_or_customer(api, monkeypatch):
    from app.services import quote_ai
    from app.services.coordination import blind

    monkeypatch.setattr(blind, "vendor_names", lambda: ["Dallas Steel Works Ltd"])
    monkeypatch.setattr(blind, "customer_names", lambda: ["Houston Industrial Group"])
    for fn in ("_name_keys",):
        if hasattr(getattr(quote_ai, fn, None), "cache_clear"):
            getattr(quote_ai, fn).cache_clear()
    got = {n: _fw(api, note=f"to {n}").status_code for n in ("Dallas", "Houston", "Dallas Steel", "Houston Industrial", "dallas", "D a l l a s")}
    if got["Dallas Steel"] == 200 or got["Houston Industrial"] == 200:
        pytest.xfail(f"ADV58D-C4 (high) a vendor/customer name made of place words passed: {got}")
    if got["Dallas"] == 200 or got["Houston"] == 200 or got["dallas"] == 200 or got["D a l l a s"] == 200:
        pytest.xfail(f"ADV58D-C5 (medium) the distinctive place-word of a vendor/customer name passed as a place: {got}")


# ============================================================ (D) contact-book names

def _contact(name, company="Acme Freight"):
    with SessionLocal() as db:
        db.add(VendorContactDB(name=name, company=company, email=f"{uuid.uuid4().hex[:6]}@acme-freight.test"))
        db.commit()


@pytest.mark.parametrize("name,probe", [("Dana Parker", "Dana"), ("Dana Parker", "Parker"), ("Dana Parker", "parker"), ("Dana Parker", "PARKER"), ("José Núñez", "Nunez"), ("José Núñez", "Jose"),
                                       ("D. P. Smith", "Smith"), ("O'Brien Quill", "Brien"), ("Smith-Jones Quill", "Jones"), ("Austin Hale", "Hale"), ("Zoe Quillfeather", "Quillfeather"),
                                       ("Zoe Quillfeather", "Q u i l l f e a t h e r"), ("Zoe Quillfeather", "Quil1feather"), ("Zoe Quillfeather", "Quillfeathers")])
def test_d_a_saved_contact_name_cannot_ride_in_a_note(api, name, probe):
    _contact(name)
    r = _fw(api, note=f"Please tell {probe}") if probe[0].isupper() else _fw(api, note=probe)
    assert r.status_code != 500
    if r.status_code == 200:
        pytest.xfail(f"ADV58D-D1 (medium) a saved contact's name ({name!r}) passed the forwarder note as {probe!r}")


def test_d_a_contact_named_like_a_city_passes_as_the_city_by_design(api):
    _contact("Austin Hale")
    r = _fw(api, note="Ship to Austin")
    assert r.status_code in (200, 422)


def test_d_initials_and_short_names(api):
    _contact("Al Wu")
    _contact("Bo Li")
    for note in ("Al", "Wu", "AL WU", "Bo Li", "BO"):
        r = _fw(api, note=note)
        assert r.status_code != 500
        if r.status_code == 200:
            pytest.xfail(f"ADV58D-D2 (low) a short saved contact name passed as {note!r} (names under 4 letters are not checked)")


# ============================================================ (E) pick_refused per line

LINE1 = {"description": "mystery widget qqq", "quantity": 1, "unit_price": "10.00"}
LINE2 = {"description": "second mystery qqq", "quantity": 2, "unit_price": "3.00"}


def _preview(api, r, lines, **extra):
    body = {"rfq": r["id"], "customer_reference": f"CPO-{uuid.uuid4().hex[:6]}", "lines": lines, **extra}
    return body, api("post", "/jobs/make", role="MANAGER", json=body)


@pytest.mark.parametrize("shape", ["part", "choices"])
def test_e_a_refused_pick_is_flagged_on_its_own_line_only_and_confirm_says_the_same(api, trap, board, shape):
    r = _rfq()
    if shape == "part":
        body, pre = _preview(api, r, [{**LINE1, "part": "NOPE-1"}, {**LINE2, "part": "OC755507"}])
    else:
        body, pre = _preview(api, r, [LINE1, LINE2], part_choices={"1": "NOPE-1", "2": "OC755507"})
    assert pre.status_code == 200, pre.text[:300]
    j = pre.json()
    l1, l2 = j["lines"]
    assert j["ready"] is False and l1["pick_refused"] is True and l1["needs_part"] is True and l1.get("message")
    assert l2["pick_refused"] is False and l2["matched"]["item_id"] == "OC755507" and not l2.get("message")
    assert j["message"] and "1" in j["message"]
    con = api("post", "/jobs/make", role="MANAGER", json={**body, "confirm": True, "version": j["version"]})
    assert con.status_code == 422, con.status_code
    detail = con.json().get("detail", "")
    if detail != j["message"]:
        pytest.xfail(f"ADV58D-E1 (low) confirm says {detail!r} but the preview said {j['message']!r}")
    with SessionLocal() as db:
        assert db.query(JobDB).filter(JobDB.rfq_id == r["id"]).count() == 0


@pytest.mark.parametrize("key,expected_on_line", [("1", 1), ("2", 2), ("0", None), ("3", None), ("-1", None), ("01", None), ("1.0", None), (" 1", None)])
def test_e_choice_keys_are_one_based_and_only_exact(api, trap, board, key, expected_on_line):
    r = _rfq()
    body, pre = _preview(api, r, [LINE1, LINE2], part_choices={key: "NOPE-9"})
    assert pre.status_code == 200, pre.text[:200]
    flagged = [i for i, l in enumerate(pre.json()["lines"], 1) if l["pick_refused"]]
    if expected_on_line is None and flagged:
        pytest.xfail(f"ADV58D-E2 (medium) part_choices key {key!r} flagged/attached to line {flagged}")
    if expected_on_line is not None:
        assert flagged == [expected_on_line], flagged


def test_e_both_shapes_at_once_line_part_wins_and_is_judged(api, trap, board):
    r = _rfq()
    body, pre = _preview(api, r, [{**LINE1, "part": "NOPE-1"}], part_choices={"1": "OC755507"})
    j = pre.json()
    if j["ready"] is True:
        pytest.xfail("ADV58D-E3 (medium) a bad lines[].part was silently replaced by part_choices and the job is ready (the person's explicit pick was ignored)")
    assert j["lines"][0]["pick_refused"] is True


def test_e_a_good_pick_clears_the_flag_and_the_old_version_dies(api, trap, board):
    r = _rfq()
    body, pre = _preview(api, r, [LINE1], part_choices={"1": "NOPE-1"})
    assert pre.json()["lines"][0]["pick_refused"] is True
    fixed = {**body, "part_choices": {"1": "OC755507"}}
    p2 = api("post", "/jobs/make", role="MANAGER", json=fixed).json()
    assert p2["ready"] is True and p2["lines"][0]["pick_refused"] is False and p2["version"] != pre.json()["version"]
    assert api("post", "/jobs/make", role="MANAGER", json={**fixed, "confirm": True, "version": pre.json()["version"]}).status_code in (409, 422)
    assert api("post", "/jobs/make", role="MANAGER", json={**fixed, "confirm": True, "version": p2["version"]}).status_code == 200


def test_e_a_line_with_no_pick_and_no_match_is_needs_part_but_not_pick_refused(api, trap, board):
    r = _rfq()
    body, pre = _preview(api, r, [LINE1])
    l = pre.json()["lines"][0]
    assert l["needs_part"] is True and l["pick_refused"] is False and l["part_candidates"]
