"""A manager's summary of a job's discussion: what the engineers need, what is blocked, what management must decide, each point tied to the message it came from.
It only reads and suggests: nothing is posted, sent or changed. With no AI (or when the AI answer cannot be checked) plain word rules sort the lines instead and say so.
Each point's numbers are checked against its source message; a point whose numbers are not in that message is marked "check this"."""
import re
from typing import Any, Dict, List

from app.services.ai import features
from app.services.ai.providers import AIUnavailableError

_BLOCK = re.compile(r"(?i)\bwaiting (?:for|on)\b|\bblocked\b|\bon hold\b|\bcan(?:'|no)t\b|\bcannot\b|\bstuck\b|\bnot (?:yet )?(?:received|approved|ready)\b|\bdelay")
_DECIDE = re.compile(r"(?i)\bplease (?:approve|decide|confirm)\b|\bneeds? (?:approval|a decision)\b|\bok to\b|\bshould we\b|\bdo we\b|\bapprove\b|\bwhich (?:one|option)\b")
_NEED = re.compile(r"(?i)\b(?:need|needs|please send|please provide|missing|require[sd]?)\b|\?\s*$")
_NUM = re.compile(r"\d+(?:[.,]\d+)?")


class ThreadSummaryError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _messages(item_type: str, item_ref: str, user: Dict[str, Any]) -> List[Dict[str, str]]:
    from app.services.coordination import updates

    try:
        thread = updates.thread(item_type, item_ref, me=str(user.get("email") or ""), lang="en", include_notes=True)
    except updates.UpdateError as exc:
        raise ThreadSummaryError(404, str(exc))
    except Exception:  # noqa: BLE001 - an unknown item or unreadable thread is "nothing to summarise", not a crash
        raise ThreadSummaryError(404, "There is nothing to summarise for that item.")
    flat: List[Dict[str, str]] = []
    for c in thread:
        for m in [c] + list(c.get("replies") or []):
            if m.get("removed"):
                continue
            tr = m.get("translation") or {}
            body = " ".join(str((tr.get("text") if isinstance(tr, dict) and tr.get("text") else m.get("body")) or "").split())
            if body:
                flat.append({"author": str(m.get("author_name") or m.get("author_email") or "someone"), "at": str(m.get("created_at") or "")[:10], "text": body[:1200]})
    return flat[-80:]


def _by_rules(msgs: List[Dict[str, str]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {"engineer_needs": [], "blocked": [], "management_decides": []}
    for i, m in enumerate(msgs, 1):
        for sentence in re.split(r"(?<=[.!?])\s+", m["text"]):
            s = sentence.strip()
            if not s:
                continue
            for key, pat in (("management_decides", _DECIDE), ("blocked", _BLOCK), ("engineer_needs", _NEED)):
                if pat.search(s):
                    out[key].append({"text": s[:240], "source": i})
                    break
    return {k: v[:8] for k, v in out.items()}


_WORD = re.compile(r"[a-z]{4,}")
_MAX_POINTS = 8
_MAX_TEXT = 240


def _words_missing(point_text: str, source_text: str) -> bool:
    """True when more than half of the point's content words (4+ letters) are not in the message it cites: it may be a claim the message does not make."""
    words = set(_WORD.findall(point_text.casefold()))
    if not words:
        return False
    said = set(_WORD.findall(source_text.casefold()))
    return sum(1 for w in words if w not in said) / len(words) > 0.5


def _check(points: List[Any], msgs: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    clean = []
    for p in points:
        if len(clean) >= _MAX_POINTS:
            break
        d = dict(p) if isinstance(p, dict) else p.model_dump()
        src = d.get("source")
        if isinstance(src, bool) or not isinstance(src, int) or not 1 <= src <= len(msgs):
            continue                                                  # a point that cites no real message is dropped
        d["text"] = " ".join(str(d.get("text") or "").split())[:_MAX_TEXT]
        if not d["text"]:
            continue
        said = set(_NUM.findall(msgs[src - 1]["text"]))
        d["check_numbers"] = any(n not in said for n in _NUM.findall(d["text"]))
        d["check_words"] = _words_missing(d["text"], msgs[src - 1]["text"])
        d["check_this"] = bool(d["check_numbers"] or d["check_words"])
        d["from"] = {"author": msgs[src - 1]["author"], "at": msgs[src - 1]["at"], "text": msgs[src - 1]["text"]}
        clean.append(d)
    return clean


def summarize(item_type: str, item_ref: str, user: Dict[str, Any]) -> Dict[str, Any]:
    msgs = _messages(item_type, item_ref, user)
    if not msgs:
        return {"messages": 0, "source": "none", "engineer_needs": [], "blocked": [], "management_decides": [], "note": "There are no comments or notes on this yet."}
    numbered = "\n".join(f"[{i}] {m['at']} {m['author']}: {m['text']}" for i, m in enumerate(msgs, 1))
    try:
        result, suggestion_id = features.summarize_thread(numbered, reference=f"{item_type}:{item_ref}", actor=str(user.get("email") or "system"))
        lists = {k: _check(getattr(result, k), msgs) for k in ("engineer_needs", "blocked", "management_decides")}
        how, sid = "ai", suggestion_id
    except AIUnavailableError:
        lists = {k: _check(v, msgs) for k, v in _by_rules(msgs).items()}
        how, sid = "rules", None
    return {"messages": len(msgs), "source": how, "suggestion_id": sid, **lists,
            "note": "A reading aid, not a record: every point shows the message it came from. Nothing was posted or changed."
                    + (" The AI was not used, so these lines were sorted by plain word rules." if how == "rules" else "")}
