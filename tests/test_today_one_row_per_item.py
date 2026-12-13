"""Today shows an item once: every row carries item_key and open_link, the waiting-on-others numbers are counted from the same de-duplicated list, and the chase boxes never repeat an item.
Temporary database; every source is faked; nothing is sent."""
from types import SimpleNamespace

from app.config import settings
from app.services import my_day, reorder_reminders
from app.services.assistant import agent
from app.services.coordination import ball

USER = {"email": "ops.today@alliedweldingsystems.com", "role": "MANAGER"}


def _holder(item_type, ref, name="KWS", days=12, level=0, person="someone.else@alliedweldingsystems.com"):
    return {"item_type": item_type, "item_ref": ref, "ball_with": "vendor", "ball_name": name, "ball_person": person, "ball_label": "Vendor", "resolved": False, "days_waiting": days,
            "label": f"{name} {item_type} {ref}", "note": "a reply", "level": level, "overdue": False}


def test_a_key_is_read_from_where_a_row_opens():
    k = my_day.key_from_link
    assert k("/orders?kind=po&ref=12") == "po:12" and k("/orders?kind=rfq&ref=RFQ-2026-0001") == "rfq:RFQ-2026-0001" and k("/orders?kind=so&ref=9001") == "order:9001"
    assert k("/jobs/JOB-2026-0003") == "job:JOB-2026-0003" and k("/jobs?shipment=7") == "shipment:7" and k("/inbox") is None and k(None) is None


def test_an_item_that_needs_you_is_not_shown_again_as_waiting_on_others():
    rows = [{"id": "draft:a", "kind": "draft", "item_key": "po:5"}, {"id": "ball:po:5", "kind": "ball", "item_key": "po:5"}, {"id": "ball:rfq:9", "kind": "ball", "item_key": "rfq:9"},
            {"id": "ball:rfq:9b", "kind": "ball", "item_key": "rfq:9"}, {"id": "mention:1", "kind": "mention", "item_key": "po:5"}, {"id": "note:1", "kind": "note", "item_key": None}]
    ids = [r["id"] for r in my_day._one_per_item(rows)]
    assert ids == ["draft:a", "ball:rfq:9", "mention:1", "note:1"]                       # the ball row for po:5 is gone; one of the two rfq:9 rows; a mention is about a comment and stays


def test_the_waiting_numbers_are_counted_from_the_same_list_the_screen_shows(monkeypatch):
    monkeypatch.setattr(ball, "list_open", lambda *a, **k: [_holder("rfq", "RFQ-1", days=settings.BALL_NUDGE_DAYS + 3, level=2), _holder("rfq", "RFQ-1", days=2),
                                                            _holder("rfq", "RFQ-2", days=settings.BALL_NUDGE_DAYS + 1), _holder("rfq", "RFQ-3", days=1)])
    out = my_day.items(USER)
    balls = [r for r in out["items"] if r["kind"] == "ball"]
    w = out["waiting_on_others"]
    assert len(balls) == 3 and w["open"] == len(balls)                                   # four holders, but RFQ-1 is one item: counted once, like the list
    assert w["late"] == sum(1 for r in balls if r["age_days"] >= settings.BALL_NUDGE_DAYS) == 2
    assert w["escalated"] == sum(1 for r in balls if r["ball_with"]["level"] >= 2) <= w["late"]
    assert all(r["item_key"] and r["open_link"] for r in balls)


def test_the_chase_rows_each_have_a_key_and_an_item_is_never_chased_twice(monkeypatch):
    monkeypatch.setattr(agent, "pending", lambda user: [])
    monkeypatch.setattr(ball, "list_open", lambda *a, **k: [_holder("rfq", "RFQ-7", days=30), _holder("rfq", "RFQ-7", days=9), _holder("po", "55", name="Zibo", days=20)])
    monkeypatch.setattr(my_day, "items", lambda user: {"items": []})
    out = my_day.chase(USER)
    keys = [r["item_key"] for r in out["items"]]
    assert sorted(keys) == ["po:55", "rfq:RFQ-7"] and all(r["open_link"] for r in out["items"])
    assert next(r for r in out["items"] if r["item_key"] == "rfq:RFQ-7")["days_waiting"] == 30          # the longest wait is the one kept


def test_a_chase_row_for_an_item_already_above_is_left_out_unless_it_carries_a_draft(monkeypatch):
    monkeypatch.setattr(agent, "pending", lambda user: [])
    monkeypatch.setattr(ball, "list_open", lambda *a, **k: [_holder("rfq", "RFQ-8"), _holder("rfq", "RFQ-9")])
    monkeypatch.setattr(my_day, "items", lambda user: {"items": [{"kind": "ball", "item_key": "rfq:RFQ-8"}]})
    out = my_day.chase(USER)
    assert [r["item_key"] for r in out["items"]] == ["rfq:RFQ-9"] and out["already_above"] == 1


def test_the_reorder_boxes_carry_a_key_and_a_link():
    eq = SimpleNamespace(customer_id="C1", customer_name="Acme", plant_location="Plant 1", days_remaining=5, equipment_tag="T1", component_name="Liner", suggested_replacement_sku="X1", projected_replacement_date="2027-01-01",
                         estimated_wear_pct=80, alert_level="HIGH", lifespan_basis="history", lifespan_basis_detail="", last_service_order="S1")
    out = reorder_reminders.due(engine=SimpleNamespace(get_predictive_equipment=lambda cid: [eq]))
    assert out["plants"][0]["item_key"] == "reorder:C1:Plant 1" and out["plants"][0]["open_link"].startswith("/accounts/")


def test_the_everyone_totals_cover_every_holder_once_per_item_and_by_kind_adds_up(monkeypatch):
    mine = "op.today@alliedweldingsystems.com"
    rows = [_holder("rfq", "RFQ-1", days=settings.BALL_NUDGE_DAYS + 2, level=2), _holder("rfq", "RFQ-1", days=1), _holder("rfq", "RFQ-2", name="Zibo"), _holder("job", "JOB-9", name="Allied", days=1),
            {**_holder("rfq", "RFQ-3", name="Allied", days=settings.BALL_NUDGE_DAYS + 1), "ball_with": "us", "ball_label": "Us"}]
    monkeypatch.setattr(ball, "list_open", lambda scope="all", *a, **k: rows if scope == "all" else [])        # the operator owns none of them
    out = my_day.items({"email": mine, "role": "OPERATOR"})
    assert out["waiting_on_others"]["open"] == 0                                                              # their own ball rows only
    w = out["waiting_everyone"]
    assert w["open"] == 4 and sum(k["count"] for k in w["by_kind"]) == w["open"] and w["late"] == 3 and w["escalated"] == 1
    assert {k["kind"]: k["count"] for k in w["by_kind"]} == {"vendor": 3, "us": 1}
    assert sum(h["count"] for h in w["by_holder"]) == w["open"]


def test_an_operator_is_not_given_the_add_vendor_action_and_is_told_who_to_ask(monkeypatch):
    from app.services import vendor_price_request as vpr

    op = vpr._no_address("Nowhere Fabrication", "buyer@nowhere.test", {"role": "OPERATOR"})
    assert "action" not in op and op["needs_email"] is True and op["ask_a_manager"]["who"] and op["typed_email"] == "buyer@nowhere.test"
    mgr = vpr._no_address("Nowhere Fabrication", "", {"role": "MANAGER"})
    assert mgr["action"]["path"] == "/api/v1/vendor-list/add" and mgr["needs_email"] is True and mgr["ask_a_manager"] is None


def _alert(i, title, sev="high", days=1, key="rfq:R1"):
    return {"id": f"alert:{i}", "kind": "alert", "sentence": title, "reason": "An urgent alert for you", "severity": sev, "age_days": days, "item_key": key, "primary_action": {}, "other_actions": []}


def test_alerts_about_one_item_are_one_row_with_a_count_and_one_dismiss_all():
    rows = [_alert(1, "Port delay at Houston", "normal", 2), _alert(2, "Port delay at Houston", "high", 1), _alert(3, "Port delay at Houston (2)", "high", 5), _alert(4, "Another item", key="rfq:R2")]
    out = my_day._collapse_alerts(rows)
    top = next(r for r in out if r["item_key"] == "rfq:R1")
    assert len(out) == 2 and top["count"] == 3 and top["id"] == "alert:3" and "3 alerts" in top["reason"]
    assert top["other_actions"][-1]["body"] == {"ids": ["3", "2", "1"]} or sorted(top["other_actions"][-1]["body"]["ids"]) == ["1", "2", "3"]


def test_alerts_with_no_item_but_the_same_words_are_collapsed_too():
    rows = [_alert(i, f"Rate limit reached {i} times", key=None) for i in (1, 2, 3)]
    assert len(my_day._collapse_alerts(rows)) == 1


def test_many_add_rfq_to_the_board_drafts_become_one_row_with_one_approve():
    def d(i, age):
        return {"id": f"draft:{i}", "kind": "draft", "tool": "add_rfq_to_monday", "draft_id": f"a{i}", "draft_version": f"v{i}", "age_days": age, "severity": "normal", "item_key": None}
    other = {"id": "draft:x", "kind": "draft", "tool": "send_email", "draft_id": "x", "age_days": 1, "severity": "normal", "item_key": None}
    out = my_day._batch_board_adds([d(1, 3), d(2, 9), d(3, 1), other])
    batch = next(r for r in out if r["id"] == "draft:batch:add_rfq_to_monday")
    assert len(out) == 2 and batch["sentence"] == "Add 3 RFQs to the Open RFQs board" and batch["age_days"] == 9 and batch["count"] == 3
    body = batch["primary_action"]["body"]
    assert body["confirm"] is True and body["ids"] == ["a1", "a2", "a3"] and body["versions"]["a2"] == "v2"
    assert len(my_day._batch_board_adds([d(1, 3), other])) == 2                     # one stays as it is


def test_waiting_everyone_lists_exactly_what_it_counts_and_separates_waiting_long_from_past_due(monkeypatch):
    from app.services import lateness

    monkeypatch.setattr(ball, "list_open", lambda *a, **k: [_holder("rfq", "RFQ-1", days=settings.BALL_NUDGE_DAYS + 4), dict(_holder("vendor_job", "77", name="Granite Works", days=settings.BALL_NUDGE_DAYS + 2), note="Not shipped yet"),
                                                            dict(_holder("rfq", "RFQ-2", days=1), ball_with="us", ball_label="Us")])
    monkeypatch.setattr(lateness, "for_vendor_jobs", lambda: {})                 # Granite's promise is in the future: waiting long, not past its date
    w = my_day.waiting_everyone()
    assert w["open"] == 3 == len(w["items"]) == w["items_total"] and w["late"] == w["waiting_long"] == 2 and w["past_due"] == 0
    g = next(i for i in w["items"] if i["item_ref"] == "77")
    assert g["holder"] == "Granite Works" and g["waiting_for"] == "Not shipped yet" and g["past_due"] is False
    monkeypatch.setattr(lateness, "for_vendor_jobs", lambda: {77: {"days_late": 3}})
    assert my_day.waiting_everyone()["past_due"] == 1


def test_a_quote_alert_seen_through_the_request_and_through_its_job_is_one_row():
    from app.services.coordination import jobs, rfqs
    from tests.test_adversary_po import BOSS

    r = rfqs.create({"customer": "Twice Co", "subject": "wear plates", "items": [{"description": "plate", "quantity": 1}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)

    def a(i, title, link, sev="high"):
        return {"id": f"alert:{i}", "kind": "alert", "sentence": title, "reason": "x", "severity": sev, "age_days": i, "item_key": None, "open_link": link, "primary_action": {}, "other_actions": []}

    rows = [a(1, f"Quote overdue: {r['number']} Twice Co", f"/rfqs?id={r['id']}"), a(2, "Quote overdue: wear plates for Twice Co", f"/jobs/{j['ref']}", "normal"),
            a(3, "Port delay", "/jobs/OTHER-1")]
    out = my_day._collapse_alerts(rows)
    assert len(out) == 2 and sorted(r_["id"] for r_ in out) == ["alert:1", "alert:3"] and next(r_ for r_ in out if r_["id"] == "alert:1")["count"] == 2


def test_an_overdue_alert_the_new_request_row_and_its_job_are_one_quote_one_row_keeping_take_it_and_reply():
    from app.services.coordination import jobs, rfqs
    from tests.test_adversary_po import BOSS

    r = rfqs.create({"customer": "Merge Co", "subject": "wear plates", "items": [{"description": "plate", "quantity": 1}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)

    def row(kind, i, sentence, link, key, sev="normal", days=1):
        return {"id": f"{kind}:{i}", "kind": kind, "sentence": sentence, "reason": "x", "severity": sev, "age_days": days, "age": "d", "item_key": key, "link": link, "open_link": link,
                "primary_action": {"label": "Take it and reply" if kind == "rfq" else "Open"}, "other_actions": []}

    rows = [row("alert", "8", "Quote overdue: wear plates for Merge Co", f"/rfqs?id={r['id']}", None, "critical", 6),
            row("rfq", r["id"], f"New quote request {r['number']} from Merge Co", f"/orders?kind=rfq&ref={r['number']}", f"rfq:{r['number']}"),
            row("ball", "x", "Wear plates is with us", f"/jobs/{j['ref']}", f"job:{j['ref']}", "normal", 2),
            row("alert", "9", "Unrelated port delay", "/shipments", None, "warning")]
    out = my_day._merge_quote_rows(rows)
    assert [r_["id"] for r_ in out] == [f"rfq:{r['id']}", "ball:x", "alert:9"]          # the waiting (ball) row is a different kind of row and stays
    top = out[0]
    assert top["count"] == 2 and top["primary_action"]["label"] == "Take it and reply" and top["severity"] == "critical" and top["age_days"] == 6 and len(top["also"]) == 1


def test_a_chase_draft_made_from_the_chase_row_shows_that_row_as_drafted_and_the_above_rows_are_listed(monkeypatch):
    from app.core.database import SessionLocal
    from app.models.db_models import AssistantActionDB

    with SessionLocal() as db:
        a = AssistantActionDB(user_email=USER["email"], user_role=USER["role"], tool="send_email", summary="Send email to q@v.test\nSubject: Re: PO 1",
                              args={"to": "q@v.test", "subject": "Re: PO 1", "body": "hi", "_audience": "vendor", "_vendor_job_id": 77}, status="PENDING")
        db.add(a)
        db.commit()
        did = a.id
    h = _holder("vendor_job", "77", name="Zibo", days=12)
    h["ball_with"] = "vendor"
    monkeypatch.setattr(ball, "list_open", lambda *a, **k: [h, _holder("rfq", "RFQ-8")])
    monkeypatch.setattr(my_day, "items", lambda user: {"items": [{"kind": "ball", "item_key": "rfq:RFQ-8"}]})
    out = my_day.chase(USER)
    row = next(r for r in out["items"] if r["id"] == "ball:vendor_job:77")
    assert row["draft_id"] == did and row["kind"] == "chase" and row["send"]["path"] == f"/api/v1/chase/{did}" and row.get("chase") is None       # Drafted: send/dismiss, no second Chase button
    assert out["with_draft"] == 1 and out["already_above"] == 1 and [r["item_key"] for r in out["above_items"]] == ["rfq:RFQ-8"]
    assert my_day.chase_decide(did, "dismiss", USER)["draft_id"] == did                                    # the same route decides it
