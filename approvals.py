"""Mark as approved: the clerk's decision, recorded so the same invoice cannot go through twice.

The tool still never approves by itself. The clerk clicks the button, and only when no
check blocks approval. An approved invoice joins the history the duplicate checks search,
for the rest of this browser session (a real system would write it to the finance system).
"""

from datetime import date

from checks import Overall, Report
from history import PaidInvoice
from models import ExtractedInvoice


def approval_blockers(invoice: ExtractedInvoice, report: Report) -> list[str]:
    """Reasons the Approve button is off, each one line a clerk understands. Empty = can approve."""
    reasons = [r.reason for r in report.results if r.blocks_approval]
    if invoice.total is not None and invoice.total <= 0:
        reasons.append("The amount due is not a positive amount, so there is nothing to approve for payment.")
    # Without these the approval could not be recorded, so the duplicate checks could not catch a copy.
    needed = [("supplier", invoice.vendor_name), ("invoice number", invoice.invoice_number),
              ("amount due", invoice.total), ("invoice date", report.dates.invoice_date)]
    missing = [name for name, value in needed if value is None or (isinstance(value, str) and not value.strip())]
    if missing:
        reasons.append(f"Can't record the approval without the {', '.join(missing)}. "
                       "Correct the field above if it is printed on the document.")
    return reasons


def needs_acknowledgement(report: Report, cleared_count: int) -> bool:
    """Issues listed, or problems cleared by corrections: the clerk must confirm they checked them."""
    return report.status != Overall.NO_ISSUES or cleared_count > 0


def to_history(invoice: ExtractedInvoice, invoice_date: date, today: date) -> PaidInvoice:
    """The record added to the session history. Call only when approval_blockers() is empty."""
    return PaidInvoice(
        vendor_name=invoice.vendor_name,
        invoice_number=invoice.invoice_number,
        invoice_date=invoice_date,
        total=invoice.total,
        paid_date=today,
        approved_in_session=True,
    )
