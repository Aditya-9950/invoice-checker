"""Plain-code checks on an extracted invoice. No AI here.

Each check returns CheckResult objects: pass / warning / fail, with a one-line
reason written for a clerk, not a developer.
"""

from dataclasses import dataclass
from enum import Enum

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
