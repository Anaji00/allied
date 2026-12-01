"""The second, independent check on a cleaned PDF (structure, not words) and the done-test for the redaction verifier: a customer name only in the text layer, only in a picture, only in metadata all fail;
a clean one passes; one changed byte after verification blocks the vendor. SYNTHETIC files only; a temporary database; OCR is faked."""
import io

import fitz
import pytest
from PIL import Image, ImageDraw

from app.config import settings
from app.services import redaction, redaction_verify as rv
from tests.test_redaction_firewall import BOSS, CUSTOMER, _add, _job, _pdf


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(settings, "REDACTION_ENFORCED", True)
    monkeypatch.setattr(redaction, "ocr_available", lambda: False)


def _picture_pdf():
    img = Image.new("RGB", (400, 200), "white")
    ImageDraw.Draw(img).text((10, 10), "picture", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_image(fitz.Rect(72, 72, 400, 272), stream=buf.getvalue())
    return doc


def test_a_picture_only_file_with_no_metadata_has_no_structure_problems():
    doc = _picture_pdf()
    doc.set_metadata({})
    assert rv.structure_problems(doc.tobytes()) == []


def test_each_kind_of_leftover_is_named():
    cases = {
        "text layer": _pdf(["Part LINER-1"]),
        "metadata": _pdf([], author="someone"),
        "annotation": _pdf([], annot="a note"),
        "embedded file": _pdf([], embed=True),
    }
    for where, data in cases.items():
        found = {p["where"] for p in rv.structure_problems(data)}
        assert where in found, (where, found)
    doc = _picture_pdf()
    doc.set_metadata({})
    doc.set_toc([[1, "Owens Corning bookmark", 1]])
    assert "bookmarks" in {p["where"] for p in rv.structure_problems(doc.tobytes())}


def test_text_still_under_a_black_box_is_found_and_a_real_redaction_is_not():
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 100), "SECRETWORD", fontsize=14)
    page.draw_rect(fitz.Rect(60, 85, 200, 110), color=(0, 0, 0), fill=(0, 0, 0))      # a box painted over text that is still in the file: the classic bad redaction
    hits = rv.hidden_under_boxes(doc.tobytes())
    assert hits and hits[0]["page"] == 1 and "SECRETWORD" not in hits[0]["text"]
    doc2 = fitz.open()
    p2 = doc2.new_page()
    p2.insert_text((72, 100), "VISIBLEWORD", fontsize=14)
    p2.draw_rect(fitz.Rect(300, 300, 400, 350), color=(0, 0, 0), fill=(0, 0, 0))      # a box that covers nothing
    assert rv.hidden_under_boxes(doc2.tobytes()) == []


def test_done_test_three_leaks_fail_the_clean_one_passes_and_one_changed_byte_blocks(monkeypatch):
    # name only in the text layer, only in metadata, and the clean one
    for label, data in (("text", _pdf([f"Customer: {CUSTOMER}"])), ("metadata", _pdf(["Part: LINER-1"], author=CUSTOMER))):
        job_id, rfq, tag = _job()
        src = _add(rfq, f"leak-{label}.pdf", data)
        art = redaction.check_file(job_id, src, BOSS)
        assert art["status"] == "CLEAN" and art["redacted_file_id"]                        # the cleaner removes it: the finding is recorded, the copy is clean
        assert any(f["where"] in ("text", "metadata") for f in art["findings_before"])
        out = redaction._load(art["redacted_file_id"])[1]
        assert rv.structure_problems(out) == [] and CUSTOMER.encode() not in out
    # a name only in a picture cannot be read without OCR: it is blocked, never called clean
    job_id, rfq, tag = _job()
    doc = _picture_pdf()
    src = _add(rfq, "pic.pdf", doc.tobytes())
    art = redaction.check_file(job_id, src, BOSS)
    assert art["status"] == "BLOCKED" and any(f["where"] == "unreadable picture page" for f in art["findings_before"])
    # a clean file passes and, once verified, a changed byte blocks the vendor
    from pathlib import Path

    from app.core.database import SessionLocal
    from app.models.db_models import ItemFileDB

    job_id, rfq, tag = _job()
    src = _add(rfq, "ok.pdf", _pdf(["Part: LINER-1"]))
    art = redaction.check_file(job_id, src, BOSS)
    assert art["status"] == "CLEAN" and art["redacted_file_id"]
    assert redaction.vendor_block(art["redacted_file_id"]) is not None                      # not verified yet: blocked
    redaction.verify(art["id"], BOSS)
    red = art["redacted_file_id"]
    assert redaction.vendor_block(red) is None
    with SessionLocal() as db:
        path = Path(db.get(ItemFileDB, red).stored_path)
    raw = bytearray(path.read_bytes())
    raw[-3] ^= 0x01
    path.write_bytes(bytes(raw))
    assert redaction.vendor_block(red)
