from decimal import Decimal

import pytest

from checks import Status, check_amount_due, check_maths
from models import LineItem
from tests.ground_truth import INVOICES, fields_for

MATHS_IDS = {"line_amount_mismatch", "line_items_subtotal_mismatch", "total_mismatch"}
D = Decimal


def by_id(results):
    return {r.check_id: r for r in results}


def line(qty, price, amount, desc="Item"):
    return LineItem(description=desc,
                    quantity=None if qty is None else D(qty),
                    unit_price=None if price is None else D(price),
                    amount=None if amount is None else D(amount))


# --- Maths ----------------------------------------------------------------------

def test_clean_invoice_with_shipping_passes(clean_invoice):
    results = by_id(check_maths(clean_invoice))
    assert all(r.status == Status.PASS for r in results.values())
    assert results["total_mismatch"].reason == (
        "Subtotal $745.97 + tax $0.00 + shipping $25.00 = $770.97, matching the amount due."
    )


def test_dropping_shipping_would_break_the_total(clean_invoice):
    # Why we cut checks, not fields: without the shipping field, a correct invoice fails.
    inv = clean_invoice.model_copy(update={"shipping": None})
    r = by_id(check_maths(inv))["total_mismatch"]
    assert r.status == Status.FAIL
    assert "(difference $25.00)" in r.reason


def test_discount_is_subtracted():
    r = by_id(check_maths(fields_for("05")))["total_mismatch"]
    assert r.status == Status.PASS
    assert "− discount $192.50" in r.reason


def test_negative_discount_is_still_subtracted():
    inv = fields_for("05").model_copy(update={"discount": D("-192.50")})
    assert by_id(check_maths(inv))["total_mismatch"].status == Status.PASS


def test_lines_not_matching_subtotal_fails():
    results = by_id(check_maths(fields_for("02")))
    r = results["line_items_subtotal_mismatch"]
    assert r.status == Status.FAIL
    assert r.reason == "Line items add up to $2,560.00, but the subtotal says $2,650.00 (difference $90.00)."
    # Subtotal + tax = total on 02, so only one problem is reported.
    assert results["total_mismatch"].status == Status.PASS
    assert results["line_amount_mismatch"].status == Status.PASS


def test_wrong_line_amount_names_the_line(clean_invoice):
    lines = list(clean_invoice.line_items)
    lines[1] = line("3", "89.99", "296.97", "Toner cartridge, black")
    inv = clean_invoice.model_copy(update={"line_items": lines})
    r = by_id(check_maths(inv))["line_amount_mismatch"]
    assert r.status == Status.FAIL
    assert r.reason == "Line 2 (Toner cartridge, black): 3 × $89.99 = $269.97, but the invoice says $296.97."


@pytest.mark.parametrize("amount", ["50.00", "49.99"])
def test_line_rounding_either_way_is_accepted(clean_invoice, amount):
    # 1.5 × 33.33 = 49.995: rounding up or down are both legitimate.
    inv = clean_invoice.model_copy(update={"line_items": [line("1.5", "33.33", amount)],
                                           "subtotal": D(amount), "shipping": None, "total": D(amount)})
    assert all(r.status == Status.PASS for r in check_maths(inv))


def test_lump_sum_line_is_skipped_not_failed(clean_invoice):
    inv = clean_invoice.model_copy(update={
        "line_items": [line(None, None, "700.97", "Supplies (lump sum)"), line("1", "45.00", "45.00")],
    })
    results = by_id(check_maths(inv))
    assert results["line_amount_mismatch"].status == Status.PASS
    assert "1 of 2 lines checked" in results["line_amount_mismatch"].reason
    assert results["line_items_subtotal_mismatch"].status == Status.PASS


def test_no_subtotal_checks_lines_against_total(clean_invoice):
    inv = clean_invoice.model_copy(update={"subtotal": None})
    results = by_id(check_maths(inv))
    assert results["line_items_subtotal_mismatch"].status == Status.PASS
    assert results["total_mismatch"].status == Status.PASS
    assert results["total_mismatch"].reason.startswith("Line items $745.97")

    wrong = inv.model_copy(update={"total": D("800.00")})
    assert by_id(check_maths(wrong))["total_mismatch"].status == Status.FAIL


def test_line_without_amount_warns(clean_invoice):
    lines = list(clean_invoice.line_items)
    lines[0] = line("10", "42.50", None)
    inv = clean_invoice.model_copy(update={"line_items": lines})
    r = by_id(check_maths(inv))["line_items_subtotal_mismatch"]
    assert r.status == Status.WARNING
    assert "could not be added up" in r.reason


def test_no_lines_and_no_subtotal_warns_instead_of_guessing(clean_invoice):
    inv = clean_invoice.model_copy(update={"line_items": [], "subtotal": None})
    results = by_id(check_maths(inv))
    assert {r.status for r in results.values()} == {Status.WARNING}


def test_missing_total_warns(clean_invoice):
    inv = clean_invoice.model_copy(update={"total": None})
    assert by_id(check_maths(inv))["total_mismatch"].status == Status.WARNING


def test_amounts_stay_decimal(clean_invoice):
    # 0.1 + 0.2 is not 0.3 in floats; in Decimal it is, so this must pass.
    inv = clean_invoice.model_copy(update={
        "line_items": [line("1", "0.10", "0.10"), line("1", "0.20", "0.20")],
        "subtotal": D("0.30"), "shipping": None, "total": D("0.30"),
    })
    assert all(r.status == Status.PASS for r in check_maths(inv))


# --- Amount due -------------------------------------------------------------------

def test_positive_amount_due_passes(clean_invoice):
    [r] = check_amount_due(clean_invoice)
    assert r.status == Status.PASS


def test_zero_amount_due_warns(clean_invoice):
    [r] = check_amount_due(clean_invoice.model_copy(update={"total": D("0.00")}))
    assert r.status == Status.WARNING
    assert r.reason == "Amount due is $0.00; check this is a real invoice."


def test_negative_amount_due_fails(clean_invoice):
    [r] = check_amount_due(clean_invoice.model_copy(update={"total": D("-50.00")}))
    assert r.status == Status.FAIL
    assert "-$50.00" in r.reason and "credit note" in r.reason


def test_missing_amount_due_left_to_missing_fields_check(clean_invoice):
    assert check_amount_due(clean_invoice.model_copy(update={"total": None})) == []


def test_credit_wording_is_in_the_schema_the_ai_sees():
    from models import ExtractedInvoice
    assert "credit" in ExtractedInvoice.model_json_schema()["properties"]["total"]["description"]


# --- All reasons, ground truth ------------------------------------------------------

def test_every_reason_is_one_line():
    for invoice_id in sorted(INVOICES):
        for r in check_maths(fields_for(invoice_id)) + check_amount_due(fields_for(invoice_id)):
            assert r.reason and "\n" not in r.reason


@pytest.mark.parametrize("invoice_id", sorted(INVOICES))
def test_matches_ground_truth(invoice_id):
    expected = {f for f in INVOICES[invoice_id]["expected"]["flags"] if f in MATHS_IDS}
    inv = fields_for(invoice_id)
    results = check_maths(inv) + check_amount_due(inv)
    assert {r.check_id for r in results if r.status != Status.PASS} == expected
