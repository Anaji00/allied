"""A call summary can carry structured follow-ups (what, who, by when). The field is optional, so older answers still fit, and nothing is created from it by itself."""
from app.services.ai import features
from app.services.ai.features import CallSummary, FollowUp
from app.services.ai.providers import AIProvider


def _base(**extra):
    return dict(caller_name="Pat", company="Acme", reason="order_status", language="en", summary="Asked where the order is.", po_numbers=[],
                action_items=["Call back"], callback_needed=True, urgency="normal", **extra)


def test_an_older_answer_without_follow_ups_still_fits():
    s = CallSummary(**_base())
    assert s.follow_ups == []


def test_follow_ups_carry_what_who_and_when_and_unnamed_stays_empty():
    s = CallSummary(**_base(follow_ups=[{"what": "Send the ship date", "owner": "Karissa", "due": "2026-12-01"}, {"what": "Check the drawing revision"}]))
    assert s.follow_ups[0] == FollowUp(what="Send the ship date", owner="Karissa", due="2026-12-01")
    assert s.follow_ups[1].owner is None and s.follow_ups[1].due is None


def test_the_summarizer_asks_for_them_and_reads_them_back(monkeypatch):
    seen = {}

    class Fake(AIProvider):
        name = "fake"

        def status(self):
            return {"provider": "fake", "model": "m", "ready": True, "detail": ""}

        def structured(self, system, prompt, schema, images=None):
            seen["system"] = system
            return schema(**_base(follow_ups=[{"what": "Send the date", "owner": "Karissa", "due": None}]))

    from app.services.ai import providers

    providers.use_provider(Fake())
    try:
        summary, _sid = features.summarize_call("Hi, where is my order? Karissa will call me back.", "555-0100")
    finally:
        providers.use_provider(None)
    assert "follow_ups" in seen["system"] and "never write a price" in seen["system"]
    assert summary.follow_ups[0].owner == "Karissa"
