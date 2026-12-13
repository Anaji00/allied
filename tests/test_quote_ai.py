"""Vendor-quote reading with the free AI (masked, never saved) and the forwarder freight request draft (weights only, never sent). Temp DB; the AI is a fake."""
import re

import pytest

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, LandedCostSheetDB
from app.services import quote_ai
from app.services.ai import providers
from app.services.ai.providers import AIProvider, AIUnavailableError, MaskingProvider
from tests.test_customer_quote import H, VENDOR, _approved, client  # noqa: F401

TEXT = (f"Quotation from {VENDOR}\nContact: sales@zibo-supereal.example.cn\n1  Flex hose 5in ID x 120in   3   $1,040.00   $3,120.00\n"
        "2  Mounting bracket   3   $85.50   $256.50\nTotal $3,376.50\nFreight $450.00\nLead time 6 weeks\n")


class Fake(AIProvider):
    name = "fake"
    model = "fake-1"

    def __init__(self):
        self.prompts = []

    def structured(self, system, prompt, schema, images=None):
        self.prompts.append(prompt)
        ph = re.findall(r"\[AMOUNT_\d+_[0-9a-f]{8}\]", prompt)
        assert len(ph) >= 4, prompt
        return schema.model_validate({"items": [{"description": "Flex hose 5in ID x 120in", "quantity": "3", "unit_price": ph[0], "amount": ph[1]},
                                                {"description": "Mounting bracket", "quantity": "3", "unit_price": ph[2], "amount": ph[3]}], "freight": ph[-1] if len(ph) > 5 else None, "lead_time": "6 weeks"})


@pytest.fixture
def masked_fake():
    fake = Fake()
    providers.use_provider(MaskingProvider(fake))
    yield fake
    providers.use_provider(None)


def test_the_ai_reads_the_quote_only_through_the_mask_and_the_figures_come_back_unsaved(masked_fake, monkeypatch):
    monkeypatch.setattr(settings, "AI_LOCAL_ONLY", False)
    with SessionLocal() as db:
        before = db.query(LandedCostSheetDB).count()
    out = quote_ai.read_vendor_quote(TEXT, {"email": "op@alliedweldingsystems.com", "role": "OPERATOR"})
    sent = masked_fake.prompts[0]
    assert "$1,040.00" not in sent and "1,040" not in sent and "zibo" not in sent.casefold() and "zibo-supereal" not in sent.casefold()    # names, emails and amounts never left
    assert out["saved"] is False and out["editable"] is True and out["proposal"] is True and "free AI" in out["source"]
    assert [(x["quantity"], x["unit_cost"], x["amount"]) for x in out["lines"]] == [("3", "1040.00", "3120.00"), ("3", "85.50", "256.50")]
    assert all(x["check"] and x["read_by"] == "ai" and x["also_found_by_rules"] for x in out["lines"])
    with SessionLocal() as db:
        assert db.query(LandedCostSheetDB).count() == before                                                  # nothing was saved


def test_with_ai_off_the_rules_read_it_and_say_so(monkeypatch):
    monkeypatch.setattr(settings, "AI_LOCAL_ONLY", True)
    out = quote_ai.read_vendor_quote(TEXT, {"email": "op@alliedweldingsystems.com", "role": "OPERATOR"})
    assert len(out["lines"]) == 2 and all(x["read_by"] == "rules" for x in out["lines"]) and "AI_LOCAL_ONLY" in out["source"] and out["saved"] is False
    with pytest.raises(quote_ai.QuoteAiError):
        quote_ai.read_vendor_quote("   ", {"email": "x", "role": "OPERATOR"})


def test_an_unavailable_ai_falls_back_to_the_rules(monkeypatch):
    class Down(AIProvider):
        name = "down"
        model = "d"

        def structured(self, *a, **k):
            raise AIUnavailableError("The free AI is busy; try again in a minute.")

    providers.use_provider(Down())
    try:
        monkeypatch.setattr(settings, "AI_LOCAL_ONLY", False)
        out = quote_ai.read_vendor_quote(TEXT, {"email": "op@alliedweldingsystems.com", "role": "OPERATOR"})
    finally:
        providers.use_provider(None)
    assert len(out["lines"]) == 2 and "busy" in out["source"]


def test_the_forwarder_request_is_a_draft_with_weights_and_no_prices_customer_or_vendor(client):
    sid, r = _approved(client)
    res = client.post(f"/api/v1/quote-sheets/{sid}/forwarder-request", json={"to": "ops@fastfreight.example.test", "note": "Please quote door to port."}, headers=H("OPERATOR"))
    assert res.status_code == 200, res.text
    j = res.json()
    assert j["drafted"] is True and j["total_weight_kg"] == "120" and j["items_without_weight"] == []
    with SessionLocal() as db:
        a = db.get(AssistantActionDB, j["action_id"])
        text = str(a.args)
    assert a.status == "PENDING" and "kg each" in text and "$" not in text and "Zibo" not in text and "Owens" not in text and "500" not in text
    bad = client.post(f"/api/v1/quote-sheets/{sid}/forwarder-request", json={"to": "ops@fastfreight.example.test", "note": "price is $500"}, headers=H("OPERATOR"))
    assert bad.status_code == 422
    assert client.post(f"/api/v1/quote-sheets/{sid}/forwarder-request", json={"to": "not an address"}, headers=H("OPERATOR")).status_code == 422
    assert client.post(f"/api/v1/quote-sheets/{sid}/forwarder-request", json={"to": "a@b.test"}, headers=H("VIEWER")).status_code == 403
    assert client.post("/api/v1/quote-sheets/read-vendor-quote-ai", json={"text": TEXT, "sheet_id": sid}, headers=H("VIEWER")).status_code == 403


def test_the_three_request_shapes_a_pdf_list_a_bare_inquiry_and_drawings(client):
    from app.services import demo_fixtures as fx

    u = {"email": "op@alliedweldingsystems.com", "role": "OPERATOR"}
    pdf = quote_ai.read_request(fx.RFQ_EMAIL_WITH_PDF["body"], fx.RFQ_EMAIL_WITH_PDF["attachments"], u)
    assert pdf["shape"] == "email_with_list" and [i["quantity"] for i in pdf["items"]] == ["20", "4", "2"] and all(i["check"] for i in pdf["items"]) and pdf["saved"] is False
    bare = quote_ai.read_request(fx.RFQ_BARE_INQUIRY["body"], fx.RFQ_BARE_INQUIRY["attachments"], u)
    assert bare["shape"] == "bare_inquiry" and bare["items"] == [] and bare["nothing_to_read"] is True and "type the items in" in bare["message"].lower() and bare["can_draft_vendor_request"] is True
    dr = quote_ai.read_request(fx.RFQ_DRAWINGS_WITH_EXPLANATION["body"], fx.RFQ_DRAWINGS_WITH_EXPLANATION["attachments"], u)
    assert dr["shape"] == "drawings_with_explanation" and dr["nothing_to_read"] is True and len(dr["drawings"]) == 2
    res = client.post("/api/v1/quote-sheets/read-request", json={"text": fx.RFQ_BARE_INQUIRY["body"]}, headers=H("OPERATOR"))
    assert res.status_code == 200 and res.json()["nothing_to_read"] is True
    assert client.post("/api/v1/quote-sheets/read-request", json={"text": "x"}, headers=H("VIEWER")).status_code == 403


def test_a_bare_inquiry_still_gets_a_vendor_request_drafted_from_its_own_words(monkeypatch):
    from app.services import demo_fixtures as fx, vendor_price_request as vpr
    from app.services.coordination import jobs, rfqs
    from tests.test_adversary_po import BOSS

    r = rfqs.create({"customer": fx.CUSTOMER, "subject": fx.RFQ_BARE_INQUIRY["subject"], "summary": fx.RFQ_BARE_INQUIRY["body"], "items": []}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    monkeypatch.setattr(vpr, "_master_email", lambda name: "sales@redwood-kilns.example.test")
    out = vpr.drafts(j["ref"], [{"vendor": fx.VENDOR, "email": "sales@redwood-kilns.example.test"}], "", BOSS)
    assert out["items_from"] == "request_text" and len(out["drafted"]) == 1, out
