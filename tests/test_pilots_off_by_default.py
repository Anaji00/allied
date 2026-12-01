"""The OCR pilot harness (scoring and page making only, no engine needed) and the second-opinion drawing reader (off by default, never saved). Synthetic files only; nothing real; no network."""
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.services import drawing_second_opinion as so
from tests.conftest import staff_token

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ocr_pilot  # noqa: E402


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def test_the_pilot_makes_five_pages_and_scores_whole_amounts_only(tmp_path):
    pages = ocr_pilot.make_pages(tmp_path)
    assert len(pages) == 5 and all(Path(p["path"]).is_file() and p["price_lines"] and p["words"] for p in pages)
    pg = {"price_lines": ["45.50", "970.00"], "words": ["QUOTATION", "报价单"]}
    s = ocr_pilot.score("QUOTATION 报 价 单  $145.50  970.00", pg)
    assert s["amounts_read"] == 1 and s["missed_amounts"] == ["45.50"] and s["words_read"] == 2         # 45.50 is not found inside 145.50; spaced Chinese still reads


def test_the_pilot_lists_missing_engines_instead_of_guessing(tmp_path):
    rep = ocr_pilot.run(tmp_path, {"fake_good": lambda path: "", "not_here": None, "broken": lambda path: 1 / 0})
    assert rep["engines"]["not_here"] == {"installed": False}
    assert rep["engines"]["fake_good"]["installed"] and rep["engines"]["fake_good"]["amounts_read"] == 0
    assert all("error" in r for r in rep["engines"]["broken"]["pages"])
    assert (tmp_path / "report.md").is_file() and "person to confirm" in (tmp_path / "report.md").read_text(encoding="utf-8")


def test_the_second_opinion_is_off_by_default_and_says_why(monkeypatch):
    assert settings.DRAWING_SECOND_OPINION is False
    with pytest.raises(so.SecondOpinionUnavailable):
        so.second_opinion(b"x", "a.pdf")
    monkeypatch.setattr(settings, "DRAWING_SECOND_OPINION", True)
    with pytest.raises(so.SecondOpinionUnavailable) as e:
        so.second_opinion(b"x", "a.pdf")                      # on, but the reader is not installed here: plain words, no guess
    assert "not installed" in str(e.value)


def test_it_lines_two_readings_up_and_is_never_saved(monkeypatch):
    monkeypatch.setattr(settings, "DRAWING_SECOND_OPINION", True)
    out = so.second_opinion(b"x", "a.pdf", {"drawing_number": "LNR-0042", "revision": "C", "material": "AR400"},
                            reader=lambda d, n: {"drawing_number": "lnr-0042", "revision": "B", "scale": "1:2", "junk": "ignored"})
    c = out["comparison"]
    assert out["saved"] is False and "not checked" in out["label"] and "junk" not in out["fields"]
    assert c["matched"] == {"drawing_number": "LNR-0042"} and c["differing"]["revision"] == {"existing": "C", "second_opinion": "B"}
    assert c["only_existing"] == {"material": "AR400"} and c["only_second"] == {"scale": "1:2"}


def test_the_routes_answer_plainly_while_it_is_off(client):
    h = {"Authorization": "Bearer " + staff_token("so-op@alliedweldingsystems.com", "OPERATOR")}
    assert client.get("/api/v1/drawings/second-opinion").status_code in (401, 403)
    s = client.get("/api/v1/drawings/second-opinion", headers=h)
    assert s.status_code == 200 and s.json()["enabled"] is False and s.json()["ready"] is False
    r = client.post("/api/v1/drawings/second-opinion", files={"file": ("a.dxf", b"junk")}, headers=h)
    assert r.status_code == 409 and "switched off" in r.json()["detail"]
