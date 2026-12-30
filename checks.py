"""Plain-code checks on an extracted invoice. No AI here.

Each check returns CheckResult objects: pass / warning / fail, with a one-line
reason written for a clerk, not a developer.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from history import PaidInvoice
from models import ExtractedInvoice


class Status(str, Enum):
    PASS = "pass"
    WARNING = "warning"
    FAIL = "fail"


@dataclass(frozen=True)
class CheckResult:
    check_id: str
    status: Status
    reason: str
    blocks_approval: bool = False
    # Earlier invoices this result refers to, so the UI can show them side by side.
    matches: tuple[PaidInvoice, ...] = ()


def _usd(amount: Decimal) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}${abs(amount):,.2f}"


def _us_date(d: date) -> str:
    return f"{d:%m/%d/%Y}"


# field -> (how a clerk would say it, status if missing)
# FAIL: the invoice can't be processed or matched without it.
# WARNING: needed for a later check, but a clerk can work around it.
REQUIRED_FIELDS: dict[str, tuple[str, Status]] = {
    "vendor_name": ("Supplier name", Status.FAIL),
    "invoice_number": ("Invoice number", Status.FAIL),
    "invoice_date_raw": ("Invoice date", Status.FAIL),
    "total": ("Amount due", Status.FAIL),
    "due_date_raw": ("Due date", Status.WARNING),
    "line_items": ("Line items", Status.WARNING),
}


def _is_missing(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, list):
        return len(value) == 0
    return False


def check_missing_fields(invoice: ExtractedInvoice) -> list[CheckResult]:
    """One result per required field, so the clerk sees what was found as well as what wasn't."""
    results = []
    for field, (label, status_if_missing) in REQUIRED_FIELDS.items():
        check_id = f"missing_{field.removesuffix('_raw')}"
        if _is_missing(getattr(invoice, field)):
            results.append(CheckResult(check_id, status_if_missing, f"{label} not found on the invoice."))
        else:
            results.append(CheckResult(check_id, Status.PASS, f"{label} found."))
    return results


# --- Duplicates ---------------------------------------------------------------

POSSIBLE_DUPLICATE_WINDOW_DAYS = 90

# Legal-form words dropped from the END of a supplier name before comparing.
_LEGAL_SUFFIXES = {
    "ltd", "limited", "llc", "inc", "incorporated", "co", "company",
    "corp", "corporation", "plc", "lp", "llp",
}


def normalize_invoice_number(number: str) -> str:
    """'INV-0042', 'INV0042' and 'inv 42' all become 'INV42'.

    Uppercase, keep only letters and digits, and drop leading zeros of each
    run of digits (so 'INV-0042' matches 'INV42' but not 'INV420').
    """
    compact = re.sub(r"[^A-Z0-9]", "", number.upper())
    return re.sub(r"(?<![0-9])0+(?=[0-9])", "", compact)


def normalize_vendor_name(name: str) -> str:
    """'Acme Ltd', 'ACME Limited' and 'Acme, L.L.C.' all become 'acme'."""
    text = name.casefold().replace("&", " and ").replace(".", "")
    words = re.sub(r"[^a-z0-9]+", " ", text).split()
    while len(words) > 1 and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)


def check_duplicates(
    invoice: ExtractedInvoice,
    invoice_date: date | None,
    history: list[PaidInvoice],
) -> list[CheckResult]:
    """Exact duplicate (blocks approval) and possible duplicate (warning).

    invoice_date is the parsed invoice date, or None if it is missing or could
    not be trusted. With no date, the possible-duplicate search ignores the
    90-day window rather than skipping the check: missing a duplicate costs more
    than an extra warning.
    """
    if not invoice.vendor_name or not invoice.vendor_name.strip():
        return [CheckResult("exact_duplicate", Status.WARNING,
                            "No supplier name, so duplicate checks could not run.")]

    vendor = normalize_vendor_name(invoice.vendor_name)
    same_vendor = [p for p in history if normalize_vendor_name(p.vendor_name) == vendor]

    # Exact: same supplier and same invoice number. Blocks even if the amount differs.
    if invoice.invoice_number and invoice.invoice_number.strip():
        number = normalize_invoice_number(invoice.invoice_number)
        exact = [p for p in same_vendor if normalize_invoice_number(p.invoice_number) == number]
        if exact:
            paid = exact[0]
            reason = (f"Same supplier and invoice number as {paid.invoice_number}, "
                      f"already paid on {_us_date(paid.paid_date)}. Approval blocked.")
            if invoice.total is not None and invoice.total != paid.total:
                reason = (f"Invoice number {paid.invoice_number} was already paid on "
                          f"{_us_date(paid.paid_date)} for {_usd(paid.total)}; this one says "
                          f"{_usd(invoice.total)}. Approval blocked.")
            # An exact duplicate replaces the possible-duplicate result: one flag, not two.
            return [CheckResult("exact_duplicate", Status.FAIL, reason,
                                blocks_approval=True, matches=tuple(exact))]
        results = [CheckResult("exact_duplicate", Status.PASS,
                               "No paid invoice from this supplier has this invoice number.")]
    else:
        results = [CheckResult("exact_duplicate", Status.WARNING,
                               "No invoice number, so the exact duplicate check could not run.")]

    # Possible: same supplier and same total, within the window either side.
    if invoice.total is None:
        results.append(CheckResult("possible_duplicate", Status.WARNING,
                                   "No amount due, so the possible-duplicate check could not run."))
        return results

    window = POSSIBLE_DUPLICATE_WINDOW_DAYS
    possible = [
        p for p in same_vendor
        if p.total == invoice.total
        and (invoice_date is None or abs((p.invoice_date - invoice_date).days) <= window)
    ]
    if possible:
        first = possible[0]
        more = f" (and {len(possible) - 1} more)" if len(possible) > 1 else ""
        when = "" if invoice_date is not None else " The invoice date is unknown, so all dates were searched."
        results.append(CheckResult(
            "possible_duplicate", Status.WARNING,
            f"Same supplier and amount ({_usd(invoice.total)}) as {first.invoice_number} dated "
            f"{_us_date(first.invoice_date)}{more}. Check it is not the same work billed twice.{when}",
            matches=tuple(possible),
        ))
    else:
        results.append(CheckResult(
            "possible_duplicate", Status.PASS,
            f"No paid invoice from this supplier for the same amount within {window} days.",
        ))
    return results
