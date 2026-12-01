"""Docling as the document reader (MIT licence): reads a page picture into text, keeping table rows together, Chinese and English. Runs on this computer only: no network call, no upload.

It is optional at install time. When Docling is not installed (or fails on a page) `read_image` returns "" and the caller carries on with Tesseract, so the app never loses its reader. The models Docling needs
are put in place when the image is built (Dockerfile build argument WITH_DOCLING=1), never fetched while the app runs.

What it does NOT do: it gives text and lines, not the box of every word, so the redaction painter keeps using Tesseract word boxes. And no OCR reads handwriting reliably: every amount, PO number and date
read this way still says "needs a person to confirm"."""
import importlib.util
import os
import tempfile
from typing import Any

from app.core.logging import logger

_converter: Any = None
_failed = False


def available() -> bool:
    try:
        return importlib.util.find_spec("docling") is not None
    except Exception:  # noqa: BLE001
        return False


def _get() -> Any:
    global _converter
    if _converter is None:
        from docling.document_converter import DocumentConverter

        _converter = DocumentConverter()
    return _converter


def read_image(img: Any) -> str:
    """The text Docling reads from a PIL image, or "" when Docling is missing, switched off by an earlier failure, or reads nothing. Never raises."""
    global _failed
    if _failed or not available():
        return ""
    fd, path = tempfile.mkstemp(suffix=".png")
    try:
        os.close(fd)
        img.convert("RGB").save(path, "PNG")
        text = _get().convert(path).document.export_to_markdown()
        return (text or "").strip()
    except Exception as exc:  # noqa: BLE001 - one bad page, or a missing model, must not stop reading: Tesseract takes over
        logger.warning("Docling could not read a page (%s); using Tesseract", type(exc).__name__)
        if isinstance(exc, (ImportError, OSError)):
            _failed = True                                             # not installed properly or models missing: stop trying until restart
        return ""
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
