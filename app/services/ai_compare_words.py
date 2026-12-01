"""What the drawing comparison found, in plain sentences for the engineer. Pure rules over the comparison's own result (no AI, nothing sent): the red/blue overlay stays the proof,
these lines only say in words what it shows. Every number printed is a number the comparison returned. The posted result is treated as untrusted: every part is checked for its
shape, lists are capped, and text is cut, so a malformed or oversized post gives a short answer, never an error."""
from typing import Any, Dict, List

_LIMIT = 8
_WARNINGS = 8
_WARNING_CHARS = 240


def _d(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _vals(value: Any) -> List[Any]:
    """A list of plain numbers or short strings from whatever was posted ([] when it is not a list)."""
    if not isinstance(value, (list, tuple)):
        return []
    return [v for v in value[:200] if isinstance(v, (int, float, str)) and not isinstance(v, bool)]


def _list(values: Any, unit: str = "") -> str:
    vals = _vals(values)
    shown = [str(v)[:40] for v in vals][:_LIMIT]
    more = len(vals) - len(shown)
    return ", ".join(shown) + (f" {unit}" if unit and shown else "") + (f" and {more} more" if more > 0 else "")


def _size(value: Any) -> str:
    vals = _vals(value)[:2]
    return "[" + ", ".join(str(v)[:20] for v in vals) + "]"


def in_words(result: Any) -> Dict[str, Any]:
    """{headline, lines[]}: headline = the verdict in a sentence; lines = one short sentence per kind of difference found, most important first."""
    if not isinstance(result, dict):
        return {"headline": "There is no comparison to describe.", "lines": []}
    lines: List[str] = []
    pct = result.get("changed_percent")
    pct = pct if isinstance(pct, (int, float)) and not isinstance(pct, bool) else None
    verdict = str(result.get("verdict") or "")[:30]
    pct_text = f" ({pct}% of the picture differs)" if pct is not None else ""
    headline = {"identical": "The two drawings look the same.", "minor differences": f"The two drawings are close, with small differences{pct_text}.",
                "different": f"The two drawings are different{pct_text}."}.get(verdict, "The comparison finished; read the lines below.")
    geo = _d(result.get("geometry"))
    size = _d(geo.get("size_mm"))
    if size.get("changed") is True:
        lines.append(f"Overall size: {_size(size.get('first'))} mm on the first drawing and {_size(size.get('second'))} mm on the second.")
    holes = _d(geo.get("circle_diameters_mm"))
    if _vals(holes.get("only_on_first")) or _vals(holes.get("only_on_second")):
        parts = []
        if _vals(holes.get("only_on_first")):
            parts.append(f"hole sizes only on the first drawing: {_list(holes.get('only_on_first'), 'mm')}")
        if _vals(holes.get("only_on_second")):
            parts.append(f"hole sizes only on the second drawing: {_list(holes.get('only_on_second'), 'mm')}")
        lines.append("Holes: " + "; ".join(parts) + ".")
    dims = _d(geo.get("dimensions_mm"))
    if _vals(dims.get("only_on_first")) or _vals(dims.get("only_on_second")):
        parts = []
        if _vals(dims.get("only_on_first")):
            parts.append(f"only on the first: {_list(dims.get('only_on_first'), 'mm')}")
        if _vals(dims.get("only_on_second")):
            parts.append(f"only on the second: {_list(dims.get('only_on_second'), 'mm')}")
        lines.append("Dimensions: " + "; ".join(parts) + ".")
    warnings = result.get("warnings")
    for w in (warnings if isinstance(warnings, (list, tuple)) else [])[:_WARNINGS]:
        if isinstance(w, str) and w.strip():
            lines.append(" ".join(w.split())[:_WARNING_CHARS])
    nums = _d(result.get("numbers"))
    if _vals(nums.get("only_on_first")) or _vals(nums.get("only_on_second")):
        parts = []
        if _vals(nums.get("only_on_first")):
            parts.append(f"only on the first: {_list(nums.get('only_on_first'))}")
        if _vals(nums.get("only_on_second")):
            parts.append(f"only on the second: {_list(nums.get('only_on_second'))}")
        lines.append("Numbers in the text: " + "; ".join(parts) + ".")
    text = _d(result.get("text"))
    if _vals(text.get("only_on_first")) or _vals(text.get("only_on_second")):
        lines.append(f"Wording that differs: {len(_vals(text.get('only_on_first')))} line(s) only on the first drawing, {len(_vals(text.get('only_on_second')))} only on the second.")
    if not lines and verdict == "identical":
        lines.append("No differences in holes, dimensions, numbers or wording were found.")
    lines.append("This is a reading aid built only from the comparison you sent. The engineer still approves or returns the drawing, and the red and blue overlay shows every difference.")
    return {"headline": headline, "lines": lines}
