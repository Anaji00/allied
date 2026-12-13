"""ONE count: /my-day, /me/counts and /chase all return the same `totals`, from one place (my_day.totals). Temp DB, synthetic rows only."""
from tests.test_today_one_row_per_item import USER  # noqa: F401
from tests.test_one_number import H


def test_the_header_the_badges_and_the_chase_tab_return_the_same_totals(client, auth_enforced):
    a = client.get("/api/v1/my-day", headers=H("OPERATOR")).json()
    b = client.get("/api/v1/me/counts", headers=H("OPERATOR")).json()
    c = client.get("/api/v1/chase", headers=H("OPERATOR")).json()
    assert a["totals"] == b["totals"] == c["totals"]
    t = a["totals"]
    assert t["need_you"] == a["need_action"] == b["need_action"] == b["need_you"] == a["numbers"]["need_you"]
    assert t["waiting_others"] == b["waiting_others"] == a["numbers"]["waiting_others"] and t["chase"] == c["total"] and t["chase_drafted"] == c["with_draft"]
    assert {"need_you", "waiting_others", "changed", "late", "total_open", "chase", "alerts_unread", "mail_needing_action", "drafts_waiting", "total"} <= set(t)


def test_the_totals_explain_the_waiting_and_chase_numbers(client, auth_enforced):
    from tests.conftest import staff_token

    h = {"Authorization": "Bearer " + staff_token("count.explain@alliedweldingsystems.com", "MANAGER")}
    seen = []
    for path in ("/api/v1/my-day", "/api/v1/me/counts", "/api/v1/chase"):
        t = client.get(path, headers=h).json()["totals"]
        for k in ("waiting_with_others", "waiting_with_us", "waiting_people", "chase_people", "owed_by_people"):
            assert isinstance(t[k], int), (path, k)
        assert t["waiting_others"] == t["waiting_with_others"] + t["waiting_with_us"]           # the one waiting number, split: with someone outside, and with us
        assert t["chase_people"] == t["owed_by_people"] and t["chase_people"] <= max(t["chase"], 0) + 0
        seen.append({k: t[k] for k in ("waiting_others", "waiting_with_others", "waiting_with_us", "waiting_people", "chase", "chase_people")})
    assert seen[0] == seen[1] == seen[2]
