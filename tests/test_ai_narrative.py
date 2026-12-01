"""The weekly narrative is written only from the six numbers on the leader's page: every number in the text equals one of them, managers get the payments line and others do not."""
import re

import pytest
from fastapi.testclient import TestClient

from app.services import ai_narrative, leader_pages
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"nar-{role.lower()}@alliedweldingsystems.com", role)}


def fake_numbers(values):
    def numbers(user):
        manager = str(user.get("role")).upper() in ("MANAGER", "ADMIN")
        rows = [{"key": k, "label": k, "value": (None if (k == "payments_due" and not manager) else v)} for k, v in values.items()]
        return {"numbers": rows, "as_of": "2026-11-28T00:00:00+00:00"}
    return numbers


VALUES = {"quotes_waiting": 3, "vendors_late": 1, "shipments_quiet": 0, "drafts_waiting": 7, "payments_due": 2, "this_week": 9}


def test_every_number_in_the_text_is_one_of_the_page_numbers(monkeypatch):
    monkeypatch.setattr(leader_pages, "numbers", fake_numbers(VALUES))
    out = ai_narrative.weekly({"role": "MANAGER", "email": "m@alliedweldingsystems.com"})
    said = sorted(int(x) for x in re.findall(r"\d+", out["text"]))
    assert said == sorted(VALUES.values())
    assert "1 vendor order is late" in out["text"] and "0 shipments have" in out["text"] and "9 orders came in" in out["text"]
    assert out["numbers_used"] == VALUES


def test_non_managers_get_no_payments_sentence_and_nothing_needs_attention_when_all_zero(monkeypatch):
    monkeypatch.setattr(leader_pages, "numbers", fake_numbers(VALUES))
    out = ai_narrative.weekly({"role": "OPERATOR", "email": "o@alliedweldingsystems.com"})
    assert "payment" not in out["text"] and "payments_due" not in out["numbers_used"]
    monkeypatch.setattr(leader_pages, "numbers", fake_numbers({k: 0 for k in VALUES}))
    assert "Nothing needs attention." in ai_narrative.weekly({"role": "MANAGER", "email": "m@alliedweldingsystems.com"})["text"]


def test_the_route_answers_for_operators_and_refuses_viewers(client):
    assert client.get("/api/v1/ai/weekly-narrative", headers=H("OPERATOR")).status_code == 200
    assert client.get("/api/v1/ai/weekly-narrative", headers=H("VIEWER")).status_code == 403
    body = client.get("/api/v1/ai/weekly-narrative", headers=H("MANAGER")).json()
    assert isinstance(body["text"], str) and "$" not in body["text"]
