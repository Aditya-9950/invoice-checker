"""Plain-code checks on an extracted invoice. No AI here.

Each check returns CheckResult objects: pass / warning / fail, with a one-line
reason written for a clerk, not a developer.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum

from history import PaidInvoice
from models import ExtractedInvoice
from suppliers import Supplier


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
                      f"already {paid.recorded_as} on {_us_date(paid.paid_date)}. Approval blocked.")
            if invoice.total is not None and invoice.total != paid.total:
                reason = (f"Invoice number {paid.invoice_number} was already {paid.recorded_as} on "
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


# --- Maths ----------------------------------------------------------------------

CENT = Decimal("0.01")


def _qty(q: Decimal) -> str:
    return f"{q.normalize():f}"


def _line_sum(invoice: ExtractedInvoice) -> Decimal | None:
    """Sum of line amounts, or None if there are no lines or any line has no amount."""
    if not invoice.line_items or any(li.amount is None for li in invoice.line_items):
        return None
    return sum((li.amount for li in invoice.line_items), Decimal("0"))


def _check_line_amounts(invoice: ExtractedInvoice) -> CheckResult:
    lines = invoice.line_items
    if not lines:
        return CheckResult("line_amount_mismatch", Status.WARNING,
                           "No line items, so line amounts could not be checked.")
    checkable = [(n, li) for n, li in enumerate(lines, start=1)
                 if li.quantity is not None and li.unit_price is not None and li.amount is not None]
    # Within a cent either way: suppliers round half-up or half-even, and both are fine.
    wrong = [(n, li) for n, li in checkable if abs(li.quantity * li.unit_price - li.amount) >= CENT]
    if wrong:
        n, li = wrong[0]
        more = f" ({len(wrong) - 1} more line(s) also wrong)" if len(wrong) > 1 else ""
        expected = (li.quantity * li.unit_price).quantize(CENT)
        return CheckResult(
            "line_amount_mismatch", Status.FAIL,
            f"Line {n} ({li.description or 'no description'}): {_qty(li.quantity)} × {_usd(li.unit_price)}"
            f" = {_usd(expected)}, but the invoice says {_usd(li.amount)}.{more}",
        )
    skipped = len(lines) - len(checkable)
    if skipped:
        return CheckResult(
            "line_amount_mismatch", Status.PASS,
            f"{len(checkable)} of {len(lines)} lines checked; {skipped} had no quantity or unit price (e.g. a lump sum).",
        )
    return CheckResult("line_amount_mismatch", Status.PASS, "Every line: quantity × unit price = line amount.")


def _check_lines_vs_subtotal(invoice: ExtractedInvoice, line_sum: Decimal | None) -> CheckResult:
    if not invoice.line_items:
        return CheckResult("line_items_subtotal_mismatch", Status.WARNING,
                           "No line items, so they could not be compared with the subtotal.")
    if line_sum is None:
        return CheckResult("line_items_subtotal_mismatch", Status.WARNING,
                           "A line has no amount, so the lines could not be added up.")
    if invoice.subtotal is None:
        return CheckResult("line_items_subtotal_mismatch", Status.PASS,
                           "No subtotal printed; the lines were checked against the amount due instead.")
    if line_sum != invoice.subtotal:
        return CheckResult(
            "line_items_subtotal_mismatch", Status.FAIL,
            f"Line items add up to {_usd(line_sum)}, but the subtotal says {_usd(invoice.subtotal)}"
            f" (difference {_usd(abs(invoice.subtotal - line_sum))}).",
        )
    return CheckResult("line_items_subtotal_mismatch", Status.PASS,
                       f"Line items add up to the subtotal ({_usd(line_sum)}).")


def _check_total(invoice: ExtractedInvoice, line_sum: Decimal | None) -> CheckResult:
    if invoice.total is None:
        return CheckResult("total_mismatch", Status.WARNING,
                           "No amount due, so the total could not be checked.")
    if invoice.subtotal is not None:
        base, base_label = invoice.subtotal, "Subtotal"
    elif line_sum is not None:
        base, base_label = line_sum, "Line items"
    else:
        return CheckResult("total_mismatch", Status.WARNING,
                           "No subtotal or complete line amounts, so the amount due could not be checked.")

    # Charges not printed count as zero. The discount is always subtracted,
    # whichever sign the AI gave it.
    parts = [f"{base_label} {_usd(base)}"]
    expected = base
    for label, value in (("tax", invoice.tax), ("shipping", invoice.shipping)):
        if value is not None:
            expected += value
            parts.append(f"+ {label} {_usd(value)}")
    if invoice.discount is not None:
        expected -= abs(invoice.discount)
        parts.append(f"− discount {_usd(abs(invoice.discount))}")
    sum_text = " ".join(parts)

    if expected != invoice.total:
        return CheckResult(
            "total_mismatch", Status.FAIL,
            f"{sum_text} = {_usd(expected)}, but the amount due says {_usd(invoice.total)}"
            f" (difference {_usd(abs(invoice.total - expected))}).",
        )
    return CheckResult("total_mismatch", Status.PASS, f"{sum_text} = {_usd(expected)}, matching the amount due.")


def check_maths(invoice: ExtractedInvoice) -> list[CheckResult]:
    """Do the printed numbers add up? Three results: line amounts, lines vs subtotal, total."""
    line_sum = _line_sum(invoice)
    return [
        _check_line_amounts(invoice),
        _check_lines_vs_subtotal(invoice, line_sum),
        _check_total(invoice, line_sum),
    ]


# --- Amount due -----------------------------------------------------------------

def check_amount_due(invoice: ExtractedInvoice) -> list[CheckResult]:
    """Is this something we should pay at all? Separate from maths: a credit note adds up fine.

    No result when the total is missing: check_missing_fields already reports that.
    """
    if invoice.total is None:
        return []
    if invoice.total < 0:
        return [CheckResult(
            "amount_due_not_positive", Status.FAIL,
            f"Amount due is negative ({_usd(invoice.total)}); this may be a credit note and must not be paid as an invoice.",
        )]
    if invoice.total == 0:
        return [CheckResult("amount_due_not_positive", Status.WARNING,
                            "Amount due is $0.00; check this is a real invoice.")]
    return [CheckResult("amount_due_not_positive", Status.PASS, f"Amount due is {_usd(invoice.total)}.")]


# --- Bank details ---------------------------------------------------------------

_MASK_CHARS = "*Xx•"


def _digits_and_masks(number: str) -> str:
    """Keep digits and mask characters; drop spaces, dashes and other punctuation."""
    return "".join(c for c in number if c.isdigit() or c in _MASK_CHARS)


def _is_masked(number: str) -> bool:
    return any(c in _MASK_CHARS for c in number)


def routing_checksum_ok(routing: str) -> bool:
    """US ABA check digit: weights 3,7,1 repeated; the weighted sum must end in 0."""
    if len(routing) != 9 or not routing.isdigit():
        return False
    weights = (3, 7, 1) * 3
    return sum(int(d) * w for d, w in zip(routing, weights)) % 10 == 0


def _matches_record(printed: str, record: str) -> bool:
    """Full number: must be equal. Masked number: the visible start and end must match."""
    if not _is_masked(printed):
        return printed == record
    first_mask = min(printed.index(c) for c in _MASK_CHARS if c in printed)
    last_mask = max(printed.rindex(c) for c in _MASK_CHARS if c in printed)
    prefix, suffix = printed[:first_mask], printed[last_mask + 1:]
    return record.startswith(prefix) and record.endswith(suffix)


def _ending(number: str) -> str:
    """Last 4 digits only, so full account numbers never appear on screen."""
    return f"ending {number[-4:]}"


def check_bank_details(invoice: ExtractedInvoice, suppliers: list[Supplier]) -> list[CheckResult]:
    """Routing check digit, and printed bank details against the supplier record.

    The check digit only catches misreads and typos: a fraudster's real account
    has a valid routing number. The comparison with the record catches fraud.
    """
    routing = _digits_and_masks(invoice.bank_routing_number or "") or None
    account = _digits_and_masks(invoice.bank_account_number or "") or None
    results = []

    # 1. Check digit (only possible on a full, unmasked routing number).
    if routing is not None and not _is_masked(routing):
        if len(routing) != 9:
            results.append(CheckResult("routing_number_invalid", Status.FAIL,
                                       f"Routing number {routing} is not 9 digits; it may be misread."))
        elif not routing_checksum_ok(routing):
            results.append(CheckResult("routing_number_invalid", Status.FAIL,
                                       f"Routing number {routing} fails the bank check-digit test; it may be misread or mistyped."))
        else:
            results.append(CheckResult("routing_number_invalid", Status.PASS,
                                       "Routing number passes the bank check-digit test."))

    # 2. Compare with the supplier record.
    if routing is None and account is None:
        results.append(CheckResult("bank_details_changed", Status.PASS,
                                   "No bank details on the invoice; payment would go to the account on file."))
        return results

    record = None
    if invoice.vendor_name and invoice.vendor_name.strip():
        vendor = normalize_vendor_name(invoice.vendor_name)
        record = next((s for s in suppliers if normalize_vendor_name(s.vendor_name) == vendor), None)
    if record is None:
        results.append(CheckResult("supplier_not_on_record", Status.WARNING,
                                   "Supplier not found in the approved-supplier list, so the bank details could not be compared."))
        return results

    differences = []
    if routing is not None and not _matches_record(routing, record.bank_routing_number):
        differences.append(f"routing {routing} (record {record.bank_routing_number})")
    if account is not None and not _matches_record(account, record.bank_account_number):
        differences.append(f"account {_ending(account)} (record {_ending(record.bank_account_number)})")

    if differences:
        results.append(CheckResult(
            "bank_details_changed", Status.FAIL,
            f"Bank details differ from the supplier record: {', '.join(differences)}. "
            "Confirm with the supplier using the contact details on file, not those on this invoice.",
        ))
    elif (routing and _is_masked(routing)) or (account and _is_masked(account)):
        results.append(CheckResult(
            "bank_details_changed", Status.PASS,
            "Bank details are partly hidden on the invoice; the visible digits match the supplier record.",
        ))
    elif routing is None or account is None:
        shown = "routing number" if routing is not None else "account number"
        results.append(CheckResult("bank_details_changed", Status.PASS,
                                   f"Only the {shown} is shown; it matches the supplier record."))
    else:
        results.append(CheckResult("bank_details_changed", Status.PASS,
                                   "Bank details match the supplier record."))
    return results


# --- Dates ----------------------------------------------------------------------

_NUMERIC_DATE = re.compile(r"^\s*(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})\s*$")
_ISO_DATE = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*$")
_WRITTEN_FORMATS = ("%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y")


@dataclass(frozen=True)
class _Reading:
    """Possible meanings of one printed date."""
    us: date | None = None        # month first: 03/04/2026 = March 4
    day_first: date | None = None  # day first:   03/04/2026 = 3 April
    fixed: date | None = None     # only one meaning (ISO, or month written in words)

    @property
    def readable(self) -> bool:
        return any((self.us, self.day_first, self.fixed))


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _read_date(raw: str) -> _Reading:
    if m := _ISO_DATE.match(raw):
        return _Reading(fixed=_safe_date(int(m[1]), int(m[2]), int(m[3])))
    if m := _NUMERIC_DATE.match(raw):
        a, b, year = int(m[1]), int(m[2]), int(m[3])
        year = year + 2000 if year < 100 else year
        us, day_first = _safe_date(year, a, b), _safe_date(year, b, a)
        if us is not None and us == day_first:  # e.g. 05/05/2026
            return _Reading(fixed=us)
        return _Reading(us=us, day_first=day_first)
    # Month written in words: "December 8, 2026", "8 Dec 2026", "Dec 8th 2026"
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", raw.replace(",", " "), flags=re.IGNORECASE)
    text = " ".join(text.split())
    for fmt in _WRITTEN_FORMATS:
        try:
            return _Reading(fixed=datetime.strptime(text, fmt).date())
        except ValueError:
            continue
    return _Reading()


@dataclass(frozen=True)
class ParsedDates:
    invoice_date: date | None
    due_date: date | None


def check_dates(invoice: ExtractedInvoice, today: date | None = None) -> tuple[ParsedDates, list[CheckResult]]:
    """Read the raw dates. US month-first by default; day-first only when the invoice itself shows it.

    Evidence for day-first: a date that is impossible month-first (14/12/2026), or a due
    date that would fall before the invoice date if read month-first. A missing date gives
    no result here (check_missing_fields reports it) and None in ParsedDates.
    """
    today = today or date.today()
    raw = {"invoice": invoice.invoice_date_raw, "due": invoice.due_date_raw}
    raw = {k: v.strip() for k, v in raw.items() if v and v.strip()}
    readings = {k: _read_date(v) for k, v in raw.items()}
    results = []

    for key, reading in list(readings.items()):
        if not reading.readable:
            label = "Invoice date" if key == "invoice" else "Due date"
            results.append(CheckResult("date_unreadable", Status.WARNING,
                                       f"{label} '{raw[key]}' could not be read as a date."))
            del readings[key]

    only_us = [k for k, r in readings.items() if r.us and not r.day_first]
    only_day_first = [k for k, r in readings.items() if r.day_first and not r.us]

    def pick(day_first: bool) -> dict[str, date | None]:
        return {k: r.fixed or (r.day_first if day_first else r.us) for k, r in readings.items()}

    if only_us and only_day_first:
        results.append(CheckResult(
            "date_format_conflict", Status.FAIL,
            f"Dates mix month-first and day-first ({raw[only_us[0]]}, {raw[only_day_first[0]]}), "
            "so none of them can be trusted. Confirm the dates with the supplier.",
        ))
        chosen = {k: r.fixed for k, r in readings.items()}  # only dates with one meaning
    elif only_day_first:
        chosen = pick(day_first=True)
        results.append(CheckResult(
            "date_format_conflict", Status.WARNING,
            f"Dates are written day-first ({raw[only_day_first[0]]} cannot be month-first). "
            f"Read as {_describe(chosen)}; please confirm.",
        ))
    else:
        chosen = pick(day_first=False)
        as_day_first = pick(day_first=True)
        if (not only_us and _due_before(chosen) and not _due_before(as_day_first)):
            chosen = as_day_first
            results.append(CheckResult(
                "date_format_conflict", Status.WARNING,
                "Read month-first, the due date would be before the invoice date, so the dates were read "
                f"day-first: {_describe(chosen)}; please confirm.",
            ))
        elif chosen:
            how = "Dates read as US month-first" if any(not r.fixed for r in readings.values()) else "Dates read"
            results.append(CheckResult("date_format_conflict", Status.PASS, f"{how}: {_describe(chosen)}."))

    parsed = ParsedDates(invoice_date=chosen.get("invoice"), due_date=chosen.get("due"))

    if _due_before(chosen):
        results.append(CheckResult(
            "due_before_invoice", Status.FAIL,
            f"Due date {_us_date(parsed.due_date)} is before the invoice date {_us_date(parsed.invoice_date)}.",
        ))
    if parsed.invoice_date is not None and parsed.invoice_date > today:
        results.append(CheckResult("invoice_date_in_future", Status.WARNING,
                                   f"Invoice date {_us_date(parsed.invoice_date)} is in the future."))
    return parsed, results


def _due_before(dates: dict[str, date | None]) -> bool:
    inv, due = dates.get("invoice"), dates.get("due")
    return inv is not None and due is not None and due < inv


def _describe(dates: dict[str, date | None]) -> str:
    parts = [f"{'invoice' if k == 'invoice' else 'due'} {_us_date(d)}" for k, d in dates.items() if d]
    return ", ".join(parts) or "no usable dates"


# --- All checks together ----------------------------------------------------------

class Overall(str, Enum):
    NO_ISSUES = "no_issues"        # clerk still confirms
    NEEDS_REVIEW = "needs_review"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class Report:
    status: Overall
    results: list[CheckResult]
    dates: ParsedDates


def overall_status(results: list[CheckResult]) -> Overall:
    if any(r.blocks_approval for r in results):
        return Overall.BLOCKED
    if any(r.status != Status.PASS for r in results):
        return Overall.NEEDS_REVIEW
    return Overall.NO_ISSUES


def run_checks(
    invoice: ExtractedInvoice,
    history: list[PaidInvoice],
    suppliers: list[Supplier],
    today: date | None = None,
) -> Report:
    """Every check, in the agreed order. The parsed invoice date feeds the duplicates check."""
    dates, date_results = check_dates(invoice, today)
    results = (
        check_missing_fields(invoice)
        + date_results
        + check_duplicates(invoice, dates.invoice_date, history)
        + check_maths(invoice)
        + check_amount_due(invoice)
        + check_bank_details(invoice, suppliers)
    )
    return Report(status=overall_status(results), results=results, dates=dates)
