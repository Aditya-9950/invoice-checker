import pytest

from checks import Status, check_bank_details, routing_checksum_ok
from suppliers import load_suppliers
from tests.ground_truth import INVOICES, fields_for

BANK_IDS = {"bank_details_changed", "routing_number_invalid", "supplier_not_on_record"}


@pytest.fixture
def suppliers():
    return load_suppliers()


def by_id(results):
    return {r.check_id: r for r in results}


# --- Routing check digit ----------------------------------------------------------

def test_worked_example_from_the_review():
    # 0·3 + 7·7 + 3·1 + 9·3 + 1·7 + 5·1 + 4·3 + 2·7 + 3·1 = 120, ends in 0
    assert routing_checksum_ok("073915423")
    # Last two digits swapped: total 126
    assert not routing_checksum_ok("073915432")


def test_every_seed_routing_number_is_valid(suppliers):
    assert all(routing_checksum_ok(s.bank_routing_number) for s in suppliers)


@pytest.mark.parametrize("bad", ["07391542", "0739154230", "07391542A", ""])
def test_wrong_length_or_non_digits_is_invalid(bad):
    assert not routing_checksum_ok(bad)


def test_misread_routing_number_fails(clean_invoice, suppliers):
    inv = clean_invoice.model_copy(update={"bank_routing_number": "073915432"})
    r = by_id(check_bank_details(inv, suppliers))["routing_number_invalid"]
    assert r.status == Status.FAIL
    assert "check-digit" in r.reason


def test_short_routing_number_fails(clean_invoice, suppliers):
    inv = clean_invoice.model_copy(update={"bank_routing_number": "07391542"})
    r = by_id(check_bank_details(inv, suppliers))["routing_number_invalid"]
    assert r.status == Status.FAIL and "not 9 digits" in r.reason


def test_spaces_and_dashes_are_ignored(clean_invoice, suppliers):
    inv = clean_invoice.model_copy(update={"bank_routing_number": "0739-15423",
                                           "bank_account_number": "4410 0238 17"})
    assert all(r.status == Status.PASS for r in check_bank_details(inv, suppliers))


# --- Compared with the supplier record ----------------------------------------------

def test_full_match_passes(clean_invoice, suppliers):
    results = by_id(check_bank_details(clean_invoice, suppliers))
    assert results["bank_details_changed"].status == Status.PASS
    assert results["bank_details_changed"].reason == "Bank details match the supplier record."
    assert results["routing_number_invalid"].status == Status.PASS


def test_changed_bank_details_fail_even_with_valid_check_digit(suppliers):
    results = by_id(check_bank_details(fields_for("05"), suppliers))
    # The fraudster's routing number is real, so the check digit passes...
    assert results["routing_number_invalid"].status == Status.PASS
    # ...and only the comparison with the record catches it.
    r = results["bank_details_changed"]
    assert r.status == Status.FAIL
    assert "routing 115029688 (record 091337423)" in r.reason
    assert "account ending 5530 (record ending 8859)" in r.reason
    assert "contact details on file" in r.reason


def test_full_account_numbers_never_shown(suppliers):
    r = by_id(check_bank_details(fields_for("05"), suppliers))["bank_details_changed"]
    assert "7004318859" not in r.reason and "6620195530" not in r.reason


def test_masked_account_matching_last_4_passes_but_says_partial(suppliers):
    results = by_id(check_bank_details(fields_for("06"), suppliers))
    r = results["bank_details_changed"]
    assert r.status == Status.PASS
    assert "partly hidden" in r.reason


def test_masked_account_with_wrong_last_4_fails(suppliers):
    inv = fields_for("06").model_copy(update={"bank_account_number": "****1111"})
    r = by_id(check_bank_details(inv, suppliers))["bank_details_changed"]
    assert r.status == Status.FAIL
    assert "ending 1111" in r.reason


@pytest.mark.parametrize("masked, expected", [("55****0264", Status.PASS), ("99****0264", Status.FAIL),
                                              ("XXXXXX0264", Status.PASS)])
def test_mask_in_the_middle_or_with_x(suppliers, masked, expected):
    inv = fields_for("06").model_copy(update={"bank_account_number": masked})
    assert by_id(check_bank_details(inv, suppliers))["bank_details_changed"].status == expected


def test_masked_routing_number_is_not_check_digit_tested(clean_invoice, suppliers):
    inv = clean_invoice.model_copy(update={"bank_routing_number": "*****5423"})
    results = by_id(check_bank_details(inv, suppliers))
    assert "routing_number_invalid" not in results
    assert results["bank_details_changed"].status == Status.PASS


def test_no_bank_details_pays_account_on_file(suppliers):
    results = by_id(check_bank_details(fields_for("02"), suppliers))
    assert list(results) == ["bank_details_changed"]
    assert results["bank_details_changed"].status == Status.PASS
    assert "account on file" in results["bank_details_changed"].reason


def test_only_account_number_shown(clean_invoice, suppliers):
    inv = clean_invoice.model_copy(update={"bank_routing_number": None})
    r = by_id(check_bank_details(inv, suppliers))["bank_details_changed"]
    assert r.status == Status.PASS and "Only the account number" in r.reason


def test_unknown_supplier_warns(clean_invoice, suppliers):
    inv = clean_invoice.model_copy(update={"vendor_name": "Brand New Supplies LLC"})
    r = by_id(check_bank_details(inv, suppliers))["supplier_not_on_record"]
    assert r.status == Status.WARNING


def test_supplier_name_variant_still_finds_record(clean_invoice, suppliers):
    inv = clean_invoice.model_copy(update={"vendor_name": "QUILLFEATHER OFFICE SUPPLY, L.L.C."})
    assert by_id(check_bank_details(inv, suppliers))["bank_details_changed"].status == Status.PASS


# --- All reasons, ground truth ------------------------------------------------------

def test_every_reason_is_one_line(suppliers):
    for invoice_id in sorted(INVOICES):
        for r in check_bank_details(fields_for(invoice_id), suppliers):
            assert r.reason and "\n" not in r.reason


@pytest.mark.parametrize("invoice_id", sorted(INVOICES))
def test_matches_ground_truth(invoice_id, suppliers):
    expected = {f for f in INVOICES[invoice_id]["expected"]["flags"] if f in BANK_IDS}
    results = check_bank_details(fields_for(invoice_id), suppliers)
    assert {r.check_id for r in results if r.status != Status.PASS} == expected
