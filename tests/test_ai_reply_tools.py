"""The "Draft a reply" button's inline tools: POST /ai/rewrite, /ai/reply-add-status, /ai/reply-ask-missing, /ai/reply-draft.
A fake Groq (and the round-39 recorder for the masking check), a temporary database, nothing sent. Covers roles, the outbound-guard refusals (vendor name in a customer text, customer name in a
vendor text, formula-leading text), the no-money rule, the blank-key answer, and that every draft is only ever a waiting draft."""
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, MailLogDB, OrderDB, VendorJobDB
from app.services import ai_reply_tools as tools
from app.services.ai import providers
from app.services.coordination import blind, rfqs
from tests.conftest import staff_token
from tests.test_adversary_round39 import sent  # noqa: F401  (fixture: fake Groq HTTP + recorder that echoes the last message)

TAG = uuid.uuid4().hex[:5]
BOSS = {"email": f"boss-rt-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]


@pytest.fixture()
def api(auth_enforced):
    from app.main import app

    c = TestClient(app, raise_server_exceptions=False)
    heads = {r: {"Authorization": "Bearer " + staff_token(f"rt-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(path, role="OPERATOR", **body):
        return c.post("/api/v1/ai" + path, headers=({} if role is None else heads[role]), json=body)
    return call


class FakeAI(providers.AIProvider):
    """Answers with a fixed text and records what it was asked. Stands in for Groq."""
    name = "fake"

    def __init__(self, answer="Fixed text."):
        self.answer, self.calls = answer, []

    @property
    def model(self):
        return "fake"

    def status(self):
        return {"provider": "fake", "model": "fake", "ready": True}

    def text(self, system, prompt):
        self.calls.append((system, prompt))
        return self.answer(prompt) if callable(self.answer) else self.answer


@pytest.fixture()
def fake(monkeypatch):
    def install(answer="Fixed text."):
        f = FakeAI(answer)
        providers.use_provider(f)
        return f
    tools._seen.clear()
    yield install
    providers.use_provider(None)
    tools._seen.clear()


def _vendor_name():
    names = sorted(n for n in blind.vendor_names() if len(n) >= 5)
    if not names:
        pytest.skip("no master vendor")
    return names[0]


def _customer_name():
    names = sorted(n for n in blind.customer_names() if len(n) >= 5)
    if not names:
        pytest.skip("no master customer")
    return names[0]


# ============================================================================================ roles, shape
@pytest.mark.parametrize("path,body", [("/rewrite", {"text": "hi", "op": "shorter", "audience": "customer"}), ("/reply-add-status", {"text": "Hello", "order_ref": "x"}),
                                       ("/reply-ask-missing", {"text": "Hello", "rfq_id": 1}), ("/reply-draft", {"source": "email", "id": 1})])
def test_a_viewer_is_refused_and_nobody_without_a_login_gets_in(api, fake, path, body):
    fake()
    assert api(path, role="VIEWER", **body).status_code == 403
    assert api(path, role=None, **body).status_code in (401, 403)


def test_rewrite_does_each_op_and_says_what_was_checked(api, fake):
    ai = fake("Hi Sam, your order ships Friday.")
    for op in ("shorter", "friendlier", "formal", "spelling"):
        out = api("/rewrite", text="Hello Sam, we wanted to let you know that your order ships on Friday.", op=op, audience="customer")
        assert out.status_code == 200, out.text
        j = out.json()
        assert j["text"] == "Hi Sam, your order ships Friday." and j["ai"] is True and j["guard"]["ok"] is True and "no vendor names" in j["guard"]["checked"]
    systems = " ".join(s for s, _p in ai.calls)
    assert "shorter" in systems.lower() and "friendlier" in systems.lower() and "formal" in systems.lower() and "spelling" in systems.lower()
    assert "never name a vendor" in systems


@pytest.mark.parametrize("body", [{"text": "", "op": "shorter"}, {"text": "x" * 8001, "op": "shorter"}, {"text": "Hi", "op": "translate"}, {"text": "Hi", "op": "shorter", "audience": "press"},
                                  {"text": 5, "op": "shorter"}, {"text": "Hi", "op": ["shorter"]}, {"op": "shorter"}, {"text": "Hi", "op": "shorter", "job": "NO-SUCH-JOB"}])
def test_bad_input_is_a_plain_4xx_never_a_500(api, fake, body):
    ai = fake()
    out = api("/rewrite", **body)
    assert out.status_code in (404, 422), (body, out.status_code, out.text[:120])
    assert isinstance(out.json()["detail"], str) and not ai.calls


# ============================================================================================ the guard on rewrite
def test_a_vendor_name_in_a_customer_text_is_refused_before_the_ai_sees_it(api, fake):
    ai = fake()
    v = _vendor_name()
    out = api("/rewrite", text=f"Hello, {v} will ship your parts on Friday.", op="friendlier", audience="customer")
    assert out.status_code == 422 and "vendor" in out.json()["detail"].lower() and not ai.calls


def test_a_rewrite_that_brings_a_vendor_name_in_is_refused_too(api, fake):
    v = _vendor_name()
    fake(lambda prompt: prompt + f" Made by {v}.")
    out = api("/rewrite", text="Your parts ship Friday.", op="friendlier", audience="customer")
    assert out.status_code == 422 and "vendor" in out.json()["detail"].lower()


def test_a_customer_name_in_a_vendor_text_is_refused(api, fake):
    ai = fake()
    c = _customer_name()
    out = api("/rewrite", text=f"Please make 20 liners for {c}, due Friday.", op="shorter", audience="vendor")
    assert out.status_code == 422 and "customer" in out.json()["detail"].lower() and not ai.calls
    fake(lambda prompt: prompt + f" This is for {c}.")
    out = api("/rewrite", text="Please make 20 liners, due Friday.", op="formal", audience="forwarder")
    assert out.status_code == 422 and "customer" in out.json()["detail"].lower()


@pytest.mark.parametrize("line", ["=HYPERLINK(\"http://x\",\"click\")", "@SUM(1+1)", "+cmd|' /C calc'!A0", "-2+3+cmd|'x'", "Hello\n=1+1\nThanks"])
def test_formula_leading_text_is_refused_in_and_out(api, fake, line):
    ai = fake()
    out = api("/rewrite", text=line, op="spelling", audience="internal")
    assert out.status_code == 422 and "formula" in out.json()["detail"] and not ai.calls
    fake(lambda prompt: "Hello\n" + line)
    out = api("/rewrite", text="Hello there", op="spelling", audience="internal")
    assert out.status_code == 422 and "formula" in out.json()["detail"]


def test_a_dash_bullet_and_a_plain_negative_number_are_not_formulas(api, fake):
    fake("- first point\n- second point\nTemperature -5 C")
    out = api("/rewrite", text="first point\nsecond point\nTemperature minus 5 C", op="formal", audience="internal")
    assert out.status_code == 200, out.text


def test_a_rewrite_may_not_add_an_amount_for_a_role_that_cannot_see_money(api, fake):
    fake("Your parts ship Friday and cost $1,200.00 in total.")
    out = api("/rewrite", role="OPERATOR", text="Your parts ship Friday.", op="friendlier", audience="customer")
    assert out.status_code == 422 and "amount" in out.json()["detail"]
    ok = api("/rewrite", role="MANAGER", text="Your parts ship Friday.", op="friendlier", audience="customer")
    assert ok.status_code == 200


def test_an_amount_the_person_typed_themselves_may_stay(api, fake):
    fake("Hello, the total is $500.00 as agreed.")
    out = api("/rewrite", role="OPERATOR", text="hello the total is $500.00 as agreed", op="spelling", audience="internal")
    assert out.status_code == 200


# ============================================================================================ the AI is optional, and masked
@pytest.mark.parametrize("local_only,key", [(False, ""), (True, "")])
def test_with_no_key_or_ai_off_the_text_comes_back_unchanged_with_a_plain_note(api, monkeypatch, local_only, key):
    providers.use_provider(None)
    monkeypatch.setattr(settings, "AI_LOCAL_ONLY", local_only)
    monkeypatch.setattr(settings, "AI_PROVIDER", "groq")
    monkeypatch.setattr(settings, "AI_FALLBACK_PROVIDER", "")
    monkeypatch.setattr(settings, "GROQ_API_KEY", key)
    tools._seen.clear()
    out = api("/rewrite", text="Hello Sam, your order ships Friday.", op="friendlier", audience="customer")
    assert out.status_code == 200
    j = out.json()
    assert j["text"] == "Hello Sam, your order ships Friday." and j["ai"] is False and j["changed"] is False and "not available" in j["note"]


def test_a_busy_engine_is_a_429_with_a_plain_sentence(api, monkeypatch):
    class Busy(FakeAI):
        def text(self, system, prompt):
            raise providers.AIRateLimitedError("Groq is busy")
    providers.use_provider(Busy())
    tools._seen.clear()
    try:
        out = api("/rewrite", text="Hello", op="shorter", audience="internal")
    finally:
        providers.use_provider(None)
    assert out.status_code == 429 and "busy" in out.json()["detail"].lower()


def test_one_person_cannot_use_up_the_free_engine(api, fake):
    fake("ok")
    codes = [api("/rewrite", text=f"Hello {i}", op="shorter", audience="internal").status_code for i in range(tools._LIMIT + 3)]
    assert codes[: tools._LIMIT] == [200] * tools._LIMIT and set(codes[tools._LIMIT:]) == {429}
    assert api("/rewrite", role="MANAGER", text="Hello", op="shorter", audience="internal").status_code == 200       # another person is not held up


def test_the_text_sent_to_the_hosted_ai_is_masked_first(api, sent):
    c = _customer_name()
    out = api("/rewrite", text=f"Hello, a note for {c}: write to buyer@secretco.example about PO 4500123456.", op="spelling", audience="internal")
    assert out.status_code == 200, out.text
    outgoing = " ".join(str(m.get("content")) for b in sent["bodies"] for m in b.get("messages") or [])
    assert sent["bodies"] and c not in outgoing and "buyer@secretco.example" not in outgoing, outgoing[:300]


# ============================================================================================ add a status sentence
def _order(vendor="Zorbex Castings", promised="2026-12-20", shipped=None):
    po = f"V-{uuid.uuid4().hex[:6].upper()}"
    so, cpo = f"SO{uuid.uuid4().int % 10**6:06d}", f"CPO-{uuid.uuid4().hex[:6].upper()}"
    with SessionLocal() as db:
        db.add(OrderDB(order_id=uuid.uuid4().hex[:12], customer_po_number=cpo, sales_order_number=so, customer_id="C-9", customer_name=f"Zenith Test {TAG}", purchase_orders={vendor: po}))
        db.add(VendorJobDB(vendor=vendor, description="liners", po_number=po, promised_on=promised, shipped_on=shipped))
        db.commit()
    return so, cpo, vendor


def test_the_status_sentence_is_customer_safe_and_goes_after_the_greeting(api, fake):
    ai = fake()
    so, cpo, vendor = _order()
    out = api("/reply-add-status", text="Hello Sam,\n\nThanks for your note.\n\nBest regards,\nAllied", order_ref=cpo)
    assert out.status_code == 200, out.text
    j = out.json()
    lines = j["text"].split("\n")
    assert lines[0] == "Hello Sam," and lines[2].startswith("Update on your order") and f"your PO {cpo}" in j["text"] and "Dec 20, 2026" in j["text"]
    assert vendor not in j["text"] and so not in j["text"] and "$" not in j["text"] and not ai.calls and j["ai"] is False


def test_asking_twice_replaces_the_sentence_and_never_doubles_it(api):
    so, cpo, _v = _order()
    first = api("/reply-add-status", text="Hello,\n\nThanks.", order_ref=cpo).json()["text"]
    second = api("/reply-add-status", text=first, order_ref=cpo).json()["text"]
    assert second.count("Update on your order") == 1 and second == first


def test_a_shipped_order_says_so_and_a_text_with_no_greeting_gets_it_on_top(api):
    so, cpo, _v = _order(promised="2026-12-01", shipped="2026-12-03")
    j = api("/reply-add-status", text="Quick note below.", order_ref=so).json()
    assert j["text"].startswith("Update on your order") and "shipped" in j["text"].lower() and j["text"].endswith("Quick note below.")


def test_the_persons_own_words_naming_a_vendor_are_refused_with_the_guards_sentence(api):
    so, cpo, _v = _order()
    out = api("/reply-add-status", text=f"Hello,\n\n{_vendor_name()} is making your parts.", order_ref=cpo)
    assert out.status_code == 422 and "vendor" in out.json()["detail"].lower()


@pytest.mark.parametrize("body", [{"text": "Hi"}, {"text": "Hi", "order_ref": "NOPE-0000"}, {"text": "Hi", "job": "NO-SUCH"}, {"text": "", "order_ref": "x"}, {"text": "Hi", "order_ref": "%"}])
def test_status_with_nothing_to_go_on_is_a_plain_4xx(api, body):
    out = api("/reply-add-status", **body)
    assert out.status_code in (404, 422) and isinstance(out.json()["detail"], str)


# ============================================================================================ ask for what is missing
def test_questions_are_added_only_for_what_the_request_does_not_say(api, fake):
    ai = fake()
    r = rfqs.create({"customer": f"Acme {TAG}", "subject": "liner plates", "items": [{"description": "liner plate", "quantity": 4}]}, BOSS, announce=False)
    out = api("/reply-ask-missing", text="Hello,\n\nThanks for your request.\n\nBest regards,\nAllied", rfq_id=r["number"])
    assert out.status_code == 200, out.text
    j = out.json()
    assert "quantity" not in j["missing"] and {"dimensions", "material", "deadline"} <= set(j["missing"]) and not ai.calls
    assert "- What are the dimensions" in j["text"] and "How many pieces" not in j["text"]
    assert j["text"].index("To quote this accurately") < j["text"].index("Best regards")           # the questions sit above the sign-off


def test_when_the_request_says_it_all_nothing_is_added(api):
    r = rfqs.create({"customer": f"Beta {TAG}", "subject": "AR400 plate 10 mm x 500 mm, 6 pcs, need by Dec 20, drawing attached", "items": [{"description": "AR400 plate 10 mm", "quantity": 6}]}, BOSS, announce=False)
    j = api("/reply-ask-missing", text="Hello,\n\nThanks.", rfq_id=r["number"]).json()
    assert j["missing"] == [] and j["text"] == "Hello,\n\nThanks."


@pytest.mark.parametrize("body", [{"text": "Hi"}, {"text": "Hi", "rfq_id": "NOPE-9"}, {"text": "Hi", "job": "NO-SUCH"}, {"text": "", "rfq_id": 1}, {"text": "Hi", "rfq_id": {"a": 1}}])
def test_ask_missing_with_nothing_to_go_on_is_a_plain_4xx(api, body):
    out = api("/reply-ask-missing", **body)
    assert out.status_code in (404, 422), (body, out.status_code, out.text[:100])


# ============================================================================================ saved as a draft
def _pending(aid):
    with SessionLocal() as db:
        a = db.get(AssistantActionDB, aid)
        return dict(a.args or {}), a.status


def test_an_rfq_reply_is_a_waiting_draft_with_the_questions_and_no_vendor_or_price(api):
    r = rfqs.create({"customer": f"Gamma {TAG}", "subject": "wear plate", "contact_email": f"buyer-{TAG}@gamma-test.example", "items": [{"description": "plate", "quantity": 2}]}, BOSS, announce=False)
    out = api("/reply-draft", source="rfq", id=r["number"])
    assert out.status_code == 200, out.text
    j = out.json()
    args, status = _pending(j["action_id"])
    assert j["drafted"] is True and status == "PENDING" and args["_audience"] == "customer" and args["to"] == f"buyer-{TAG}@gamma-test.example"
    assert "dimensions" in j["body"].lower() and j["version"] and "Nothing was sent" in j["note"] and j["guard"]["ok"] is True
    assert _vendor_name() not in j["body"] and "$" not in j["body"]


def test_an_rfq_with_no_contact_address_is_a_plain_422(api):
    r = rfqs.create({"customer": f"Delta {TAG}", "subject": "no address", "items": [{"description": "plate", "quantity": 2}]}, BOSS, announce=False)
    out = api("/reply-draft", source="rfq", id=r["number"])
    assert out.status_code == 422 and isinstance(out.json()["detail"], str)


def test_an_email_reply_is_a_waiting_draft_and_never_sent(api):
    with SessionLocal() as db:
        m = MailLogDB(message_id=f"<rt-{uuid.uuid4().hex}@example.test>", folder="INBOX", sender=f"Buyer <buyer-{TAG}@epsilon-test.example>", subject="Where is my order?", direction="in", category="delivery_question",
                      summary="Customer asks where order 123 is.", outcome="LOGGED_ONLY")
        db.add(m)
        db.commit()
        mid = m.id
    out = api("/reply-draft", source="email", id=mid)
    assert out.status_code == 200, out.text
    j = out.json()
    if j["drafted"]:
        args, status = _pending(j["action_id"])
        assert status == "PENDING" and args["to"].lower() == f"buyer-{TAG}@epsilon-test.example"
    assert api("/reply-draft", source="email", id=99999999).status_code == 404


def test_a_vendor_job_reply_is_a_vendor_draft_with_the_dates_and_no_customer(api):
    vendors = [v for v in blind._matcher().vendors_cache.values() if v.get("email") and v.get("vendor_name")]
    if not vendors:
        pytest.skip("no master vendor with an email")
    with SessionLocal() as db:
        j = VendorJobDB(vendor=vendors[0]["vendor_name"], description="liners", po_number=f"V-{uuid.uuid4().hex[:5]}", promised_on="2026-12-15")
        db.add(j)
        db.commit()
        jid = j.id
    out = api("/reply-draft", source="vendor_job", id=jid)
    assert out.status_code == 200, out.text
    j = out.json()
    args, status = _pending(j["action_id"])
    assert status == "PENDING" and args["_audience"] == "vendor" and "Dec 15, 2026" in j["body"] and j["guard"]["checked"][-1] == "no customer names"
    assert api("/reply-draft", source="vendor_job", id=99999999).status_code == 404


@pytest.mark.parametrize("body", [{"source": "fax", "id": 1}, {"source": "email"}, {"source": "email", "id": "abc"}, {"source": "rfq", "id": True}, {"source": ["rfq"], "id": 1}, {"id": 1}, {"source": "vendor_job", "id": "x"}])
def test_a_bad_draft_request_is_a_plain_4xx(api, body):
    out = api("/reply-draft", **body)
    assert out.status_code in (404, 422) and isinstance(out.json()["detail"], str)


def test_no_route_here_ever_sends_anything(api, fake, monkeypatch):
    from app.services import outbound_email_service as mod

    sent_mail = []
    monkeypatch.setattr(mod.outbound_email_service, "send", lambda *a, **k: sent_mail.append((a, k)), raising=False)
    fake("Hello, ok.")
    api("/rewrite", text="Hello", op="shorter", audience="internal")
    api("/reply-add-status", text="Hello", order_ref="x")
    api("/reply-ask-missing", text="Hello", rfq_id=1)
    api("/reply-draft", source="email", id=1)
    assert not sent_mail
