"""GET /search also finds customers, parts and mail (staff only), and every hit carries kind, label, link and snippet. Temp database; nothing leaves the app."""
import uuid
from datetime import datetime, timezone

from app.core.database import SessionLocal
from app.models.db_models import MailLogDB
from tests.conftest import staff_token


def _h(role):
    return {"Authorization": f"Bearer {staff_token(f'se-{role.lower()}@alliedweldingsystems.com', role)}"}


def test_mail_is_found_by_subject_with_a_short_snippet_and_every_hit_has_the_search_box_fields(client, auth_enforced):
    word = f"zxqmail{uuid.uuid4().hex[:8]}"
    with SessionLocal() as db:
        db.add(MailLogDB(message_id=f"<{uuid.uuid4().hex}@t>", folder="INBOX", sender="buyer@example.test", sender_name="Buyer", subject=f"Quote for {word}", direction="in", category="rfq",
                         outcome="LOGGED_ONLY", needs_action=False, summary="X" * 400, received_at=datetime.now(timezone.utc)))
        db.commit()
    out = client.get("/api/v1/search", params={"q": word}, headers=_h("OPERATOR")).json()
    mail = [g for g in out["groups"] if g["type"] == "mail"][0]["hits"]
    assert len(mail) == 1 and mail[0]["kind"] == "mail" and word in mail[0]["label"] and mail[0]["link"].startswith("/inbox") and len(mail[0]["snippet"]) <= 160
    assert "X" * 150 not in str(out)                                                    # never the whole message, only a short snippet
    for g in out["groups"]:
        for h in g["hits"]:
            assert h["kind"] and h["label"] and "link" in h and "snippet" in h
    viewer = client.get("/api/v1/search", params={"q": word}, headers=_h("VIEWER")).json()
    assert not [g for g in viewer["groups"] if g["type"] in ("mail", "customer", "part")]


def test_customers_and_parts_from_the_master_lists_are_found_for_staff(client, auth_enforced):
    from app.core.container import get_entity_matcher

    m = get_entity_matcher()
    cust = next(iter(m.customers_cache.values()))
    name = next(v for k, v in cust.items() if v and "name" in k.lower())
    out = client.get("/api/v1/search", params={"q": name[:12]}, headers=_h("OPERATOR")).json()
    cg = [g for g in out["groups"] if g["type"] == "customer"]
    assert cg and cg[0]["hits"][0]["link"].startswith("/contacts/customer:")
    item_id = next(iter(m.items_cache))
    out = client.get("/api/v1/search", params={"q": item_id}, headers=_h("OPERATOR")).json()
    pg = [g for g in out["groups"] if g["type"] == "part"]
    assert pg and any(h["ref"] == item_id for h in pg[0]["hits"])
    assert "unit_cost" not in str(pg) and "price" not in str(pg).lower()
