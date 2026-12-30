from datetime import date, timedelta
from decimal import Decimal

import pytest

from checks import (
    Status,
    check_duplicates,
    normalize_invoice_number,
    normalize_vendor_name,
)
from history import PaidInvoice, load_paid_invoices
from tests.ground_truth import INVOICES, fields_for


@pytest.fixture
def history():
    return load_paid_invoices()


def by_id(results):
    return {r.check_id: r for r in results}


# --- Normalising ----------------------------------------------------------------

@pytest.mark.parametrize("variant", ["INV-0042", "INV0042", "inv 42", "Inv.42", " INV 0042 ", "inv-42"])
def test_invoice_number_variants_match(variant):
    assert normalize_invoice_number(variant) == normalize_invoice_number("INV-0042") == "INV42"


@pytest.mark.parametrize("different", ["INV-0043", "INV-420", "INV-4200", "IN-0042"])
def test_different_invoice_numbers_do_not_match(different):
    assert normalize_invoice_number(different) != normalize_invoice_number("INV-0042")


@pytest.mark.parametrize("variant", ["Acme Ltd", "Acme Limited", "ACME LIMITED.", "Acme, Ltd.", "acme ltd"])
def test_vendor_name_variants_match(variant):
    assert normalize_vendor_name(variant) == normalize_vendor_name("Acme Ltd") == "acme"


@pytest.mark.parametrize("a, b", [
    ("Hollin & Pike Janitorial LLC", "Hollin and Pike Janitorial"),
    ("Quillfeather Office Supply LLC", "QUILLFEATHER OFFICE SUPPLY, L.L.C."),
    ("Tallowmere Paving Co.", "Tallowmere Paving Company"),
])
def test_real_supplier_variants_match(a, b):
    assert normalize_vendor_name(a) == normalize_vendor_name(b)


def test_different_suppliers_do_not_match():
    assert normalize_vendor_name("Acme Ltd") != normalize_vendor_name("Acme Logistics Ltd")


def test_suffix_only_in_the_middle_is_kept():
    # "Co" is only dropped at the end, not from inside a name.
    assert normalize_vendor_name("Co Operative Bakers Ltd") == "co operative bakers"


# --- Exact duplicates -------------------------------------------------------------

def test_exact_duplicate_blocks_approval(history):
    results = check_duplicates(fields_for("03"), date(2026, 11, 20), history)
    assert len(results) == 1  # replaces the possible-duplicate result
    [r] = results
    assert r.check_id == "exact_duplicate"
    assert r.status == Status.FAIL
    assert r.blocks_approval
    assert [m.invoice_number for m in r.matches] == ["INV-0042"]
    assert "INV-0042" in r.reason and "12/04/2026" in r.reason


def test_exact_duplicate_with_different_amount_still_blocks(history):
    inv = fields_for("03").model_copy(update={"total": Decimal("500.00")})
    [r] = check_duplicates(inv, date(2026, 11, 20), history)
    assert r.status == Status.FAIL and r.blocks_approval
    assert "$486.40" in r.reason and "$500.00" in r.reason


def test_exact_duplicate_found_despite_vendor_name_variant(history):
    inv = fields_for("03").model_copy(update={"vendor_name": "QUILLFEATHER OFFICE SUPPLY, L.L.C.",
                                              "invoice_number": "inv 42"})
    [r] = check_duplicates(inv, date(2026, 11, 20), history)
    assert r.status == Status.FAIL


def test_same_number_from_another_supplier_is_not_a_duplicate(history):
    inv = fields_for("01").model_copy(update={"invoice_number": "TP-1121"})  # Tallowmere's number
    assert by_id(check_duplicates(inv, date(2026, 12, 8), history))["exact_duplicate"].status == Status.PASS


def test_missing_invoice_number_warns_check_could_not_run(history):
    results = by_id(check_duplicates(fields_for("06"), date(2026, 12, 10), history))
    exact = results["exact_duplicate"]
    assert exact.status == Status.WARNING and not exact.blocks_approval
    assert "could not run" in exact.reason
    assert results["possible_duplicate"].status == Status.PASS  # still checked


# --- Possible duplicates ----------------------------------------------------------

def test_possible_duplicate_warns_and_shows_earlier_invoice(history):
    results = by_id(check_duplicates(fields_for("04"), date(2026, 12, 14), history))
    assert results["exact_duplicate"].status == Status.PASS
    r = results["possible_duplicate"]
    assert r.status == Status.WARNING and not r.blocks_approval
    assert [m.invoice_number for m in r.matches] == ["TP-1121"]
    assert "TP-1121" in r.reason and "$12,600.00" in r.reason


def _one_paid(days_apart: int) -> tuple[list[PaidInvoice], date]:
    paid_on = date(2026, 1, 1)
    history = [PaidInvoice("Acme Ltd", "A-1", paid_on, Decimal("100.00"), paid_on)]
    return history, paid_on + timedelta(days=days_apart)


@pytest.mark.parametrize("days, expected", [(90, Status.WARNING), (91, Status.PASS),
                                            (-90, Status.WARNING), (-91, Status.PASS)])
def test_window_is_90_days_either_side(clean_invoice, days, expected):
    history, invoice_date = _one_paid(days)
    inv = clean_invoice.model_copy(update={"vendor_name": "Acme Limited", "invoice_number": "A-2",
                                           "total": Decimal("100.00")})
    assert by_id(check_duplicates(inv, invoice_date, history))["possible_duplicate"].status == expected


def test_unknown_date_searches_all_dates(clean_invoice):
    history, _ = _one_paid(0)
    inv = clean_invoice.model_copy(update={"vendor_name": "Acme Ltd", "invoice_number": "A-2",
                                           "total": Decimal("100.00")})
    r = by_id(check_duplicates(inv, None, history))["possible_duplicate"]
    assert r.status == Status.WARNING
    assert "date is unknown" in r.reason


def test_same_amount_from_another_supplier_is_fine(history):
    inv = fields_for("04").model_copy(update={"vendor_name": "Kestrelwood IT Services Inc."})
    assert by_id(check_duplicates(inv, date(2026, 12, 14), history))["possible_duplicate"].status == Status.PASS


def test_every_reason_is_one_line(history):
    for invoice_id in sorted(INVOICES):
        for r in check_duplicates(fields_for(invoice_id), None, history):
            assert r.reason and "\n" not in r.reason


# --- Ground truth -----------------------------------------------------------------

@pytest.mark.parametrize("invoice_id", sorted(INVOICES))
def test_matches_ground_truth(invoice_id, history):
    expected = INVOICES[invoice_id]["expected"]
    invoice_date = date.fromisoformat(expected["parsed_dates"]["invoice_date"])
    results = by_id(check_duplicates(fields_for(invoice_id), invoice_date, history))

    exact = results["exact_duplicate"]
    assert (exact.status == Status.FAIL) == ("exact_duplicate" in expected["flags"])
    assert exact.blocks_approval == ("exact_duplicate" in expected["flags"])

    possible = results.get("possible_duplicate")
    is_possible = possible is not None and possible.status == Status.WARNING
    assert is_possible == ("possible_duplicate" in expected["flags"])
