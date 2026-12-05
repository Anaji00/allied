"""The per-item quote formula: part cost, tariff for non-US vendors only, freight share, Allied tax, total cost and three price options. Pure functions and the vendor master file; no database."""
from decimal import Decimal

import pytest

from app.config import settings
from app.services import quote_sheet as q

D = Decimal


def _one(**kw):
    item = {"description": "hose", "quantity": 1, "unit_cost": "1000", "origin": "NON_US"}
    item.update(kw)
    return q.compute([item], "200")["items"][0]


def test_the_worked_example_from_the_plan_to_the_cent():
    it = _one()
    assert (it["part_cost"], it["tariff"], it["freight_share"], it["subtotal"], it["tax"], it["total_cost"]) == ("1000.00", "375.00", "200.00", "1575.00", "100.80", "1675.80")
    assert [o["price"] for o in it["options"]] == ["3016.44", "3351.60", "4189.50"] and [o["multiplier"] for o in it["options"]] == ["1.8", "2.0", "2.5"]
    assert it["firm"] is True and it["excludes"] == [] and it["note"] is None


def test_a_us_vendor_has_no_tariff_and_the_destination_inland_freight_is_never_in_the_quote():
    r = q.compute([{"description": "plate", "quantity": 2, "unit_cost": "100", "origin": "US"}], "0")
    it = r["items"][0]
    assert it["tariff"] == "0.00" and it["total_cost"] == "212.80" and "inland" in r["reminder"].lower()      # 200 x 1.064


def test_an_unknown_origin_or_freight_is_unknown_not_zero_and_makes_the_item_not_firm():
    no_origin = q.compute([{"description": "x", "quantity": 1, "unit_cost": "100"}], "10")["items"][0]
    assert no_origin["tariff"] is None and "tariff" in no_origin["excludes"] and no_origin["firm"] is False and "not zero" in no_origin["note"]
    no_freight = q.compute([{"description": "x", "quantity": 1, "unit_cost": "100", "origin": "US"}], None)
    it = no_freight["items"][0]
    assert it["freight_share"] is None and "freight" in it["excludes"] and it["firm"] is False and no_freight["all_firm"] is False and no_freight["freight"] is None


def test_the_freight_is_split_by_weight_and_the_shares_add_up_to_the_freight_exactly():
    items = [{"description": f"i{k}", "quantity": 1, "unit_cost": "100", "origin": "US", "weight": "1"} for k in range(3)]
    r = q.compute(items, "100.00")
    shares = [D(i["freight_share"]) for i in r["items"]]
    assert sum(shares) == D("100.00") and sorted(shares) == [D("33.33"), D("33.33"), D("33.34")] and r["freight_basis"] == "weight"
    heavy = q.compute([{"description": "a", "quantity": 1, "unit_cost": "100", "origin": "US", "weight": "300"}, {"description": "b", "quantity": 1, "unit_cost": "100", "origin": "US", "weight": "100"}], "400")
    assert [i["freight_share"] for i in heavy["items"]] == ["300.00", "100.00"]


def test_a_missing_weight_falls_back_to_value_and_says_so_and_no_data_at_all_splits_equally():
    items = [{"description": "a", "quantity": 1, "unit_cost": "300", "origin": "US", "weight": "5"}, {"description": "b", "quantity": 1, "unit_cost": "100", "origin": "US"}]
    r = q.compute(items, "40")
    assert r["freight_basis"] == "value" and [i["freight_share"] for i in r["items"]] == ["30.00", "10.00"] and any("no weight" in n for n in r["notes"])
    free = q.compute([{"description": "a", "quantity": 1, "unit_cost": "0", "origin": "US"}, {"description": "b", "quantity": 1, "unit_cost": "0", "origin": "US"}], "10")
    assert free["freight_basis"] == "equal" and [i["freight_share"] for i in free["items"]] == ["5.00", "5.00"]


def test_sheet_totals_are_the_sum_of_the_rounded_items_so_they_always_add_up():
    items = [{"description": f"i{k}", "quantity": 3, "unit_cost": "33.33", "origin": "NON_US", "weight": "7"} for k in range(7)]
    r = q.compute(items, "123.45")
    t = r["totals"]
    assert D(t["total_cost"]) == sum(D(i["total_cost"]) for i in r["items"]) and D(t["freight"]) == D("123.45") and D(t["tax"]) == sum(D(i["tax"]) for i in r["items"])
    for k, o in enumerate(t["options"]):
        assert D(o["price"]) == sum(D(i["options"][k]["price"]) for i in r["items"])


def test_the_multipliers_tax_and_tariff_come_from_the_settings_and_a_bad_setting_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "MARKUP_MULTIPLIERS", "1.5, 3")
    monkeypatch.setattr(settings, "ALLIED_TAX_PERCENT", "0")
    monkeypatch.setattr(settings, "NON_US_TARIFF_PERCENT", "10")
    it = q.compute([{"description": "a", "quantity": 1, "unit_cost": "100", "origin": "NON_US"}], "0")["items"][0]
    assert it["total_cost"] == "110.00" and [o["price"] for o in it["options"]] == ["165.00", "330.00"]
    for bad in ("", "abc", "0.5,2", "1,2,3,4,5,6,7", "99"):
        monkeypatch.setattr(settings, "MARKUP_MULTIPLIERS", bad)
        with pytest.raises(q.QuoteError):
            q.multipliers()


def test_bad_input_is_refused_in_plain_words():
    with pytest.raises(q.QuoteError, match="at least one item"):
        q.compute([], "1")
    for item in ({"description": "a", "quantity": 0, "unit_cost": "1"}, {"description": "a", "quantity": 1, "unit_cost": "-1"}, {"description": "a", "quantity": "x", "unit_cost": "1"},
                 {"description": "a", "quantity": 1, "unit_cost": "1", "origin": "MARS"}, {"description": "a", "quantity": 1, "unit_cost": "NaN"}):
        with pytest.raises(q.QuoteError):
            q.compute([item], "1")
    with pytest.raises(q.QuoteError, match="zero or more"):
        q.compute([{"description": "a", "quantity": 1, "unit_cost": "1"}], "-5")


def test_country_comes_from_the_end_of_the_address_and_a_state_and_zip_alone_say_nothing():
    assert q.country_of("P.O. Box 99, Chunchula, AL 36521, USA") == "US"
    assert q.country_of("Zhangdian Economic Development Zone, Zibo, 255000 Shandong, China") == "NON_US"
    assert q.country_of("12 Rue X, Lyon, France") == "NON_US" and q.country_of("1 Main St, Dallas, TX 75201") is None and q.country_of("") is None


def test_the_vendor_master_decides_the_origin_by_the_whole_name_and_an_item_can_override_it():
    assert q.vendor_origin("Zibo Supereal Industrial Ceramic Co. Ltd") == "NON_US" and q.vendor_origin("Nibrock, Inc.") == "US" and q.vendor_origin("nibrock") == "US"
    assert q.vendor_origin("Supereal") is None and q.vendor_origin("Somebody Else") is None                 # a part of a name is not the vendor
    auto = q.compute([{"description": "a", "quantity": 1, "unit_cost": "100", "vendor": "Zibo Supereal Industrial Ceramic Co. Ltd"}], "0")["items"][0]
    assert auto["origin"] == "NON_US" and auto["origin_source"] == "the vendor's address" and auto["tariff"] == "37.50"
    forced = q.compute([{"description": "a", "quantity": 1, "unit_cost": "100", "vendor": "Zibo Supereal Industrial Ceramic Co. Ltd", "origin": "US", "origin_note": "stock held in Houston"}], "0")["items"][0]
    assert forced["origin"] == "US" and forced["tariff"] == "0.00" and forced["origin_source"] == "set on the item"


def test_only_approvers_and_admins_pick_and_only_they_with_managers_see(monkeypatch):
    monkeypatch.setattr(settings, "QUOTE_APPROVERS", "athish@alliedweldingsystems.com, Doug@alliedweldingsystems.com")
    assert q.may_pick({"email": "ATHISH@alliedweldingsystems.com", "role": "MANAGER"}) and q.may_pick({"email": "doug@alliedweldingsystems.com", "role": "OPERATOR"})
    assert q.may_pick({"email": "boss@x.test", "role": "ADMIN"}) and not q.may_pick({"email": "boss@x.test", "role": "MANAGER"})
    assert q.may_see({"email": "boss@x.test", "role": "MANAGER"}) and not q.may_see({"email": "ops@x.test", "role": "OPERATOR"}) and not q.may_see({"email": "v@x.test", "role": "VIEWER"})


def test_it_reproduces_the_owners_own_handwritten_cost_sheet_to_the_cent(monkeypatch):
    """The sheet: vendor price, 35% tariff, the freight share, subtotal 1,441.25, x1.064 Allied tax = 1,533.49, then the markups x1.8 and x2 = 2,760.28 and 3,066.98."""
    monkeypatch.setattr(settings, "NON_US_TARIFF_PERCENT", "35")
    it = q.compute([{"description": "item", "quantity": 1, "unit_cost": "900", "origin": "NON_US"}], "226.25")["items"][0]
    assert it["subtotal"] == "1441.25" and it["total_cost"] == "1533.49" and [o["price"] for o in it["options"]][:2] == ["2760.28", "3066.98"] and it["options"][2]["price"] == "3833.73"
