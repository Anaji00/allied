"""The monday-to-jobs mirror: managers only, preview first, once per monday item, audited; the automatic mirror never runs in a test run. Temporary database; nothing is sent to monday."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import JobDB
from app.services import jobs_board
from app.services.coordination import boards
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]


@pytest.fixture()
def api(auth_enforced):
    from app.main import app

    client = TestClient(app, raise_server_exceptions=False)
    heads = {r: {"Authorization": "Bearer " + staff_token(f"mm-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ("VIEWER", "OPERATOR", "MANAGER")}
    return lambda path, role, **kw: client.post("/api/v1" + path, headers=heads[role], **kw)


@pytest.fixture()
def one_board(monkeypatch):
    bid = f"mm{TAG}"
    snap = {"board_id": bid, "name": "Projects", "role": "projects", "columns": [{"id": "cust", "title": "Customer", "type": "text"}],
            "items": [{"id": f"{TAG}1", "name": f"Mirror item A {TAG}", "values": {"cust": "Nibrock Inc"}}, {"id": f"{TAG}2", "name": f"Mirror item B {TAG}", "values": {}}]}
    monkeypatch.setattr(boards, "_mirror", {bid: snap})
    yield bid
    with SessionLocal() as db:
        db.query(JobDB).filter(JobDB.monday_board_id == bid).delete()
        db.commit()


def _mine(bid):
    with SessionLocal() as db:
        return db.query(JobDB).filter(JobDB.monday_board_id == bid).count()


def test_only_a_manager_can_run_the_mirror_or_make_jobs_from_monday(api, one_board):
    for role in ("VIEWER", "OPERATOR"):
        assert api("/board-edit/boards/sync-to-jobs", role, json={}).status_code == 403
        assert api("/board-edit/jobs/from-monday/bulk", role, json={"ids": ["1"]}).status_code == 403
        assert api("/board-edit/jobs/from-monday/1", role).status_code == 403
    assert _mine(one_board) == 0


def test_the_mirror_previews_first_then_makes_each_item_once(api, one_board):
    pre = api("/board-edit/boards/sync-to-jobs", "MANAGER", json={})
    assert pre.status_code == 200, pre.text[:300]
    assert pre.json()["preview"] is True and pre.json()["created"] == 2 and pre.json()["confirm"]["body"] == {"confirm": True}
    assert _mine(one_board) == 0, "a preview writes nothing"
    done = api("/board-edit/boards/sync-to-jobs", "MANAGER", json={"confirm": True}).json()
    assert done["preview"] is False and done["created"] == 2 and _mine(one_board) == 2
    again = api("/board-edit/boards/sync-to-jobs", "MANAGER", json={"confirm": True}).json()
    assert again["created"] == 0 and _mine(one_board) == 2, "once per monday item"


def test_a_job_a_person_already_linked_to_the_item_is_not_duplicated_or_rewritten(api, one_board):
    with SessionLocal() as db:
        db.add(JobDB(ref=f"JOB-MM-{TAG}", title="My own title", created_by="someone", monday_item_id=f"{TAG}1"))
        db.commit()
    try:
        done = api("/board-edit/boards/sync-to-jobs", "MANAGER", json={"confirm": True}).json()
        assert done["created"] == 1
        with SessionLocal() as db:
            mine = db.query(JobDB).filter(JobDB.monday_item_id == f"{TAG}1").all()
            assert len(mine) == 1 and mine[0].title == "My own title" and mine[0].customer is None
    finally:
        with SessionLocal() as db:
            db.query(JobDB).filter(JobDB.ref == f"JOB-MM-{TAG}").delete()
            db.commit()


def test_the_automatic_mirror_never_runs_in_a_test_run_even_when_the_setting_is_on(monkeypatch):
    monkeypatch.setattr(settings, "MONDAY_AUTO_SYNC_JOBS", True)
    assert jobs_board.auto_sync_allowed() is False


def test_the_preview_names_what_would_be_made_and_why_each_skipped_item_is_skipped(api, one_board):
    with SessionLocal() as db:
        db.add(JobDB(ref=f"JOB-MP-{TAG}", title="Hand made", created_by="someone", monday_item_id=f"{TAG}1"))
        db.commit()
    boards._mirror[one_board]["items"].append({"id": f"{TAG}3", "name": "=SUM(1)", "values": {}})
    try:
        pre = api("/board-edit/boards/sync-to-jobs", "MANAGER", json={}).json()
        assert [m["name"] for m in pre["would_make"]] == [f"Mirror item B {TAG}"] and pre["would_make_total"] == 1 and pre["created"] == 1
        why = {r["id"]: r["reason"] for r in pre["skipped_reasons"]}
        assert why[f"{TAG}1"] == f"already job JOB-MP-{TAG}" and "formula" in why[f"{TAG}3"] and pre["skipped_reasons_total"] == 2
        assert _mine(one_board) == 0
    finally:
        with SessionLocal() as db:
            db.query(JobDB).filter(JobDB.ref == f"JOB-MP-{TAG}").delete()
            db.commit()
