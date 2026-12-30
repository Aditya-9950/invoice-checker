"""Clerk corrections: the clerk fixes a field the AI misread, and the checks run again.

Corrections never change the AI's reading itself. They make a new copy, and the page
keeps both so it can show what was changed and from what.
"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from checks import CheckResult, Status
from models import ExtractedInvoice

# (field, label, kind). Kind "money" is parsed to Decimal; "text" is kept as typed.
EDITABLE_FIELDS: list[tuple[str, str, str]] = [
    ("vendor_name", "Supplier", "text"),
    ("invoice_number", "Invoice number", "text"),
    ("invoice_date_raw", "Invoice date (as printed)", "text"),
    ("due_date_raw", "Due date (as printed)", "text"),
    ("subtotal", "Subtotal", "money"),
    ("discount", "Discount", "money"),
    ("shipping", "Shipping", "money"),
    ("tax", "Sales tax", "money"),
    ("total", "Amount due", "money"),
    ("bank_routing_number", "Bank routing number", "text"),
    ("bank_account_number", "Bank account number", "text"),
]
LABELS = {field: label for field, label, _ in EDITABLE_FIELDS}

_MONEY = re.compile(r"^-?\d+(\.\d{1,2})?$")


def parse_money(typed: str) -> Decimal | None:
    """'$1,250.00' -> 1250.00, '(50.00)' or '50.00 CR' -> -50.00, blank -> None.

    Raises ValueError with a message a clerk understands.
    """
    s = typed.strip()
    if not s:
        return None
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1].strip()
    if s.upper().endswith("CR"):
        negative, s = True, s[:-2].strip()
    s = s.replace("$", "").replace(",", "").replace(" ", "")
    if not _MONEY.match(s):
        raise ValueError(f"'{typed.strip()}' is not an amount. Type it like 1250.00.")
    try:
        amount = Decimal(s)
    except InvalidOperation:  # pragma: no cover - the pattern already rules this out
        raise ValueError(f"'{typed.strip()}' is not an amount. Type it like 1250.00.")
    return -amount if negative else amount


def as_typed(value) -> str:
    """How a current value is shown in the correction box."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    return str(value)


@dataclass(frozen=True)
class Correction:
    field: str
    ai_value: object
    new_value: object


def apply_corrections(
    ai_reading: ExtractedInvoice, typed: dict[str, str]
) -> tuple[ExtractedInvoice, list[Correction], dict[str, str]]:
    """Apply what the clerk typed on top of the AI's reading.

    Returns (corrected invoice, corrections that differ from the AI, errors by field).
    If there are any errors, the corrected invoice is the AI's reading unchanged.
    """
    kinds = {field: kind for field, _, kind in EDITABLE_FIELDS}
    updates, errors = {}, {}
    for field, text in typed.items():
        if kinds[field] == "money":
            try:
                updates[field] = parse_money(text)
            except ValueError as exc:
                errors[field] = str(exc)
        else:
            updates[field] = text.strip() or None
    if errors:
        return ai_reading, [], errors

    changes = [
        Correction(field, getattr(ai_reading, field), new)
        for field, new in updates.items()
        if new != getattr(ai_reading, field)
    ]
    corrected = ai_reading.model_copy(update={c.field: c.new_value for c in changes})
    return corrected, changes, {}


def cleared_by_corrections(before: list[CheckResult], after: list[CheckResult]) -> list[CheckResult]:
    """Problems on the AI's reading that no longer show after the clerk's corrections.

    Shown on the page so a correction can never make a problem disappear silently,
    e.g. editing the invoice number to get past a duplicate block.
    """
    still_open = {r.check_id for r in after if r.status != Status.PASS}
    return [r for r in before if r.status != Status.PASS and r.check_id not in still_open]
