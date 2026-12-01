"""The drawing comparison, in sentences: only what the comparison returned, nothing invented, and the engineer still decides."""
import re

import pytest
from fastapi.testclient import TestClient

from app.services import ai_compare_words as cw
from tests.conftest import staff_token

RESULT = {
    "verdict": "different", "changed_percent": 12.5,
    "warnings": ["Different revision: B against C."],
    "geometry": {"size_mm": {"first": [800, 400], "second": [805, 400], "changed": True},
                 "circle_diameters_mm": {"only_on_first": [12.0], "only_on_second": [12.5, 14.0]},
                 "dimensions_mm": {"only_on_first": [800.0], "only_on_second": [805.0]}},
    "numbers": {"only_on_first": ["800"], "only_on_second": ["805"]},
    "text": {"only_on_first": ["MATERIAL AR400"], "only_on_second": []},
}


def test_the_words_say_what_the_comparison_found_and_nothing_else():
    out = cw.in_words(RESULT)
    text = " ".join(out["lines"])
    assert "different" in out["headline"] and "12.5%" in out["headline"]
    assert "[800, 400] mm on the first" in text and "[805, 400] mm on the second" in text
    assert "12.0 mm" in text and "12.5, 14.0 mm" in text and "Different revision: B against C." in text
    assert "1 line(s) only on the first" in text and "0 only on the second" in text
    allowed = set(re.findall(r"\d+(?:\.\d+)?", str(RESULT)))
    assert set(re.findall(r"\d+(?:\.\d+)?", text)) <= allowed | {"1", "0"}            # no number appears that the comparison did not return
    assert out["lines"][-1].startswith("This is a reading aid")


@pytest.mark.parametrize("bad", [
    {"verdict": "different", "geometry": [1, 2]}, {"geometry": "x"}, {"geometry": {"size_mm": 5, "circle_diameters_mm": [1], "dimensions_mm": "z"}},
    {"geometry": {"circle_diameters_mm": {"only_on_first": 7, "only_on_second": {"a": 1}}}}, {"warnings": 5}, {"warnings": "text"}, {"numbers": [1, 2]},
    {"text": {"only_on_first": 3}}, {"text": ["a"]}, {"changed_percent": "lots", "verdict": 7}, {"geometry": {"size_mm": {"changed": True, "first": "ab", "second": None}}},
])
def test_a_malformed_comparison_never_raises(bad):
    out = cw.in_words(bad)
    assert isinstance(out["headline"], str) and isinstance(out["lines"], list) and out["lines"][-1].startswith("This is a reading aid")


def test_warnings_are_capped_and_only_strings_count():
    out = cw.in_words({"warnings": ["w" * 5000] + ["ok"] * 100 + [5, None, {"a": 1}]})
    assert len(out["lines"]) <= 8 + 2 and all(len(x) <= 400 for x in out["lines"])
    assert out["lines"][0] == "w" * 240


def test_identical_drawings_and_bad_input():
    assert "look the same" in cw.in_words({"verdict": "identical", "changed_percent": 0.1})["headline"]
    assert any("No differences" in x for x in cw.in_words({"verdict": "identical"})["lines"])
    assert cw.in_words("nope")["lines"] == []
    long = {"verdict": "different", "geometry": {"circle_diameters_mm": {"only_on_first": list(range(30)), "only_on_second": []}}}
    assert "and 22 more" in " ".join(cw.in_words(long)["lines"])


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"cw-{role.lower()}@alliedweldingsystems.com", role)}


def test_the_route_needs_a_result_and_an_operator(client):
    assert client.post("/api/v1/ai/drawing-differences", json={"result": RESULT}, headers=H("OPERATOR")).status_code == 200
    assert client.post("/api/v1/ai/drawing-differences", json={}, headers=H("OPERATOR")).status_code == 422
    assert client.post("/api/v1/ai/drawing-differences", json={"result": RESULT}, headers=H("VIEWER")).status_code == 403
