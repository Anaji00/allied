"""monday is rate-limiting the app (HTTP 429): one shared cool-down for reads, a saved copy of the boards, and screens that say so instead of going blank.
A fake monday only; the real one is never contacted; the saved copy is written in the test's temporary folder."""
import json
import uuid
from pathlib import Path

import pytest

from app.config import settings
from app.services import boards_cache, monday_throttle
from app.services.coordination import boards
from app.services.monday_client import MondayAPIError, MondayClient, MondayThrottled
from tests.conftest import staff_token


class Fake429:
    """A monday that answers HTTP 429 (Retry-After 1) to everything, and counts how often it was asked."""

    def __init__(self, status=429):
        self.calls, self.status = 0, status

    def post(self, url, json=None, headers=None):
        self.calls += 1
        outer = self

        class R:
            status_code = outer.status
            headers = {"Retry-After": "1"}
            text = ""

            def json(self_inner):
                return {"data": {"boards": []}}
        return R()


@pytest.fixture()
def client_429(monkeypatch):
    monkeypatch.setattr(settings, "MONDAY_SIMULATION_MODE", False)
    monkeypatch.setattr(settings, "MONDAY_READ_ONLY", True)
    monkeypatch.setattr("app.services.monday_client.time.sleep", lambda s: None)
    c = MondayClient(api_key="test-token", api_url="https://monday.invalid/v2")
    http = Fake429()
    monkeypatch.setattr(c, "_http", lambda: http)
    return c, http


Q = "query { boards { id } }"


def test_the_cool_down_starts_at_the_first_refused_read_honours_retry_after_and_doubles():
    assert monday_throttle.remaining() == 0 and monday_throttle.status()["slow"] is False
    first = monday_throttle.note_limit(0)
    assert first >= monday_throttle.MIN_WAIT and monday_throttle.status()["slow"] is True
    assert monday_throttle.note_limit(0) >= 2 * monday_throttle.MIN_WAIT - 1                    # a second limit in a row waits longer
    assert monday_throttle.note_limit(500) >= 500 and monday_throttle.note_limit(10_000) <= monday_throttle.MAX_WAIT
    st = monday_throttle.status()
    assert st["retry_at"] and st["retry_in_seconds"] > 0 and "monday is slow" in st["message"]
    monday_throttle.reset()
    assert monday_throttle.status()["slow"] is False


def test_a_refused_read_starts_the_cool_down_and_the_next_read_is_not_even_sent(client_429):
    c, http = client_429
    with pytest.raises(MondayAPIError):
        c.execute_query(Q)
    assert http.calls == 4 and monday_throttle.remaining() > 0                                   # a background read still retries patiently, then the whole app waits
    with pytest.raises(MondayThrottled) as e:
        c.execute_query(Q)
    assert http.calls == 4 and e.value.retry_after > 0                                           # nothing went out the second time


def test_a_persons_request_makes_one_try_and_never_sleeps(client_429, monkeypatch):
    c, http = client_429
    slept = []
    monkeypatch.setattr("app.services.monday_client.time.sleep", lambda s: slept.append(s))
    with monday_throttle.interactive():
        with pytest.raises(MondayThrottled):
            c.execute_query(Q)
    assert http.calls == 1 and slept == [] and monday_throttle.remaining() > 0


def test_a_good_read_resets_the_strikes_and_writes_are_never_held_by_the_cool_down(client_429):
    c, http = client_429
    monday_throttle.note_limit(0)
    monday_throttle.note_limit(0)
    http.status = 200
    monday_throttle.reset()
    assert c.execute_query(Q)["data"] == {"boards": []}
    assert monday_throttle._strikes == 0
    monday_throttle.note_limit(0)
    out = c.execute_query('mutation { create_item (board_id: 1, item_name: "x") { id } }')              # read-only is on: recorded, not sent, whatever the cool-down says
    assert out["data"].get("read_only") is True and http.calls == 1 and settings.MONDAY_READ_ONLY is True


@pytest.fixture()
def one_board():
    bid = str(uuid.uuid4().int % 10**9)
    with boards._lock:
        boards._mirror[bid] = {"board_id": bid, "name": "Orders", "role": "vendors", "read_at": "2026-12-04T10:00:00", "columns": [{"id": "status", "title": "Status", "type": "status"}],
                               "groups": [], "items": [{"id": "1", "name": "HECLA", "group": None, "group_title": None, "values": {"status": "Done"}}]}
    yield bid
    with boards._lock:
        boards._mirror.pop(bid, None)


def test_the_boards_list_and_status_say_when_monday_is_slow_and_never_go_blank(client, auth_enforced, one_board):
    h = {"Authorization": f"Bearer {staff_token('v-b@alliedweldingsystems.com', 'VIEWER')}"}
    assert client.get("/api/v1/boards/status", headers=h).status_code == 200
    monday_throttle.note_limit(120)
    st = client.get("/api/v1/boards/status", headers=h).json()
    assert st["monday_slow"] is True and st["stale"] is True and st["retry_at"] and st["loaded"] >= 1 and "monday is slow" in st["message"]
    rows = client.get("/api/v1/boards", headers=h).json()
    mine = [r for r in rows if r.get("board_id") == one_board][0]
    assert mine["monday_slow"] is True and mine["stale"] is True and mine["last_updated"] == "2026-12-04T10:00:00" and mine["items"] == 1 and mine["retry_at"]


def test_the_boards_are_saved_after_a_good_read_and_put_back_after_a_restart(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "BOARDS_CACHE_PATH", str(tmp_path / "copy.json"))

    class Client:
        live = True

        def execute_query(self, q, v=None):
            return {"data": {"boards": [{"id": "5", "name": "Saved board", "columns": [{"id": "status", "title": "Status", "type": "status", "settings_str": "{}"}], "groups": []}]}}
    bid = "55555"
    boards.remember(bid, [{"id": 1, "name": "ROW", "column_values": [{"id": "status", "text": "Done"}]}], Client(), "reference")
    assert (tmp_path / "copy.json").is_file() and json.loads((tmp_path / "copy.json").read_text(encoding="utf-8"))["boards"][bid]["items"][0]["name"] == "ROW"
    with boards._lock:
        boards._mirror.pop(bid, None)                                                            # the restart: memory is empty
    assert boards.load_saved() >= 1
    row = [r for r in boards.boards() if r["board_id"] == bid][0]
    assert row["from_saved_copy"] is True and row["stale"] is True and row["items"] == 1
    boards.remember(bid, [], Client(), "reference")                                              # a fresh read replaces it, no longer "saved copy"
    assert [r for r in boards.boards() if r["board_id"] == bid][0]["from_saved_copy"] is False
    with boards._lock:
        boards._mirror.pop(bid, None)


def test_a_damaged_or_missing_saved_copy_is_just_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "BOARDS_CACHE_PATH", str(tmp_path / "none.json"))
    assert boards_cache.load() == {}
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(settings, "BOARDS_CACHE_PATH", str(tmp_path / "bad.json"))
    assert boards_cache.load() == {}
    (tmp_path / "odd.json").write_text(json.dumps({"boards": {"1": "x", "2": {"items": [], "columns": []}}}), encoding="utf-8")
    monkeypatch.setattr(settings, "BOARDS_CACHE_PATH", str(tmp_path / "odd.json"))
    assert list(boards_cache.load()) == ["2"]


def test_the_default_saved_copy_lives_beside_the_test_database_never_in_the_real_data_folder():
    p = boards_cache.path()
    assert p is not None and p.name == "boards_cache.json"
    assert Path(p).parent == Path(settings.DATABASE_URL[len("sqlite:///"):]).resolve().parent
    assert Path(settings.DATABASE_URL[len("sqlite:///"):]).resolve() != (Path(settings.BASE_DIR) / "data" / "allied_enterprise.db").resolve()


def test_the_change_check_stays_quiet_and_waits_out_a_cool_down(monkeypatch):
    from app.services.coordination import changes

    monkeypatch.setattr(changes, "watched", lambda: {"1": lambda: {}})
    called = []

    class C:
        live = True

        def execute_query(self, *a, **k):
            called.append(1)
            return {"data": {"boards": []}}
    monday_throttle.note_limit(400)
    assert changes.changed(C()) == [] and called == []
    assert changes.interval() >= 400


def test_the_full_read_skips_boards_while_monday_is_limiting_and_pauses_between_them(monkeypatch):
    monkeypatch.setattr(settings, "MONDAY_REFERENCE_BOARD_IDS", "11,22,33")
    monkeypatch.setattr(settings, "MONDAY_DOC_IDS", "")
    slept, read = [], []
    monkeypatch.setattr("app.services.coordination.boards.time.sleep", lambda s: slept.append(s))
    monkeypatch.setattr(boards, "read_reference", lambda b, c=None: read.append(b) or {"items": 0})
    boards.read_all_reference(object())
    assert read == ["11", "22", "33"] and len(slept) == 2                                         # one board at a time, a pause between boards
    read.clear()
    monday_throttle.note_limit(300)
    out = boards.read_all_reference(object())
    assert read == [] and all("skipped" in v for v in out.values())


def test_the_virtual_jobs_board_answers_since_and_health_with_empty_valid_200s_and_no_monday_call(client, auth_enforced, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("monday was called")
    monkeypatch.setattr("app.services.monday_client.MondayClient.execute_query", boom, raising=False)
    op = {"Authorization": f"Bearer {staff_token('op-j@alliedweldingsystems.com', 'OPERATOR')}"}
    s = client.get("/api/v1/boards/jobs/since", headers=op)
    assert s.status_code == 200 and s.json()["count"] == 0 and s.json()["changes"] == [] and s.json()["ref"] == "jobs"
    h = client.get("/api/v1/boards/jobs/health", headers=op)
    assert h.status_code == 200 and h.json()["issues"] == [] and h.json()["open_items"] == 0
    assert client.get("/api/v1/boards/no-such-board/health", headers=op).status_code == 404
    assert client.get("/api/v1/boards/no-such-board/since", headers=op).status_code in (404, 200)
    viewer = {"Authorization": f"Bearer {staff_token('vw-j@alliedweldingsystems.com', 'VIEWER')}"}
    assert client.get("/api/v1/boards/jobs/since", headers=viewer).status_code == 403
