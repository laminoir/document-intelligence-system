"""Validation, page splitting and comparison."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.checks import HEADER, empty, validate
from app.compare import compare
from app.core import process_file


def run(items=(("a", "2", "5.00", "10.00"),), today=date(2026, 6, 1), **values):
    v = dict(invoice_number="1", invoice_date="2026-03-12", supplier_name="S", customer_name="C", currency="EUR", subtotal="10.00", tax="2.00", total="12.00") | values
    fields = {f: empty() for f in HEADER}
    for f, x in v.items():
        if x is not None:
            fields[f].update(value=x, checks=["Found in the document", "Matches the printed label"])
    rows = [dict(zip(("description", "quantity", "unit_price", "amount"), i), problems=[]) for i in items]
    return {i["code"]: i for i in validate(fields, rows, today) if i["severity"] == "review"}


def test_consistent_invoice():
    assert run() == {}


@pytest.mark.parametrize("values", [
    dict(discount="1.00", total="11.00"), dict(shipping="3.00", total="15.00"), dict(discount="-1.00", total="11.00"),
    dict(tax=None, total="10.00"), dict(subtotal=None, tax="2.00", total="10.00")])
def test_ordinary_variations_are_not_errors(values):
    assert run(**values) == {}


@pytest.mark.parametrize("field", ["invoice_number", "invoice_date", "supplier_name", "currency", "total"])
def test_missing_required_field(field):
    assert run(**{field: None})["missing"]["field"] == field


def test_total_that_does_not_add_up():
    i = run(total="13.00")["total_mismatch"]
    assert i["category"] == "invoice" and i["message"] == "Subtotal 10.00 + tax 2.00 = 12.00, but the total is 13.00."


def test_one_cent_is_allowed_and_two_are_not():
    assert run(total="12.01") == {} and "total_mismatch" in run(total="12.02")


def test_line_and_subtotal_errors():
    assert "line_math" in run(items=[("a", "2", "5.00", "11.00")], subtotal="11.00", total="13.00")
    assert "lines_vs_subtotal" in run(items=[("a", "1", "9.00", "9.00")])


def test_misread_scan_row_is_not_blamed_on_the_supplier():
    fields = {f: empty() for f in HEADER}
    row = dict(description="a", quantity="2", unit_price="5.00", amount="11.00", problems=[], scanned=True)
    assert next(i for i in validate(fields, [row]) if i["code"] == "line_math")["category"] == "reading"


def test_dates_and_totals_that_make_no_sense():
    assert "future_date" in run(invoice_date="2026-08-01")
    assert "old_date" in run(invoice_date="2001-01-01")
    assert "total_not_positive" in run(items=[("a", "1", "-10.00", "-10.00")], subtotal="-10.00", tax="-2.00", total="-12.00")


# ---- several invoices in one file
def test_file_with_several_invoices(pdf, tmp_file):
    r = process_file(tmp_file("a.pdf", pdf({"number": "A-1"}, {"number": "A-2"}, {"number": "A-3"})), "pdf")
    assert [(i["pages"], i["fields"]["invoice_number"]["value"]) for i in r["invoices"]] == [([1], "A-1"), ([2], "A-2"), ([3], "A-3")]


def test_person_can_set_the_page_ranges(pdf, tmp_file):
    p = tmp_file("a.pdf", pdf({"number": "A-1"}, {"number": "A-2"}, {"number": "A-3"}))
    assert [i["pages"] for i in process_file(p, "pdf", options={"page_groups": [[1, 2], [3, 3]]})["invoices"]] == [[1, 2], [3]]


# ---- cross-verification
def inv(number, total="10.00", supplier="North Ltd", day=date(2026, 3, 1), **kw):
    d = dict(id=number, document_id="d", page_from=1, invoice_number=number, supplier_name=supplier, customer_name=None, currency="EUR",
             subtotal=None, tax=None, total=Decimal(total), invoice_date=day, status="passed", line_items=[]) | kw
    return SimpleNamespace(**d)


def test_compare_two_sources():
    a = [inv("INV-1"), inv("INV-2", "20.00"), inv("INV-3"), inv("INV-9", "77.00", day=date(2026, 5, 5))]
    b = [inv("inv 1", supplier="NORTH"), inv("INV-2", "20.50"), inv("INV-4", "5.00"), inv(None, "77.00", day=date(2026, 5, 5))]
    r = compare(a, b)
    assert r["summary"] == {"matched": 2, "different": 1, "only_a": 1, "only_b": 1, "unclear": 0}
    assert r["different"][0]["differences"] == [{"field": "total", "a": "20.00", "b": "20.50", "kind": "different"}]
    assert {p["paired_by"] for p in r["matched"]} == {"number", "total and date"}
    assert compare(a, b, Decimal("0.50"))["summary"]["different"] == 0


def test_compare_does_not_guess_between_repeated_numbers():
    r = compare([inv("1"), inv("1", "11.00")], [inv("1")])
    assert r["summary"]["unclear"] == 1 and r["summary"]["matched"] == 0


def items(*rows):
    return [dict(zip(("description", "quantity", "unit_price", "amount"), r)) for r in rows]


def row_diffs(a, b):
    r = compare([inv("1", line_items=items(*a))], [inv("1", line_items=items(*b))])
    (p,) = r["matched"] + r["different"]
    return [(d["row"], d["part"], d["a"], d["b"]) for d in p["differences"] if d["field"] == "line_items"], p


DESK, LAMP = ("Oak desk", "2", "30.00", "60.00"), ("Lamp", "1", "10.00", "10.00")


def test_rows_are_compared_even_when_the_totals_agree():
    # 2 x 30 and 3 x 20 give the same 60.00, so comparing totals alone would call this a match.
    assert row_diffs([DESK, LAMP], [LAMP, ("Oak desk", "3", "20.00", "60.00")])[0] == [
        ("Oak desk", "quantity", "2", "3"), ("Oak desk", "unit_price", "30.00", "20.00")]


def test_rows_in_another_order_or_with_a_misread_letter_still_match():
    assert row_diffs([DESK, LAMP], [LAMP, ("Oak desk", "2.0", "30.00", "60.00")])[0] == []
    assert row_diffs([("Laser toner cartridge", "1", "5.00", "5.00")], [("Laser toner cartrldge", "1", "5.00", "5.00")])[0] == []


def test_added_removed_repeated_and_swapped_rows():
    assert row_diffs([DESK, LAMP], [DESK])[0] == [("Lamp", "row", "1 × 10.00 = 10.00", None)]
    assert row_diffs([DESK], [DESK, DESK])[0] == [("Oak desk", "row", None, "2 × 30.00 = 60.00")]
    assert row_diffs([LAMP], [("Chair", "1", "10.00", "10.00")])[0] == [("Lamp", "description", "Lamp", "Chair")]


def test_what_could_not_be_compared_is_said():
    d, p = row_diffs([DESK], [])  # a ledger lists no rows
    assert d == [] and p["rows_compared"] is False
    r = compare([inv("1", tax=Decimal("2.00"))], [inv("1")])
    assert r["matched"][0]["differences"] == [{"field": "tax", "a": "2.00", "b": None, "kind": "missing"}]


def test_same_number_from_different_suppliers_is_not_a_match():
    r = compare([inv("1", supplier="North")], [inv("1", supplier="South")])
    assert r["summary"]["only_a"] == r["summary"]["only_b"] == 1
