"""The thread summary: three short lists from a job's discussion, each point tied to its source message, numbers checked against that message, plain word rules when no AI is on.
A fake engine and a fake thread; nothing is called, posted or changed."""
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.services import thread_summary as ts
from app.services.ai import providers
from app.services.ai.features import ThreadPoint, ThreadSummary
from app.services.ai.providers import AIProvider
from app.services.coordination import updates
from tests.conftest import staff_token

THREAD = [
    {"author_name": "Athish", "created_at": "2026-11-20T10:00:00+00:00", "body": "We need the revised drawing. Hole spacing is 800 mm.", "replies": [
        {"author_name": "Karissa", "created_at": "2026-11-21T09:00:00+00:00", "body": "Waiting on the vendor for photos.", "removed": False}], "removed": False},
    {"author_name": "Doug", "created_at": "2026-11-22T09:00:00+00:00", "body": "Should we approve the second option?", "replies": [], "removed": False},
    {"author_name": "Gone", "created_at": "2026-11-22T09:00:00+00:00", "body": "removed text", "replies": [], "removed": True},
]


@pytest.fixture()
def thread(monkeypatch):
    monkeypatch.setattr(updates, "thread", lambda *a, **k: THREAD)


class Fake(AIProvider):
    name = "fake"

    def status(self):
        return {"provider": "fake", "model": "m", "ready": True, "detail": ""}

    def structured(self, system, prompt, schema, images=None):
        return ThreadSummary(engineer_needs=[ThreadPoint(text="Needs the revised drawing with 805 mm spacing.", source=1), ThreadPoint(text="Made up", source=99)],
                             blocked=[ThreadPoint(text="Waiting on the vendor for photos.", source=2)],
                             management_decides=[ThreadPoint(text="Approve the second option?", source=3)])


def test_ai_points_cite_real_messages_and_wrong_numbers_are_flagged(thread):
    providers.use_provider(Fake())
    try:
        out = ts.summarize("job", "J-1", {"email": "o@alliedweldingsystems.com"})
    finally:
        providers.use_provider(None)
    assert out["source"] == "ai" and out["messages"] == 3                                # the removed comment is not read
    need = out["engineer_needs"]
    assert len(need) == 1 and need[0]["source"] == 1 and need[0]["check_numbers"] is True       # 805 is not in message 1 (800 is)
    assert need[0]["from"]["author"] == "Athish" and "800 mm" in need[0]["from"]["text"]          # the original is one tap away
    assert out["blocked"][0]["check_numbers"] is False and out["management_decides"][0]["from"]["author"] == "Doug"
    assert "Nothing was posted" in out["note"]


def test_a_point_that_invents_words_is_marked_check_this_and_lists_are_capped(thread):
    class Drift(Fake):
        def structured(self, system, prompt, schema, images=None):
            return ThreadSummary(engineer_needs=[ThreadPoint(text="Management approved the vendor payment and the customer cancelled the order", source=1)] + [ThreadPoint(text="x" * 5000, source=True)]
                                 + [ThreadPoint(text="Needs the revised drawing", source=1) for _ in range(50)],
                                 blocked=[], management_decides=[])

    providers.use_provider(Drift())
    try:
        out = ts.summarize("job", "J-1", {"email": "o@alliedweldingsystems.com"})
    finally:
        providers.use_provider(None)
    pts = out["engineer_needs"]
    assert pts[0]["check_words"] is True and pts[0]["check_this"] is True               # the message never says any of that
    assert len(pts) == 8 and all(len(p["text"]) <= 240 for p in pts)                     # capped in number and in length
    assert pts[1]["check_words"] is True and len(pts[1]["text"]) == 240                  # a 5,000-letter point is cut and marked
    assert pts[2]["check_words"] is False and pts[2]["check_this"] is False              # a faithful point stays unmarked


def test_without_ai_plain_rules_sort_the_lines_and_say_so(thread, monkeypatch):
    monkeypatch.setattr(providers, "_override", None)
    monkeypatch.setattr(settings, "AI_LOCAL_ONLY", True)
    out = ts.summarize("job", "J-1", {"email": "o@alliedweldingsystems.com"})
    assert out["source"] == "rules" and "plain word rules" in out["note"]
    assert any("revised drawing" in p["text"] for p in out["engineer_needs"])
    assert any("Waiting on the vendor" in p["text"] for p in out["blocked"])
    assert any("approve" in p["text"].lower() for p in out["management_decides"])


def test_an_empty_thread_says_so(monkeypatch):
    monkeypatch.setattr(updates, "thread", lambda *a, **k: [])
    out = ts.summarize("job", "J-1", {"email": "o@alliedweldingsystems.com"})
    assert out["messages"] == 0 and out["source"] == "none"


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"ts-{role.lower()}@alliedweldingsystems.com", role)}


def test_the_route_refuses_viewers_and_unknown_items_with_a_plain_sentence(client):
    assert client.get("/api/v1/ai/thread-summary", params={"item_type": "job", "item_ref": "NOPE-1"}, headers=H("VIEWER")).status_code == 403
    r = client.get("/api/v1/ai/thread-summary", params={"item_type": "job", "item_ref": "NOPE-1"}, headers=H("OPERATOR"))
    assert r.status_code in (200, 404)
    assert r.status_code == 404 or r.json()["messages"] == 0
