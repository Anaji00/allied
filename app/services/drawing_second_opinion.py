"""A "second opinion" on a drawing from an optional offline reader (eDOCr2), next to the normal reader. OFF by default (DRAWING_SECOND_OPINION).

Rules this module keeps:
  - what it returns is labelled "second opinion, not checked" and is NEVER saved as a fact or used to fill a form on its own: a person confirms every figure;
  - it runs on this machine only: no network call, no upload (eDOCr2 runs offline from model weights that are put in place on purpose);
  - when the reader is not installed (or the switch is off) it says so in plain words and returns nothing, it does not guess;
  - `compare_fields` only lines two readings up, field by field, so a person sees where they agree and where they differ."""
from typing import Any, Callable, Dict, Optional

from app.config import settings

LABEL = "Second opinion, not checked. Confirm every figure against the drawing."
FIELDS = ("drawing_number", "revision", "material", "title", "scale")


class SecondOpinionUnavailable(Exception):
    """The switch is off or the reader is not installed; the message says which, in words a person can read."""


def installed() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("edocr2") is not None
    except Exception:  # noqa: BLE001
        return False


def status() -> Dict[str, Any]:
    on, have = bool(settings.DRAWING_SECOND_OPINION), installed()
    note = "Off." if not on else ("Switched on, but the offline drawing reader (eDOCr2) is not installed on this computer." if not have else "On: the offline drawing reader gives a second opinion, not checked.")
    return {"enabled": on, "installed": have, "ready": on and have, "label": LABEL, "note": note}


def _clean(d: Any) -> Dict[str, str]:
    return {k: " ".join(str(v).split()) for k, v in (d or {}).items() if v not in (None, "") and " ".join(str(v).split())}


def compare_fields(existing: Dict[str, Any], second: Dict[str, Any]) -> Dict[str, Any]:
    """{matched, differing, only_existing, only_second}: field by field, ignoring case and spacing. Neither reading is called right."""
    a, b = _clean(existing), _clean(second)
    matched, differing = {}, {}
    for k in sorted(set(a) & set(b)):
        if a[k].lower() == b[k].lower():
            matched[k] = a[k]
        else:
            differing[k] = {"existing": a[k], "second_opinion": b[k]}
    return {"matched": matched, "differing": differing, "only_existing": {k: a[k] for k in sorted(set(a) - set(b))}, "only_second": {k: b[k] for k in sorted(set(b) - set(a))}, "label": LABEL}


def _default_reader(data: bytes, name: str) -> Dict[str, Any]:
    """The real eDOCr2 call. Its programming interface is not pinned here: until the owner approves putting it (and its weights, about 140 MB) on this computer, this reports it as unavailable."""
    raise SecondOpinionUnavailable("The offline drawing reader (eDOCr2) is not installed on this computer, so there is no second opinion.")


def second_opinion(data: bytes, name: str, existing: Optional[Dict[str, Any]] = None, reader: Optional[Callable[[bytes, str], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """The second reading of a drawing, and (when the normal reader's fields are given) how the two compare. Raises SecondOpinionUnavailable when off or not installed. Nothing is saved."""
    if not settings.DRAWING_SECOND_OPINION:
        raise SecondOpinionUnavailable("The second-opinion drawing reader is switched off.")
    got = (reader or _default_reader)(data, name)
    fields = {k: v for k, v in _clean(got).items() if k in FIELDS}
    out: Dict[str, Any] = {"label": LABEL, "fields": fields, "saved": False}
    if existing is not None:
        out["comparison"] = compare_fields(existing, fields)
    return out
