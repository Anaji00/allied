"""A second, independent look at a cleaned PDF before it can go to a vendor. It does not use the redaction matcher or the terms at all: it checks the file's STRUCTURE, so a mistake in the first pass (or a
file that was cleaned by some other tool) is caught by a different method.

What it checks on the finished file:
  - no text layer (the cleaned copy is made of page pictures, so any extractable word is a leak);
  - no metadata, XMP, bookmarks, annotations, form fields, links or embedded files;
  - the "bad redaction" pattern (the idea behind Free Law Project's X-Ray): words that are still in the file underneath a filled dark box. Done here with PyMuPDF so no extra package is installed
    (X-Ray pins an exact PyMuPDF version and pulls in an HTTP stack this app does not need).
Nothing here reads the real database or sends anything anywhere."""
from typing import Any, Dict, List

DARK = 0.25                      # a fill whose every colour part is below this counts as black


def _is_dark(color: Any) -> bool:
    if not color:
        return False
    try:
        return all(float(c) <= DARK for c in color)
    except (TypeError, ValueError):
        return False


def hidden_under_boxes(data: bytes, max_pages: int = 60) -> List[Dict[str, Any]]:
    """Words that are still extractable from under a filled dark box: [{page, text}]. The text is only reported as a count and a short mask, never copied out in full."""
    import fitz

    out: List[Dict[str, Any]] = []
    doc = fitz.open(stream=data, filetype="pdf")
    try:
        for i, page in enumerate(doc, start=1):
            if i > max_pages:
                break
            boxes = [d["rect"] for d in page.get_drawings() if d.get("fill") is not None and _is_dark(d.get("fill")) and float(d.get("fill_opacity", 1) or 1) >= 0.95 and d.get("rect") is not None]
            if not boxes:
                continue
            for w in page.get_text("words") or []:
                r = fitz.Rect(w[:4])
                area = r.get_area() or 1.0
                if any((r & b).get_area() / area >= 0.6 for b in boxes):
                    out.append({"page": i, "text": (w[4][:1] + "*" * max(0, len(w[4]) - 1))[:12]})
    finally:
        doc.close()
    return out


def structure_problems(data: bytes) -> List[Dict[str, Any]]:
    """Everything in a cleaned PDF that should not be there: [{page, where, detail}]. Empty means the structure is clean."""
    import fitz

    problems: List[Dict[str, Any]] = []
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception:  # noqa: BLE001
        return [{"page": 0, "where": "file", "detail": "the cleaned file could not be opened"}]
    try:
        if doc.needs_pass:
            return [{"page": 0, "where": "file", "detail": "the cleaned file is password protected"}]
        meta = {k: v for k, v in (doc.metadata or {}).items() if v and k not in ("format", "encryption")}
        if meta:
            problems.append({"page": 0, "where": "metadata", "detail": f"{len(meta)} metadata field(s) are set"})
        xml = doc.get_xml_metadata() if hasattr(doc, "get_xml_metadata") else ""
        if xml and xml.strip():
            problems.append({"page": 0, "where": "xmp metadata", "detail": "XMP metadata is present"})
        if doc.get_toc():
            problems.append({"page": 0, "where": "bookmarks", "detail": "bookmarks are present"})
        names = doc.embfile_names() if hasattr(doc, "embfile_names") else []
        if names:
            problems.append({"page": 0, "where": "embedded file", "detail": f"{len(names)} file(s) are hidden inside"})
        for i, page in enumerate(doc, start=1):
            if (page.get_text() or "").strip():
                problems.append({"page": i, "where": "text layer", "detail": "the page still has extractable text"})
            if list(page.annots() or []):
                problems.append({"page": i, "where": "annotation", "detail": "the page has annotations"})
            if list(page.widgets() or []):
                problems.append({"page": i, "where": "form field", "detail": "the page has form fields"})
            if page.get_links():
                problems.append({"page": i, "where": "link", "detail": "the page has links"})
    finally:
        doc.close()
    if not problems:
        under = hidden_under_boxes(data)
        if under:
            problems.append({"page": under[0]["page"], "where": "text under a box", "detail": f"{len(under)} word(s) are still in the file underneath a black box"})
    return problems
