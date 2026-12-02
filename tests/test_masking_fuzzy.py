"""Misspelt and sound-alike customer and vendor names are masked (or the send is blocked), ordinary words near a name are left alone, and order numbers broken by a hyphen, dot, slash or space are masked.
Fake names only; no AI is called."""
import re

import pytest

from app.services.ai.masking import Masker
from app.services.ai.providers import AIUnavailableError

CUSTOMERS = ["IKO Southwest Inc.", "Gamma Smelting", "Acme Steel Fabricators LLC"]
VENDORS = ["Nibrock, Inc.", "Kingcera Co., Ltd.", "Helen Wear Parts", "KWS Ltd.", "Zibo Heavy Castings"]


def _out(text):
    m = Masker(CUSTOMERS, VENDORS)
    try:
        return m.safe(text)
    except AIUnavailableError:
        return None                                                              # blocked: fail closed, also fine


@pytest.mark.parametrize("said", ["Nye brock", "Nibrok", "Ni-brock", "N I B R O C K", "Nibrokk", "Gama Smelting", "Gamma Smeltin", "Ico Southwest", "Kingsera", "King Cera", "Hellen Wear Parts", "Zybo Heavy Castings"])
def test_a_misspelt_or_sound_alike_name_is_masked_or_blocked(said):
    out = _out(f"{said} sent a quote for the liners")
    assert out is None or said.casefold() not in out.casefold()


@pytest.mark.parametrize("plain", [
    "The member rock formation near the number back office was fine",
    "Please number back the pages and send them on",
    "A steel fabricator and a southern west road",
    "The kingdom came and the zebra ate hay at the zoo",
    "Hello, can you confirm the delivery date for the liners next week?",
    "We need a nine rock drill and a crossing sign for the east gate",
    "The list is short and the ten crates were big",
])
def test_ordinary_words_near_a_name_are_not_masked_or_blocked(plain):
    m = Masker(CUSTOMERS, VENDORS)
    masked = m.mask(plain)
    assert "[CUSTOMER_" not in masked and "[VENDOR_" not in masked, masked


@pytest.mark.parametrize("po", ["PO 12-345", "PO 45-009", "PO 4500-9", "P.O. 12-3456", "order 77-881", "customer PO 90-12-34", "po 123 456", "PO 12.345", "PO 12/345", "SO-12889", "PO 4500123456"])
def test_an_order_number_with_a_break_is_masked(po):
    masked = Masker(CUSTOMERS, VENDORS).mask(f"Please update {po} today")
    assert not re.search(r"\d{2,}[-./ ]\d{2,}", masked) and "12889" not in masked and "4500123456" not in masked, masked


def test_a_number_like_token_after_an_order_word_that_survives_blocks_the_send():
    m = Masker(CUSTOMERS, VENDORS)
    assert "an order number" in m.leftovers("see po 77-881 for details")
    assert "an order number" not in m.leftovers("order 12 pieces please")
    assert "an order number" not in m.leftovers("a purchase order is attached")
