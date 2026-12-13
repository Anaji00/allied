"""Every Today / Chase row opens a real page for its record. Temp DB."""
from tests.test_adversary_round55 import api, client, po_limit  # noqa: F401


def test_every_row_opens_a_real_page_for_its_record(api, po_limit):
    import re

    from app.services import my_day

    api("post", "/rfqs", json={"customer": "Link Co", "subject": "open link", "items": [{"description": "x", "quantity": 1}]})
    mgr = {"email": api.email("MANAGER"), "role": "MANAGER"}
    day = my_day.items(mgr)["items"] + my_day.chase(mgr)["items"]
    ok = re.compile(r"^(/rfqs\?id=\d+|/jobs/[A-Z0-9-]+(\?.*)?|/jobs\?shipment=.+|/orders\?kind=(po|so)&ref=.+|/vendors|/projects|/boards|/alerts.*|/inbox|/ball.*|/contacts.*|/mine.*|/chase.*|/rfqs.*|/conversations.*|/shipments.*|/|/jobs)$")
    bad = [(r["id"], r.get("open_link")) for r in day if r.get("open_link") and not ok.match(str(r["open_link"]))]
    assert not bad, bad[:5]
    assert not any(str(r.get("open_link") or "").startswith("/orders?kind=rfq") for r in day)       # a quote request never opens the Orders list


def test_every_kind_of_approval_row_opens_the_record_it_is_about(api, po_limit, monkeypatch):
    """The draft purchase order to approve, the approved-but-not-sent one, and any other approval row on Today: its open_link opens that very record (a PO by the same /book call the page makes, a job by its page)."""
    from app.config import settings
    from app.core.database import SessionLocal
    from app.models.db_models import PurchaseOrderDB
    from app.services import my_day
    from tests.test_po_one_click import _draft_po

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    _, draft_id = _draft_po(api)
    _, stuck_id = _draft_po(api)
    with SessionLocal() as db:                                                      # approved, but the email did not go out
        p = db.get(PurchaseOrderDB, stuck_id)
        p.status, p.po_number = "APPROVED", "9988776"
        p.revision_marks = {"send_queued": {"reason": "email is off"}}
        db.commit()
    mgr = {"email": api.email("MANAGER"), "role": "MANAGER"}
    rows = [r for r in my_day.items(mgr)["items"] if r.get("kind") == "approval"]
    by_id = {r["id"]: r for r in rows}
    assert f"approval:po:{draft_id}" in by_id and f"approval:po-send:{stuck_id}" in by_id, sorted(by_id)
    assert by_id[f"approval:po:{draft_id}"]["open_link"].endswith(f"ref=draft-{draft_id}")
    assert by_id[f"approval:po-send:{stuck_id}"]["open_link"].endswith(f"ref=id-{stuck_id}")
    for r in rows:
        link = r["open_link"] if r.get("open_link") else r["link"]
        if "kind=po&ref=" in link:
            body = api("get", "/book", role="MANAGER", params={"area": "orders", "kind": "po", "ref": link.split("ref=", 1)[1]}).json()
            assert len(body["rows"]) == 1, (r["id"], link)
            assert body["rows"][0]["link"] == link or body["rows"][0]["ref"] == link.split("ref=", 1)[1], (r["id"], link, body["rows"][0]["ref"])
        elif link.startswith("/jobs/"):
            assert api("get", link, role="MANAGER").status_code == 200, (r["id"], link)
        else:
            assert link in ("/inbox",), (r["id"], link)                              # a drafted email is decided in the inbox
