from datetime import date

import pytest

from checks import Status, check_dates
from tests.ground_truth import INVOICES, fields_for

TODAY = date(2026, 12, 31)  # fixed, so the tests don't change with the calendar


def run(inv_date, due_date, base, today=TODAY):
    inv = base.model_copy(update={"invoice_date_raw": inv_date, "due_date_raw": due_date})
    parsed, results = check_dates(inv, today)
    return parsed, {r.check_id: r for r in results}


def test_ambiguous_dates_default_to_us_and_are_not_flagged(clean_invoice):
    # 12/08 and 01/07 could be read either way; nothing on the invoice contradicts US.
    parsed, results = run("12/08/2026", "01/07/2027", clean_invoice)
    assert parsed.invoice_date == date(2026, 12, 8) and parsed.due_date == date(2027, 1, 7)
    assert results["date_format_conflict"].status == Status.PASS
    assert results["date_format_conflict"].reason == (
        "Dates read as US month-first: invoice 12/08/2026, due 01/07/2027."
    )


def test_day_first_only_date_is_flagged_and_read_day_first(clean_invoice):
    parsed, results = run("14/12/2026", "13/01/2027", clean_invoice)
    assert parsed.invoice_date == date(2026, 12, 14) and parsed.due_date == date(2027, 1, 13)
    r = results["date_format_conflict"]
    assert r.status == Status.WARNING
    assert "14/12/2026 cannot be month-first" in r.reason
    assert "invoice 12/14/2026, due 01/13/2027" in r.reason  # shown back in US format


def test_one_day_first_date_decides_for_an_ambiguous_one(clean_invoice):
    # 03/04/2026 alone would be March 4; next to 14/03/2026 it must be 3 April.
    parsed, results = run("14/03/2026", "03/04/2026", clean_invoice)
    assert parsed.due_date == date(2026, 4, 3)
    assert results["date_format_conflict"].status == Status.WARNING


def test_due_before_invoice_month_first_switches_to_day_first(clean_invoice):
    # Month-first: invoice Dec 1, due Jan 2 of the same year (before). Day-first: 12 Jan, 2 Feb.
    parsed, results = run("12/01/2026", "02/02/2026", clean_invoice)
    assert parsed.invoice_date == date(2026, 1, 12)
    r = results["date_format_conflict"]
    assert r.status == Status.WARNING and "would be before the invoice date" in r.reason
    assert "due_before_invoice" not in results


def test_mixed_formats_fail_and_return_no_dates(clean_invoice):
    parsed, results = run("12/14/2026", "14/01/2027", clean_invoice)
    assert results["date_format_conflict"].status == Status.FAIL
    assert parsed.invoice_date is None and parsed.due_date is None


def test_due_before_invoice_either_way_fails(clean_invoice):
    parsed, results = run("12/20/2026", "12/10/2026", clean_invoice)
    assert results["date_format_conflict"].status == Status.PASS
    assert results["due_before_invoice"].status == Status.FAIL


def test_future_invoice_date_warns(clean_invoice):
    _, results = run("02/15/2027", "03/17/2027", clean_invoice)
    assert results["invoice_date_in_future"].status == Status.WARNING


@pytest.mark.parametrize("raw, expected", [
    ("2026-12-08", date(2026, 12, 8)),
    ("December 8, 2026", date(2026, 12, 8)),
    ("Dec 8th 2026", date(2026, 12, 8)),
    ("8 December 2026", date(2026, 12, 8)),
    ("12-08-2026", date(2026, 12, 8)),
    ("12.08.26", date(2026, 12, 8)),
    ("05/05/2026", date(2026, 5, 5)),
])
def test_other_formats(clean_invoice, raw, expected):
    parsed, results = run(raw, None, clean_invoice)
    assert parsed.invoice_date == expected
    assert results["date_format_conflict"].status == Status.PASS


def test_unambiguous_formats_do_not_claim_us_reading(clean_invoice):
    _, results = run("2026-12-08", "January 7, 2027", clean_invoice)
    assert results["date_format_conflict"].reason == "Dates read: invoice 12/08/2026, due 01/07/2027."


@pytest.mark.parametrize("raw", ["13/13/2026", "next Tuesday", "31/02/2026"])
def test_unreadable_date_warns_and_gives_none(clean_invoice, raw):
    parsed, results = run(raw, None, clean_invoice)
    assert parsed.invoice_date is None
    assert results["date_unreadable"].status == Status.WARNING
    assert raw in results["date_unreadable"].reason


def test_missing_dates_give_no_date_results(clean_invoice):
    parsed, results = run(None, "  ", clean_invoice)
    assert parsed.invoice_date is None and results == {}


def test_every_reason_is_one_line():
    for invoice_id in sorted(INVOICES):
        for r in check_dates(fields_for(invoice_id), TODAY)[1]:
            assert r.reason and "\n" not in r.reason


@pytest.mark.parametrize("invoice_id", sorted(INVOICES))
def test_matches_ground_truth(invoice_id):
    expected = INVOICES[invoice_id]["expected"]
    parsed, results = check_dates(fields_for(invoice_id), TODAY)
    assert parsed.invoice_date == date.fromisoformat(expected["parsed_dates"]["invoice_date"])
    assert parsed.due_date == date.fromisoformat(expected["parsed_dates"]["due_date"])
    date_flags = {f for f in expected["flags"] if f.startswith("date_") or f.startswith("due_")}
    assert {r.check_id for r in results if r.status != Status.PASS} == date_flags
