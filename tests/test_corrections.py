from decimal import Decimal

import pytest

from checks import run_checks
from corrections import apply_corrections, as_typed, cleared_by_corrections, parse_money
from history import load_paid_invoices
from suppliers import load_suppliers
from tests.ground_truth import fields_for


@pytest.mark.parametrize("typed, expected", [
    ("1250.00", Decimal("1250.00")),
    ("$1,250.00", Decimal("1250.00")),
    (" 1250 ", Decimal("1250")),
    ("0.5", Decimal("0.5")),
    ("-50.00", Decimal("-50.00")),
    ("(50.00)", Decimal("-50.00")),
    ("50.00 CR", Decimal("-50.00")),
    ("0", Decimal("0")),
])
def test_parse_money_reads_what_a_clerk_types(typed, expected):
    assert parse_money(typed) == expected
    assert isinstance(parse_money(typed), Decimal)


@pytest.mark.parametrize("typed", ["", "   "])
def test_blank_money_means_not_printed(typed):
    assert parse_money(typed) is None


@pytest.mark.parametrize("typed", ["abc", "12.345", "1.2.3", "$", "12,50 EUR", "--5"])
def test_parse_money_refuses_non_amounts_with_a_plain_message(typed):
    with pytest.raises(ValueError, match="is not an amount. Type it like 1250.00"):
        parse_money(typed)


def test_as_typed_shows_money_with_two_decimals_and_none_as_blank():
    assert as_typed(Decimal("2650")) == "2650.00"
    assert as_typed(None) == ""
    assert as_typed("INV-0042") == "INV-0042"


def test_only_real_changes_are_recorded_and_the_ai_reading_is_untouched():
    ai = fields_for("02")
    typed = {"subtotal": "$2,560.00", "total": "2560", "invoice_number": " KW-5630 "}
    corrected, changes, errors = apply_corrections(ai, typed)
    assert errors == {}
    assert {c.field for c in changes} == {"subtotal", "total"}
    assert corrected.subtotal == Decimal("2560.00") and corrected.total == Decimal("2560")
    assert ai.subtotal == Decimal("2650.00")  # the AI's reading is kept as it was


def test_blank_text_field_becomes_not_found():
    corrected, changes, _ = apply_corrections(fields_for("01"), {"vendor_name": "  "})
    assert corrected.vendor_name is None
    assert [c.field for c in changes] == ["vendor_name"]


def test_any_error_applies_nothing():
    ai = fields_for("02")
    corrected, changes, errors = apply_corrections(ai, {"subtotal": "2560.00", "total": "lots"})
    assert corrected is ai and changes == []
    assert list(errors) == ["total"]


def test_correcting_the_misread_subtotal_clears_the_maths_problem():
    history, suppliers = load_paid_invoices(), load_suppliers()
    ai = fields_for("02")
    corrected, _, _ = apply_corrections(ai, {"subtotal": "2560.00", "total": "2560.00"})
    before = run_checks(ai, history, suppliers).results
    after = run_checks(corrected, history, suppliers).results
    assert [r.check_id for r in cleared_by_corrections(before, after)] == ["line_items_subtotal_mismatch"]


def test_editing_the_invoice_number_past_a_duplicate_block_is_reported():
    history, suppliers = load_paid_invoices(), load_suppliers()
    ai = fields_for("03")
    corrected, _, _ = apply_corrections(ai, {"invoice_number": "INV0043"})
    before = run_checks(ai, history, suppliers).results
    after = run_checks(corrected, history, suppliers).results
    cleared = cleared_by_corrections(before, after)
    assert any(r.check_id == "exact_duplicate" and r.blocks_approval for r in cleared)
