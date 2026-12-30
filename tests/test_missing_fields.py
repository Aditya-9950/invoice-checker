from decimal import Decimal

import pytest

from checks import REQUIRED_FIELDS, Status, check_missing_fields
from tests.ground_truth import INVOICES, fields_for


def by_id(results):
    return {r.check_id: r for r in results}


def test_clean_invoice_all_pass(clean_invoice):
    results = check_missing_fields(clean_invoice)
    assert len(results) == len(REQUIRED_FIELDS)
    assert all(r.status == Status.PASS for r in results)


def test_missing_invoice_number_fails(clean_invoice):
    inv = clean_invoice.model_copy(update={"invoice_number": None})
    result = by_id(check_missing_fields(inv))["missing_invoice_number"]
    assert result.status == Status.FAIL
    assert result.reason == "Invoice number not found on the invoice."


@pytest.mark.parametrize("blank", ["", "   ", "\n"])
def test_blank_text_counts_as_missing(clean_invoice, blank):
    inv = clean_invoice.model_copy(update={"vendor_name": blank})
    assert by_id(check_missing_fields(inv))["missing_vendor_name"].status == Status.FAIL


def test_missing_total_fails(clean_invoice):
    inv = clean_invoice.model_copy(update={"total": None})
    assert by_id(check_missing_fields(inv))["missing_total"].status == Status.FAIL


def test_zero_total_is_not_missing(clean_invoice):
    # 0.00 is a value the clerk should see, not "not found".
    inv = clean_invoice.model_copy(update={"total": Decimal("0.00")})
    assert by_id(check_missing_fields(inv))["missing_total"].status == Status.PASS


def test_missing_due_date_and_lines_only_warn(clean_invoice):
    inv = clean_invoice.model_copy(update={"due_date_raw": None, "line_items": []})
    results = by_id(check_missing_fields(inv))
    assert results["missing_due_date"].status == Status.WARNING
    assert results["missing_line_items"].status == Status.WARNING


def test_every_reason_is_one_line(clean_invoice):
    empty = clean_invoice.model_copy(update={f: ([] if f == "line_items" else None) for f in REQUIRED_FIELDS})
    for r in check_missing_fields(clean_invoice) + check_missing_fields(empty):
        assert r.reason and "\n" not in r.reason


@pytest.mark.parametrize("invoice_id", sorted(INVOICES))
def test_matches_ground_truth(invoice_id):
    """Non-passing missing_* results must equal the missing_* flags written before testing."""
    expected = {f for f in INVOICES[invoice_id]["expected"]["flags"] if f.startswith("missing_")}
    results = check_missing_fields(fields_for(invoice_id))
    assert {r.check_id for r in results if r.status != Status.PASS} == expected
