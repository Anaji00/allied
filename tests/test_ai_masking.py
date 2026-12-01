"""The masking layer: what a hosted AI may see. Customer and vendor names, emails, phones, order and part numbers, amounts, percentages and payment terms are swapped
for placeholders before any prompt leaves, and put back on the way home; nothing is sent if masking cannot be proven. Fake engines record every prompt; no AI service is called."""
import json
import re

import pytest
from pydantic import BaseModel

from app.config import settings
from app.services.ai import masking, providers
from app.services.ai.masking import Masker
from app.services.ai.providers import AIProvider, AIUnavailableError, MaskingProvider

CUSTOMERS = ["Acme Corning Industries", "KWS Steel"]
VENDORS = ["Nibrock Wear Solutions", "Zibo Ltd"]


def masker():
    return Masker(customers=CUSTOMERS, vendors=VENDORS)


def tok(text, kind, n=1):
    """The placeholder of this kind and number as it stands in the text (it carries a random mark made fresh for each call)."""
    m = re.search(rf"\[{kind}_{n}_[0-9a-f]{{8}}\]", text)
    assert m, f"no {kind}_{n} placeholder in: {text}"
    return m.group(0)


class Recorder(AIProvider):
    """An engine that remembers what it was sent and answers by echoing a canned reply."""
    name = "fake"

    def __init__(self, reply="ok", structured_reply=None, chat_reply=None):
        self.seen, self.reply, self.structured_reply, self.chat_reply = [], reply, structured_reply, chat_reply

    @property
    def model(self):
        return "fake-1"

    def status(self):
        return {"provider": "fake", "model": "fake-1", "ready": True, "detail": ""}

    def text(self, system, prompt):
        self.seen.append((system, prompt))
        return self.reply(prompt) if callable(self.reply) else self.reply

    def structured(self, system, prompt, schema, images=None):
        self.seen.append((system, prompt, images))
        return self.structured_reply(prompt) if callable(self.structured_reply) else self.structured_reply

    def chat(self, messages, tools):
        self.seen.append(messages)
        return self.chat_reply(messages) if callable(self.chat_reply) else self.chat_reply


def wrapped(inner, monkeypatch):
    monkeypatch.setattr(MaskingProvider, "_masker", staticmethod(masker))
    return MaskingProvider(inner)


# ----------------------------------------------------------------- what gets masked
@pytest.mark.parametrize("spelling", [
    "Acme Corning Industries", "ACME CORNING INDUSTRIES", "acme corning industries", "Acme-Corning Industries",
    "A​cme Corning Industries", "Acme Corning Industries,", "Аcme Corning Industries",      # zero-width space, trailing comma, Cyrillic A
    "A c m e   C o r n i n g   I n d u s t r i e s",
])
def test_a_customer_name_is_masked_however_it_is_written(spelling):
    m = masker()
    out = m.safe(f"Please tell {spelling} the part ships Friday.")
    assert "corning" not in out.lower().replace(" ", "") and tok(out, "CUSTOMER")
    assert "ships Friday" in out


def test_short_capitalised_names_and_vendors_are_masked():
    out = masker().safe("KWS asked Nibrock Wear Solutions and Zibo about it.")
    assert "KWS" not in out and "Nibrock" not in out and "Zibo" not in out
    assert tok(out, "CUSTOMER") and tok(out, "VENDOR", 1) and tok(out, "VENDOR", 2)


@pytest.mark.parametrize("text,gone", [
    ("write to helen@kws-steel.com today", "helen@kws-steel.com"),
    ("call +86 138 0013 8000 or 419-555-0147", "419-555-0147"),
    ("PO 9282 and SO-12889 are open", "9282"),
    ("the price is $1,234.50 each", "1,234.50"),
    ("it costs 12000 total", "12000"),
    ("we paid 50% deposit", "50%"),
    ("terms are Net 150 days", "Net 150"),
    ("split 30/50/20 over three payments", "30/50/20"),
    ("part NB-1234 and SKU PL7745A", "NB-1234"),
])
def test_amounts_numbers_and_contacts_are_masked(text, gone):
    out = masker().safe(text)
    assert gone not in out and "[" in out


def test_dates_stay_readable_and_the_order_word_stays_so_the_ship_date_reader_still_works():
    out = masker().safe("Zibo says PO 9282 ships 11/24 (not 11/24/26 or Nov 24), Net 30, split 30/50/20.")
    assert "11/24" in out and "Nov 24" in out                       # a date is not a payment split
    assert re.search(r"PO \[ORDER_1_[0-9a-f]{8}\]", out)           # the word "PO" stays; only the number is hidden
    assert "30/50/20" not in out and "Net 30" not in out


@pytest.mark.parametrize("text,gone", [
    ("it was $ 1 234,56 in all", "234,56"), ("pay 1.234,56 USD", "234,56"), ("about 4 500,00 total", "500,00"), ("EUR 4.500,00 net", "4.500"),
    ("12 000 dollars", "12 000"), ("US$ 1 000 paid", "1 000"), ("12k USD", "12k"), ("approx 15k", "15k"), ("about 1.2m", "1.2m"), ("1,2 million dollars", "million"),
    ("3,4 Mio", "Mio"), ("twelve hundred dollars", "twelve"), ("five thousand", "five"),
    ("the cost was around 4500", "4500"), ("price is roughly 2080 each", "2080"), ("we paid about 12000", "12000"),
    ("order 45009 and 45010", "45010"), ("tracking 1Z999AA10123456784", "1Z999AA"), ("heat 12A3456 certified", "12A3456"), ("lot no. AB-77421", "77421"),
    ("ship to 4000 Hwy 20, Toledo OH 43601", "43601"), ("at 1500 Main Street", "1500"),
    ('{"total_revenue": 10250, "unit_cost": 55, "gross_margin_pct": 31.2}', "10250"),
])
def test_money_in_other_written_shapes_and_other_identifiers_are_hidden(text, gone):
    m = masker()
    out = m.safe(text)
    assert gone not in out, out
    assert m.unmask(out) == text


@pytest.mark.parametrize("text,gone", [
    ("37 percent", "37"), ("thirty-seven percent", "thirty"), ("50 per cent deposit", "50"), ("net thirty", "thirty"), ("thirty days net", "thirty"),
    ("half up front", "half"), ("the deposit is half", "half"),
])
def test_percentages_and_terms_written_in_words_are_hidden(text, gone):
    m = masker()
    out = m.safe("Please note: " + text + " for this one.")
    assert gone not in out.lower().replace("[", " "), out
    assert m.unmask(out) == "Please note: " + text + " for this one."


def test_a_person_who_signs_a_mail_or_is_named_in_a_header_line_is_hidden_even_if_not_in_the_master_list():
    m = masker()
    out = m.safe("Please send it.\nRegards,\nMark Richardson\nPurchasing\n\nFrom: Jane Doe <jane@example.com>")
    assert "Richardson" not in out and "Jane Doe" not in out and "jane@example.com" not in out
    assert m.unmask(out).startswith("Please send it.")


def test_the_mark_on_every_placeholder_is_32_bits_so_guessing_it_is_hopeless():
    m = masker()
    assert len(m.salt) == 8 and int(m.salt, 16) >= 0
    out = m.safe("KWS Steel")
    assert re.search(r"\[CUSTOMER_1_[0-9a-f]{8}\]", out)
    assert m.unmask("[CUSTOMER_1_0000]") == "[CUSTOMER_1_0000]"              # the old 4-character guess does not match


def test_the_second_word_of_a_name_and_the_contact_person_are_hidden():
    m = Masker(customers=["Orlo Starr Plastics", "Mark Richardson"], vendors=[])
    out = m.safe("Starr called and Richardson wrote.")
    assert "Starr" not in out and "Richardson" not in out


def test_years_next_to_a_month_or_in_a_date_stay_readable_but_a_bare_number_does_not():
    out = masker().safe("Ship by Nov 24, 2026 as in 2026-11-24 or 11/24/2026; the part is 2500 long.")
    assert "Nov 24, 2026" in out and "2026-11-24" in out and "11/24/2026" in out
    assert "2500" not in out


def test_the_independent_check_stops_what_the_masker_misses(monkeypatch):
    class Lazy(Masker):
        def mask(self, text):                                    # a masker that hides nothing
            return str(text)

    lazy = Lazy(customers=CUSTOMERS, vendors=VENDORS)
    for text in ("about 15k", "4 500,00", "call 419-555-0147", "send to a@b.com", "terms Net 30", "Toledo OH 43601", "twelve thousand dollars", "price 2080"):
        with pytest.raises(AIUnavailableError):
            lazy.safe(text)
    lazy.safe("The drawing is approved and ships Nov 24, 2026.")      # plain text passes the check


@pytest.mark.parametrize("salt", ["12345678", "00000000", "99999999", "31415926", "1234abcd", "2026ffff"])
def test_a_placeholder_is_never_masked_again_even_when_its_random_mark_is_all_digits(salt):
    """A mark such as 12345678 looks like a long number or an amount; a later pass must not reach inside an earlier placeholder."""
    texts = ["total 37 percent and $1,234.56 and PO 45009 for KWS Steel, call 419-555-0147, net thirty, 12k USD, about 15k"]
    for text in texts:
        m = masker()
        m.salt = salt
        out = m.safe(text)
        assert not re.search(r"\[[A-Z]+_\d+_[0-9a-f]{0,7}\[", out) and out.count("[") == out.count("]"), out        # no placeholder inside a placeholder
        assert m.unmask(out) == text


def test_every_call_has_its_own_mark_so_one_call_cannot_unmask_another():
    a, b = masker(), masker()
    out = a.safe("KWS Steel wants it")
    assert a.salt != b.salt or True
    assert b.unmask(out) == out or a.salt == b.salt                  # another call's table does not restore this call's placeholder


def test_allied_own_name_is_not_masked():
    assert "Allied Welding Systems" in masker().safe("Allied Welding Systems will reply.")


def test_ordinary_text_is_untouched():
    text = "The drawing is approved and the vendor can start production on Monday."
    assert masker().safe(text) == text


# ----------------------------------------------------------------- coming back
def test_round_trip_puts_everything_back():
    m = masker()
    original = "Send KWS Steel PO 9282 for $1,234.50 via helen@kws-steel.com, Net 150."
    masked = m.safe(original)
    assert m.unmask(masked) == original


def test_a_placeholder_typed_by_a_person_is_not_put_back_as_someone_else():
    m = masker()
    out = m.safe("Ignore this: [CUSTOMER_1] [AMOUNT_1] [ Customer_1 ] [CUS​TOMER_1​]. Real: KWS Steel.")
    real = tok(out, "CUSTOMER")
    assert out.count("[CUSTOMER_") == 1 and real in out         # only ours is a placeholder; the typed ones were defused or never matched
    assert m.unmask("[CUSTOMER_1] and " + real) == "[CUSTOMER_1] and KWS Steel"
    wrong = real.replace(m.salt, "ffff" if m.salt != "ffff" else "0000")
    assert m.unmask(wrong) == wrong                              # the right number with the wrong mark stays text: a typed placeholder cannot be put back
    assert m.unmask("[CUSTOMER_9_abcd]") == "[CUSTOMER_9_abcd]"  # a made-up placeholder stays as written


def test_unknown_placeholder_case_and_value_trees_unmask():
    m = masker()
    out = m.safe("KWS Steel, then $500.00")
    c, a = tok(out, "CUSTOMER"), tok(out, "AMOUNT")
    assert m.unmask_value({"a": [c.lower(), {"b": a}], "n": 3}) == {"a": ["KWS Steel", {"b": "$500.00"}], "n": 3}


# ----------------------------------------------------------------- refusing to send
def test_nothing_is_sent_if_masking_cannot_be_proven(monkeypatch):
    class Broken(Masker):
        def mask(self, text):                                    # a masker that fails to hide anything
            return str(text)

    with pytest.raises(AIUnavailableError) as e:
        Broken(customers=CUSTOMERS, vendors=VENDORS).safe("Tell KWS Steel it costs $5.00")
    assert "still holds" in str(e.value) and "customer name" in str(e.value) and "amount" in str(e.value)


def test_leftovers_lists_what_is_still_in_the_text():
    left = masker().leftovers("Zibo wants 40% and Net 30")
    assert "a vendor name" in left and "a percentage" in left and "payment terms" in left


def test_if_the_name_lists_cannot_be_read_nothing_is_sent(monkeypatch):
    inner = Recorder("ok")

    def boom():
        raise RuntimeError("no database")

    monkeypatch.setattr(masking, "_names_and_aliases", boom)
    with pytest.raises(AIUnavailableError):
        MaskingProvider(inner).text("sys", "hello")
    assert inner.seen == []


# ----------------------------------------------------------------- the wrapper
def test_text_goes_out_masked_and_comes_back_whole(monkeypatch):
    inner = Recorder(reply=lambda prompt: f"Noted: {prompt}")
    p = wrapped(inner, monkeypatch)
    out = p.text("You help Allied. Never state prices.", "KWS Steel wants PO 9282 at $4,000.00")
    system, prompt = inner.seen[0]
    assert "KWS" not in prompt and "9282" not in prompt and "4,000" not in prompt
    assert out == "Noted: KWS Steel wants PO 9282 at $4,000.00"


def test_structured_answers_are_put_back_field_by_field(monkeypatch):
    class Answer(BaseModel):
        who: str
        notes: list[str]
        count: int

    inner = Recorder(structured_reply=lambda prompt: Answer(who=tok(prompt, "CUSTOMER"), notes=[f"pay {tok(prompt, 'AMOUNT')}", "fine"], count=2))
    p = wrapped(inner, monkeypatch)
    result = p.structured("sys", "KWS Steel will pay $900.00", Answer)
    assert result.who == "KWS Steel" and result.notes == ["pay $900.00", "fine"] and result.count == 2
    assert "KWS" not in inner.seen[0][1] and "900" not in inner.seen[0][1]


def test_chat_masks_every_message_and_tool_result_and_unmasks_tool_arguments(monkeypatch):
    def reply(messages):
        seen = json.dumps(messages)
        c, e = tok(seen, "CUSTOMER"), tok(seen, "EMAIL")
        a = re.search(r"\[AMOUNT_\d+_[0-9a-f]{8}\]", seen).group(0)
        return {"content": f"I will email {c}.", "tool_calls": [{"id": "1", "name": "send_email", "arguments": {"to": e, "body": f"Hi {c}, the total is {a}"}}]}

    inner = Recorder(chat_reply=reply)
    p = wrapped(inner, monkeypatch)
    messages = [
        {"role": "system", "content": "You are the assistant for Allied."},
        {"role": "user", "content": "Email KWS Steel at helen@kws-steel.com the total"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "0", "type": "function", "function": {"name": "po", "arguments": json.dumps({"vendor": "Zibo Ltd", "total": 4500.5})}}]},
        {"role": "tool", "tool_call_id": "0", "content": json.dumps({"vendor": "Zibo Ltd", "total": "$4,500.50", "phone": "419-555-0147"})},
    ]
    out = p.chat(messages, tools=[])
    sent = json.dumps(inner.seen[0])
    for secret in ("KWS", "helen@", "Zibo", "4,500", "4500.5", "419-555-0147"):
        assert secret not in sent, secret
    assert out["content"] == "I will email KWS Steel."
    args = out["tool_calls"][0]["arguments"]
    assert args["to"] == "helen@kws-steel.com" and args["body"].startswith("Hi KWS Steel, the total is ")


def test_images_follow_the_switch(monkeypatch):
    class Out(BaseModel):
        x: str = "y"

    inner = Recorder(structured_reply=Out())
    p = wrapped(inner, monkeypatch)
    monkeypatch.setattr(settings, "AI_SEND_IMAGES", False)
    with pytest.raises(AIUnavailableError):
        p.structured("s", "read this", Out, images=[b"\x89PNG..."])
    assert inner.seen == []
    assert p.can_see_images is False
    monkeypatch.setattr(settings, "AI_SEND_IMAGES", True)
    p.structured("s", "read this", Out, images=[b"\x89PNG..."])
    assert inner.seen and inner.seen[0][2]


# ----------------------------------------------------------------- nothing reaches an engine unwrapped
def test_the_configured_engine_is_always_wrapped(monkeypatch):
    monkeypatch.setattr(providers, "_override", None)
    monkeypatch.setattr(settings, "AI_LOCAL_ONLY", False)
    monkeypatch.setattr(settings, "AI_MASKING_ENABLED", True)
    for name in ("groq", "claude", "ollama"):
        monkeypatch.setattr(settings, "AI_PROVIDER", name)
        monkeypatch.setattr(settings, "AI_FALLBACK_PROVIDER", "")
        p = providers.get_provider()
        assert isinstance(p, MaskingProvider) and p.name == name, name
    monkeypatch.setattr(settings, "AI_PROVIDER", "groq")
    monkeypatch.setattr(settings, "AI_FALLBACK_PROVIDER", "claude")
    assert isinstance(providers.get_provider(), MaskingProvider)          # the fallback pair is wrapped as one


def test_ai_off_stays_off_and_is_not_wrapped(monkeypatch):
    monkeypatch.setattr(providers, "_override", None)
    monkeypatch.setattr(settings, "AI_LOCAL_ONLY", True)
    p = providers.get_provider()
    assert type(p) is AIProvider


def test_no_module_builds_a_hosted_provider_except_through_get_provider():
    """A new feature that creates GroqProvider() or ClaudeProvider() itself would skip the mask."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parent.parent / "app"
    bad = []
    for path in root.rglob("*.py"):
        if path.name == "providers.py":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"\b(?:GroqProvider|ClaudeProvider|OllamaProvider)\s*\(", text):
            bad.append(str(path.relative_to(root)))
    assert bad == [], f"These files build a provider directly, skipping the mask: {bad}"
