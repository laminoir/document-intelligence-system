from datetime import date
from decimal import Decimal

import pytest

from app.values import date_order, key, parse_amount, parse_currency, parse_date


@pytest.mark.parametrize("raw, value", [
    ("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("1 234,56", "1234.56"), ("1'234.50", "1234.50"), ("12,50", "12.50"),
    ("1,234", "1234"), ("1.234.567", "1234567"), ("1,23,456.00", "123456.00"), ("(45.00)", "-45.00"), ("-45.00", "-45.00"),
    ("45.00-", "-45.00"), ("$ 99", "99"), ("EUR 0.125", "0.125")])
def test_amounts_from_different_countries(raw, value):
    assert parse_amount(raw) == Decimal(value)


@pytest.mark.parametrize("raw", [None, "", "n/a", "--", "EUR"])
def test_text_without_digits_is_not_zero(raw):
    assert parse_amount(raw) is None


@pytest.mark.parametrize("raw, day", [
    ("2026-03-12", date(2026, 3, 12)), ("12 March 2026", date(2026, 3, 12)), ("Mar 12, 2026", date(2026, 3, 12)),
    ("12-Mar-26", date(2026, 3, 12)), ("25/03/2026", date(2026, 3, 25)), ("03/25/2026", date(2026, 3, 25)), ("12.03.2026", date(2026, 3, 12))])
def test_clear_dates(raw, day):
    assert parse_date(raw) == (day, [])


def test_unclear_date_is_returned_as_two_options_not_a_guess():
    assert parse_date("03/04/2026") == (None, [date(2026, 4, 3), date(2026, 3, 4)])


def test_another_date_in_the_document_settles_the_order():
    assert parse_date("03/04/2026", date_order(["Due 25/04/2026"])) == (date(2026, 4, 3), [])
    assert parse_date("03/04/2026", date_order(["Due 04/25/2026"])) == (date(2026, 3, 4), [])


def test_impossible_date():
    assert parse_date("31/02/2026") == (None, [])


def test_dollar_sign_alone_is_ambiguous():
    assert parse_currency("$") == (None, True)
    assert parse_currency("US$") == ("USD", False)
    assert parse_currency("Total (cad)") == ("CAD", False)
    assert parse_currency("bananas") == (None, False)


def test_invoice_number_key():
    assert key("INV-0042/a") == key("inv 0042 A")
    assert key("000123") == key("123")
