from datetime import date
from decimal import Decimal

from approvals import approval_blockers, needs_acknowledgement, to_history
from checks import run_checks
from history import load_paid_invoices
from suppliers import load_suppliers
from tests.ground_truth import fields_for

TODAY = date(2026, 12, 31)


def report_for(invoice, history=None):
    return run_checks(invoice, load_paid_invoices() if history is None else history, load_suppliers(), today=TODAY)


def test_clean_invoice_can_be_approved_without_extra_confirmation():
    inv = fields_for("01")
    report = report_for(inv)
    assert approval_blockers(inv, report) == []
    assert not needs_acknowledgement(report, cleared_count=0)


def test_issues_or_cleared_problems_need_the_clerk_to_confirm():
    report = report_for(fields_for("02"))
    assert approval_blockers(fields_for("02"), report) == []
    assert needs_acknowledgement(report, cleared_count=0)
    assert needs_acknowledgement(report_for(fields_for("01")), cleared_count=1)


def test_exact_duplicate_turns_approval_off_with_the_check_reason():
    inv = fields_for("03")
    blockers = approval_blockers(inv, report_for(inv))
    assert len(blockers) == 1 and "INV-0042" in blockers[0]


def test_no_invoice_number_means_the_approval_cannot_be_recorded():
    inv = fields_for("06")
    blockers = approval_blockers(inv, report_for(inv))
    assert blockers == ["Can't record the approval without the invoice number. "
                        "Correct the field above if it is printed on the document."]


def test_zero_or_negative_amount_cannot_be_approved():
    for total in ("0.00", "-50.00"):
        inv = fields_for("01").model_copy(update={"total": Decimal(total)})
        assert any("not a positive amount" in b for b in approval_blockers(inv, report_for(inv)))


def test_approved_invoice_blocks_the_next_copy_with_approved_wording():
    inv = fields_for("01")
    record = to_history(inv, report_for(inv).dates.invoice_date, TODAY)
    assert record.approved_in_session and record.paid_date == TODAY

    again = report_for(inv, load_paid_invoices() + [record])
    blocking = [r for r in again.results if r.blocks_approval]
    assert len(blocking) == 1
    assert "already approved on 12/31/2026" in blocking[0].reason
    assert approval_blockers(inv, again)  # the button is off for the copy
