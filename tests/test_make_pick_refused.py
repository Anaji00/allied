"""A refused part pick is said on its own line in the PREVIEW, for both pick shapes. Temp DB and fakes only."""
import pytest

from tests.test_adversary_round58b import MYST, _mk, _rfq, api, board, client, trap  # noqa: F401

REFUSED = "That is not one of the offered parts. Pick one of the parts listed for this line."


@pytest.mark.parametrize("shape", ["part_choices", "line_part"])
@pytest.mark.parametrize("bad", ["PLATE-300XL-1", "5", "x", "755507"])
def test_a_refused_pick_is_marked_on_its_line_in_the_preview(api, trap, board, shape, bad):
    r = _rfq()
    if shape == "part_choices":
        body, pre = _mk(api, r, [MYST], part_choices={"1": bad})
    else:
        body, pre = _mk(api, r, [{**MYST, "part": bad}])
    assert pre.status_code == 200, pre.text[:300]
    j = pre.json()
    line = j["lines"][0]
    assert j["ready"] is False and line["needs_part"] is True and line["pick_refused"] is True and line["message"] == REFUSED and line["part_candidates"] is not None
    assert j["part_checks"][0]["pick_refused"] is True and REFUSED in str(j["unresolved_lines"]) + j["message"] + line["message"]


def test_a_line_with_no_pick_is_not_marked_refused(api, trap, board):
    body, pre = _mk(api, _rfq(), [MYST])
    line = pre.json()["lines"][0]
    assert line["needs_part"] is True and line["pick_refused"] is False and line["message"]


PORTS = ["Ho Chi Minh City", "Le Havre", "Los Angeles", "New York", "Hong Kong", "Long Beach", "Port Said", "Port Klang", "Jebel Ali", "Abu Dhabi", "Buenos Aires", "San Francisco", "San Diego", "New Orleans",
         "Kansas City", "Salt Lake City", "Las Vegas", "Fort Worth", "San Antonio", "El Paso", "Cape Town", "Prince Rupert", "Nova Scotia", "New Brunswick", "British Columbia", "Rhode Island", "North Carolina",
         "South Africa", "New Zealand", "United Kingdom", "United States", "Saudi Arabia", "La Spezia", "Mexico City", "St Louis", "Kuala Lumpur", "Laem Chabang", "Nhava Sheva", "Port Said", "Mexico City"]


@pytest.mark.parametrize("place", sorted(set(PORTS)))
def test_common_multi_word_places_pass_a_forwarder_note(place):
    from app.services import quote_ai

    assert quote_ai._safe_note(f"Ship to {place}, 3 pallets.", "The note", 400)
