"""Docling as the page reader, with Tesseract as the fallback. Docling itself is faked here (it is an optional, heavy install); synthetic pictures only; no network."""
import pytest
from PIL import Image, ImageDraw

from app.config import settings
import importlib

from app.services import ocr_docling

dss = importlib.import_module("app.services.document_scanner_service")        # the module itself (the package name points at the service object)


def _img(text="Qty 2 Liner plate 10.00"):
    img = Image.new("RGB", (900, 200), "white")
    ImageDraw.Draw(img).text((20, 20), text, fill="black")
    return img


GOOD = "Liner plate AR400 10mm 20 units price 48.50 total 970.00 Wear bar 50x25 5 units price 112.00 total 560.00"


def test_without_docling_installed_it_reads_nothing_and_never_raises(monkeypatch):
    monkeypatch.setattr(ocr_docling, "available", lambda: False)
    assert ocr_docling.read_image(_img()) == ""


def test_a_failing_docling_page_falls_back_and_an_import_problem_stops_further_tries(monkeypatch):
    monkeypatch.setattr(ocr_docling, "available", lambda: True)
    monkeypatch.setattr(ocr_docling, "_failed", False)

    def boom():
        raise ImportError("docling models missing")
    monkeypatch.setattr(ocr_docling, "_get", boom)
    assert ocr_docling.read_image(_img()) == ""
    assert ocr_docling._failed is True


def test_a_good_docling_reading_is_used_when_the_engine_is_docling(monkeypatch):
    monkeypatch.setattr(settings, "OCR_ENGINE", "docling")
    monkeypatch.setattr(ocr_docling, "read_image", lambda img: GOOD)
    assert dss.ocr_upright(_img()) == GOOD


def test_tesseract_only_never_calls_docling(monkeypatch):
    monkeypatch.setattr(settings, "OCR_ENGINE", "tesseract")
    monkeypatch.setattr(ocr_docling, "read_image", lambda img: pytest.fail("docling was called"))
    monkeypatch.setattr(dss.pytesseract, "image_to_string", lambda *a, **k: "tesseract read this page properly with enough ordinary english words in it to score well enough")
    assert "tesseract read" in dss.ocr_upright(_img())


def test_a_docling_reading_that_is_gibberish_falls_back_to_tesseract(monkeypatch):
    monkeypatch.setattr(settings, "OCR_ENGINE", "docling")
    monkeypatch.setattr(ocr_docling, "read_image", lambda img: "|| ## ~~ ^^")
    monkeypatch.setattr(dss.pytesseract, "image_to_string", lambda *a, **k: "tesseract read this page properly with enough ordinary english words in it to score well enough")
    assert "tesseract read" in dss.ocr_upright(_img())
