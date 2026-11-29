"""Unit tests: schema validation, business rules and duplicate detection."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.ingestion import ORDER_FIELDS, RawRecord
from src.validation import (
    check_business_rules,
    find_duplicates,
    validate_all,
    validate_record,
    validate_schema,
)
from tests.conftest import AS_OF, make_order


def codes(issues):
    return sorted(i.code for i in issues)


def run(data, rules):
    return validate_record(RawRecord(1, data), rules, AS_OF)


# ---------------------------------------------------------------- valid input
def test_valid_order_passes_schema_and_rules(rules):
    vr = run(make_order(), rules)
    assert vr.is_valid
    assert vr.order.quantity == 2
    assert vr.order.unit_price == Decimal("99.90")
    assert vr.order.order_date == date(2026, 10, 15)
    assert vr.order.total == Decimal("199.80")


def test_values_are_trimmed_and_codes_upper_cased(rules):
    vr = run(make_order(customer_name="  Ada Test ", currency="eur", country="fr", product_sku="kbd-1001"), rules)
    assert vr.is_valid
    assert (vr.order.customer_name, vr.order.currency, vr.order.country, vr.order.product_sku) == \
        ("Ada Test", "EUR", "FR", "KBD-1001")


def test_json_native_types_are_accepted(rules):
    vr = run(make_order(quantity=3, unit_price=12.5), rules)
    assert vr.is_valid and vr.order.quantity == 3 and vr.order.unit_price == Decimal("12.5")


def test_float_quantity_with_integer_value_is_accepted(rules):
    assert run(make_order(quantity=4.0), rules).order.quantity == 4


def test_api_payload_contains_total_and_iso_date(rules):
    payload = run(make_order(), rules).order.api_payload()
    assert payload["total"] == "199.80" and payload["order_date"] == "2026-10-15"
    assert set(ORDER_FIELDS) <= set(payload)


# ------------------------------------------------------------ missing fields
@pytest.mark.parametrize("field", ORDER_FIELDS)
@pytest.mark.parametrize("empty", [None, "", "   "])
def test_missing_mandatory_field(field, empty, rules):
    vr = run(make_order(**{field: empty}), rules)
    assert not vr.is_valid
    assert codes(vr.issues) == ["E_MISSING_FIELD"]
    assert vr.issues[0].field == field


def test_all_errors_on_a_record_are_reported(rules):
    vr = run(make_order(customer_email="", quantity="abc", order_date="31/12/2026"), rules)
    assert codes(vr.issues) == ["E_INVALID_DATE", "E_INVALID_TYPE", "E_MISSING_FIELD"]


# ------------------------------------------------------------ invalid formats
@pytest.mark.parametrize("value", ["ORD-12", "ord-000001", "ORD000001", "ORD-0000012", "X-000001"])
def test_invalid_order_id_format(value, rules):
    assert codes(run(make_order(order_id=value), rules).issues) == ["E_INVALID_ORDER_ID"]


@pytest.mark.parametrize("value", ["anna@", "no-at-sign.example.com", "x@example", "a..b@example.com",
                                   "space in@example.com", "@example.com", "a@b@example.com", "a@.example.com"])
def test_invalid_email(value, rules):
    assert codes(run(make_order(customer_email=value), rules).issues) == ["E_INVALID_EMAIL"]


@pytest.mark.parametrize("value", ["first.last+tag@example.com", "o'neil@example.org".replace("'", ""),
                                   "x_y@sub.example.net"])
def test_valid_email_variants(value, rules):
    assert run(make_order(customer_email=value), rules).is_valid


@pytest.mark.parametrize("value", ["keyboard", "KB-1001", "KBD-10011", "KBD_1001"])
def test_invalid_sku_format(value, rules):
    assert codes(run(make_order(product_sku=value), rules).issues) == ["E_INVALID_SKU_FORMAT"]


@pytest.mark.parametrize("value,code", [("EURO", "E_INVALID_CURRENCY_FORMAT"), ("E1R", "E_INVALID_CURRENCY_FORMAT"),
                                        ("FRA", "E_INVALID_COUNTRY_FORMAT")])
def test_invalid_currency_or_country_format(value, code, rules):
    field = "currency" if code.startswith("E_INVALID_CURRENCY") else "country"
    assert codes(run(make_order(**{field: value}), rules).issues) == [code]


@pytest.mark.parametrize("value", ["15/03/2026", "2026-2-3", "2026-02-30", "2026-13-01", "yesterday", "20261015"])
def test_invalid_date(value, rules):
    assert codes(run(make_order(order_date=value), rules).issues) == ["E_INVALID_DATE"]


def test_name_too_short(rules):
    assert codes(run(make_order(customer_name="A"), rules).issues) == ["E_INVALID_NAME"]


# --------------------------------------------------------- unexpected types
@pytest.mark.parametrize("field,value", [
    ("quantity", "2.5"), ("quantity", "three"), ("quantity", True), ("quantity", [2]), ("quantity", {"n": 2}),
    ("quantity", 2.5), ("unit_price", "abc"), ("unit_price", "12,50"), ("unit_price", True), ("unit_price", [1]),
    ("unit_price", "NaN"), ("unit_price", float("inf")), ("order_id", 1), ("customer_email", 12345),
    ("customer_name", ["Ada"]),
])
def test_unexpected_data_types(field, value, rules):
    assert codes(run(make_order(**{field: value}), rules).issues) == ["E_INVALID_TYPE"]


# ------------------------------------------------------------ business rules
@pytest.mark.parametrize("qty", ["0", "-3", "101", "250"])
def test_invalid_quantity(qty, rules):
    assert codes(run(make_order(quantity=qty), rules).issues) == ["E_INVALID_QUANTITY"]


@pytest.mark.parametrize("qty", ["1", "100"])
def test_quantity_boundaries_are_valid(qty, rules):
    assert run(make_order(quantity=qty, unit_price="10.00"), rules).is_valid


@pytest.mark.parametrize("price", ["0", "0.00", "-15.00", "5000.01", "19.999"])
def test_invalid_price(price, rules):
    assert codes(run(make_order(unit_price=price), rules).issues) == ["E_INVALID_PRICE"]


@pytest.mark.parametrize("price", ["0.01", "5000.00", "7"])
def test_price_boundaries_are_valid(price, rules):
    assert run(make_order(unit_price=price, quantity="1"), rules).is_valid


def test_order_total_limit(rules):
    assert codes(run(make_order(quantity="20", unit_price="1499.00"), rules).issues) == ["E_ORDER_TOTAL_LIMIT"]


def test_order_total_exactly_at_limit_is_valid(rules):
    assert run(make_order(quantity="5", unit_price="5000.00"), rules).is_valid  # 25000.00


@pytest.mark.parametrize("field,value,code", [
    ("currency", "JPY", "E_UNSUPPORTED_CURRENCY"), ("country", "JP", "E_UNSUPPORTED_COUNTRY"),
    ("product_sku", "TAB-9999", "E_UNKNOWN_SKU"), ("order_date", "2031-01-15", "E_FUTURE_DATE"),
    ("order_date", "2023-12-31", "E_DATE_TOO_OLD"),
])
def test_business_rule_violations(field, value, code, rules):
    vr = run(make_order(**{field: value}), rules)
    assert codes(vr.issues) == [code]
    assert vr.issues[0].category == "BUSINESS_RULE"


def test_today_is_not_in_the_future(rules):
    assert run(make_order(order_date=AS_OF.isoformat()), rules).is_valid


def test_several_rule_violations_are_collected(rules):
    order, issues = validate_schema(make_order(quantity="0", currency="JPY", country="JP"))
    assert not issues
    assert codes(check_business_rules(order, rules, AS_OF)) == \
        ["E_INVALID_QUANTITY", "E_UNSUPPORTED_COUNTRY", "E_UNSUPPORTED_CURRENCY"]


def test_row_error_from_ingestion_rejects_record(rules):
    vr = validate_record(RawRecord(5, make_order(), row_error=("E_MALFORMED_ROW", "bad")), rules, AS_OF)
    assert codes(vr.issues) == ["E_MALFORMED_ROW"] and vr.issues[0].category == "INGESTION"


# --------------------------------------------------------------- duplicates
def records(*orders):
    return [RawRecord(i, o) for i, o in enumerate(orders, start=1)]


def test_duplicate_order_id_rejects_later_copy(rules):
    vrs = validate_all(records(make_order(1), make_order(2), make_order(1)), rules, AS_OF)
    assert [v.is_valid for v in vrs] == [True, True, False]
    assert codes(vrs[2].issues) == ["E_DUPLICATE_ORDER_ID"]
    assert "row 1" in vrs[2].issues[0].message


def test_duplicate_content_under_new_id(rules):
    a = make_order(1)
    b = dict(a, order_id="ORD-000099", customer_email=a["customer_email"].upper())
    vrs = validate_all(records(a, b), rules, AS_OF)
    assert codes(vrs[1].issues) == ["E_DUPLICATE_ORDER_CONTENT"]


def test_same_customer_different_quantity_is_not_a_duplicate(rules):
    a = make_order(1)
    b = dict(a, order_id="ORD-000002", quantity="3")
    assert all(v.is_valid for v in validate_all(records(a, b), rules, AS_OF))


def test_invalid_first_occurrence_does_not_block_valid_copy(rules):
    vrs = validate_all(records(make_order(1, quantity="0"), make_order(1)), rules, AS_OF)
    assert [v.is_valid for v in vrs] == [False, True]


def test_find_duplicates_ignores_invalid_records(rules):
    vrs = [validate_record(r, rules, AS_OF) for r in records(make_order(1, currency="JPY"), make_order(1, currency="JPY"))]
    find_duplicates(vrs)
    assert all(codes(v.issues) == ["E_UNSUPPORTED_CURRENCY"] for v in vrs)
