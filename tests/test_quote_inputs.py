"""Reading a vendor quote's item lines and a forwarder's freight amount from pasted text: rules only, every figure a suggestion, nothing guessed. No database."""
import time

from app.services import quote_inputs as qi

QUOTE = """Quotation Q-2026-114
Zibo Supereal Industrial Ceramic Co. Ltd
No.  Description                         Qty   Unit Price    Amount
1.   Flex hose 5in ID x 120in, rubber    2     $1,040.00     $2,080.00
2    Ceramic liner tile 6x6x1 in         400   $12.50        $5,000.00
3)   Mounting bracket per drawing OC-07  4 pcs $40.00        $160.00
Subtotal $7,240.00
Freight $0.00
Total $7,240.00
Gross weight: 1,250 kg
"""


def test_item_lines_are_read_with_quantity_price_and_amount_and_the_total_is_checked():
    r = qi.read_vendor_lines(QUOTE)
    assert [(x["description"], x["quantity"], x["unit_cost"], x["amount"]) for x in r["lines"]] == [
        ("Flex hose 5in ID x 120in, rubber", "2", "1040.00", "2080.00"), ("Ceramic liner tile 6x6x1 in", "400", "12.50", "5000.00"), ("Mounting bracket per drawing OC-07", "4", "40.00", "160.00")]
    assert r["total"] == "7240.00" and r["sum_of_lines"] == "7240.00" and r["warnings"] == [] and all(x["check"] and x["notes"] == [] for x in r["lines"]) and r["check"]


def test_a_wrong_amount_or_a_total_that_does_not_add_up_is_said_so_and_a_foreign_currency_is_warned():
    r = qi.read_vendor_lines("1 Plate AR400 24in   3   $100.00   $350.00\n2 Bar stock round 2in   1   $50.00   $50.00\nTotal $999.00\nPrices in RMB")
    assert "not quantity x unit price" in " ".join(r["lines"][0]["notes"])
    w = " ".join(r["warnings"])
    assert "400.00 but the quote's total is 999.00" in w and "RMB" in w


def test_a_quantity_missing_from_the_line_is_worked_out_from_the_amount_and_flagged():
    r = qi.read_vendor_lines("Hammermill screen 2-1/2in holes   $1,500.00   $18,000.00")
    x = r["lines"][0]
    assert x["quantity"] == "12" and any("worked out" in n for n in x["notes"])


def test_text_with_no_lines_says_so_and_headers_totals_and_freight_are_never_items():
    r = qi.read_vendor_lines("Hello,\nplease find attached.\nFreight $200.00 $200.00\nTotal $500.00")
    assert r["lines"] == [] and r["check"] is None and "Type the items by hand" in r["warnings"][0]


def test_a_hostile_paste_is_fast():
    start = time.time()
    qi.read_vendor_lines(("1  " + "x " * 150 + "  $1.00  $1.00\n") * 1000 + "9" * 50000)
    qi.read_freight("$" + "1," * 20000 + "\n" + "a" * 60000)
    assert time.time() - start < 3


def test_the_freight_amount_is_chosen_only_when_it_is_the_only_one_or_the_only_total():
    one = qi.read_freight("Hi,\nOcean freight Shanghai to Houston: $2,450.00 all in.\nThanks, Jane")
    assert one["amount"] == "2450.00" and one["check"] and one["warnings"] == []
    two = qi.read_freight("Ocean freight  $2,000.00\nOrigin charges  $300.00\nDestination charges  $150.00\nTotal  $2,450.00\n")
    assert two["amount"] == "2450.00" and len(two["candidates"]) == 4
    vague = qi.read_freight("Option A $2,000.00\nOption B $2,600.00")
    assert vague["amount"] is None and len(vague["candidates"]) == 2 and "Choose the right one" in vague["warnings"][0]
    none = qi.read_freight("We will get back to you next week.")
    assert none["amount"] is None and none["candidates"] == [] and "Type it in" in none["warnings"][0] and none["check"] is None


def test_quoted_older_messages_in_a_reply_are_not_read_as_the_answer_and_other_currencies_are_warned():
    reply = "Hi,\nFreight is $2,450.00 total.\n\nOn Mon, Nov 17, Allied wrote:\n> last time it was $1,900.00 total\n"
    r = qi.read_freight(reply)
    assert r["amount"] == "2450.00"
    assert any("CAD" in w for w in qi.read_freight("Freight $900.00 CAD")["warnings"])
