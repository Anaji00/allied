"""One staged-change count: Today's brief, the boards page and Admin health show the same number. Temp DB only (rows are test rows; nothing is pushed)."""
from app.core.database import SessionLocal
from app.models.db_models import MondayChangeDB
from tests.conftest import staff_token
from tests.test_adversary_po import BOSS


def _h():
    return {"Authorization": "Bearer " + staff_token(BOSS["email"], "MANAGER")}


def test_today_boards_and_admin_agree_on_staged_changes(client, auth_enforced):
    with SessionLocal() as db:
        base = db.query(MondayChangeDB).filter(MondayChangeDB.status == "STAGED").count()
        for i, st in enumerate(("STAGED", "STAGED", "STAGED", "PUSHED", "SKIPPED")):
            db.add(MondayChangeDB(kind="update_columns", board_id="999001", item_id=str(i), summary=f"test {i}", status=st, dedupe_key=f"t{i}"))
        db.commit()
    want = base + 3
    from app.services import monday_push

    assert monday_push.staged_counts()["total"] == want and monday_push.status()["staged"] == want
    brief = client.get("/api/v1/today/brief?view=manager", headers=_h()).json()
    card = next(c for c in brief["cards"] if c["key"] == "staged_changes")
    health = client.get("/api/v1/admin/health", headers=_h()).json()
    item = next(i for i in health["items"] if i["key"] == "staged_changes")
    strip = client.get("/api/v1/boards/status", headers=_h()).json()
    assert card["count"] == want == strip["staged_changes"]
    assert str(want) in item["text"]
    assert monday_push.staged_counts()["by_board"]["999001"] == 3
