"""All checks together, against the answers written down before any testing."""

from datetime import date

import pytest

from checks import Overall, Status, run_checks
from history import PaidInvoice, load_paid_invoices
from suppliers import load_suppliers
from tests.ground_truth import INVOICES, fields_for

TODAY = date(2026, 12, 31)

# Warnings that follow from an expected flag rather than being a new problem.
# 06 has no invoice number, so the exact-duplicate check reports it could not run.
KNOCK_ON = {"06": {"exact_duplicate"}}


@pytest.mark.parametrize("invoice_id", sorted(INVOICES))
def test_overall_status_and_flags_match_ground_truth(invoice_id):
    expected = INVOICES[invoice_id]["expected"]
    report = run_checks(fields_for(invoice_id), load_paid_invoices(), load_suppliers(), TODAY)
    assert report.status == Overall(expected["status"])
    flagged = {r.check_id for r in report.results if r.status != Status.PASS}
    assert flagged == set(expected["flags"]) | KNOCK_ON.get(invoice_id, set())


def test_parsed_date_feeds_the_duplicates_check(clean_invoice):
    # A paid invoice from the same supplier for the same total, dated 03/01/2026.
    inv = clean_invoice.model_copy(update={"invoice_number": "INV-0099"})
    history = load_paid_invoices() + [
        PaidInvoice("Quillfeather Office Supply LLC", "INV-0050", date(2026, 3, 1),
                    clean_invoice.total, date(2026, 3, 20)),
    ]

    def possible(raw_date):
        report = run_checks(inv.model_copy(update={"invoice_date_raw": raw_date, "due_date_raw": None}),
                            history, load_suppliers(), TODAY)
        return next(r for r in report.results if r.check_id == "possible_duplicate")

    assert possible("03/15/2026").status == Status.WARNING   # 14 days after the paid one
    assert possible("12/08/2026").status == Status.PASS      # 282 days after: outside 90
    unknown = possible("next Tuesday")                       # unreadable: search all dates
    assert unknown.status == Status.WARNING and "date is unknown" in unknown.reason


def test_blocked_beats_needs_review():
    report = run_checks(fields_for("03"), load_paid_invoices(), load_suppliers(), TODAY)
    assert report.status == Overall.BLOCKED
