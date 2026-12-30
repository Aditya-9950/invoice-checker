"""Invoice checker: a clerk uploads an invoice, the AI reads it, plain code checks it.

With no API key (or DEMO_MODE = true in the secrets) it runs in demo mode: the 7 test
invoices with saved readings, so the checks can be tried without paying for AI calls.

The page never approves anything. It says what is safe to approve and what needs
a human look, with one plain line per check, next to the original document.
"""

from datetime import date
from decimal import Decimal

import anthropic
import streamlit as st

import approvals
import corrections
import demo
import extract
from checks import REQUIRED_FIELDS, CheckResult, Overall, Status, run_checks
from history import load_paid_invoices
from models import ExtractedInvoice
from suppliers import load_suppliers

st.set_page_config(page_title="Invoice checker", page_icon=":material/receipt_long:", layout="wide")

CHECK_LABELS = {
    **{f"missing_{field.removesuffix('_raw')}": label for field, (label, _) in REQUIRED_FIELDS.items()},
    "date_format_conflict": "Date format",
    "date_unreadable": "Unreadable date",
    "due_before_invoice": "Due date",
    "invoice_date_in_future": "Invoice date",
    "exact_duplicate": "Exact duplicate",
    "possible_duplicate": "Possible duplicate",
    "line_amount_mismatch": "Line amounts",
    "line_items_subtotal_mismatch": "Lines vs subtotal",
    "total_mismatch": "Total",
    "amount_due_not_positive": "Amount due",
    "routing_number_invalid": "Routing number",
    "bank_details_changed": "Bank details",
    "supplier_not_on_record": "Supplier record",
}


MONEY_FIELDS = {field for field, _, kind in corrections.EDITABLE_FIELDS if kind == "money"}


def api_key() -> str | None:
    # st.secrets raises if no secrets file exists at all (e.g. a fresh local clone).
    try:
        return st.secrets.get("ANTHROPIC_API_KEY") or None
    except FileNotFoundError:
        return None


@st.cache_resource
def get_client(key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=key)


def usd(amount: Decimal | None) -> str:
    if amount is None:
        return "Not found"
    sign = "-" if amount < 0 else ""
    return f"{sign}${abs(amount):,.2f}"


def text(value: str | None) -> str:
    return value if value and value.strip() else "Not found"


def masked(account: str | None) -> str:
    """Show only the last 4 digits of an account number, as the checks do."""
    if not account:
        return "Not found"
    digits = [c for c in account if c.isdigit()]
    return "••••" + "".join(digits[-4:]) if len(digits) >= 4 else account


def show_status(status: Overall, results: list[CheckResult]) -> None:
    problems = [r for r in results if r.status != Status.PASS]
    if status == Overall.BLOCKED:
        blocking = next(r for r in results if r.blocks_approval)
        st.error(f"**Blocked: do not approve.** {blocking.reason}", icon=":material/block:")
    elif status == Overall.NEEDS_REVIEW:
        n = len(problems)
        st.warning(f"**Needs a human look:** {n} issue{'s' if n != 1 else ''} listed below.",
                   icon=":material/visibility:")
    else:
        st.success("**No issues found.** Compare the fields with the document, then approve as usual.",
                   icon=":material/check_circle:")


def show_document(data: bytes, filename: str) -> None:
    st.subheader("Document")
    if data.startswith(b"%PDF"):
        st.pdf(data, height=900, alt="The uploaded invoice")
        # The viewer shows pages at a fixed size; on narrow screens part of the page is off to the side.
        st.caption("On a narrow screen, scroll sideways inside the document to see all of it.")
    else:
        st.image(data, caption=filename, width="stretch")


def show_matches(result: CheckResult, invoice: ExtractedInvoice, invoice_date) -> None:
    """The earlier paid invoice(s) next to this one, so the clerk can compare."""
    rows = [{"": "This invoice", "Invoice #": text(invoice.invoice_number),
             "Invoice date": f"{invoice_date:%m/%d/%Y}" if invoice_date else text(invoice.invoice_date_raw),
             "Amount": usd(invoice.total), "Paid on": "Not paid"}]
    rows += [{"": f"Already {m.recorded_as}", "Invoice #": m.invoice_number,
              "Invoice date": f"{m.invoice_date:%m/%d/%Y}", "Amount": usd(m.total),
              "Paid on": (f"Approved {m.paid_date:%m/%d/%Y} (this session)" if m.approved_in_session
                          else f"{m.paid_date:%m/%d/%Y}")} for m in result.matches]
    st.dataframe(rows, hide_index=True, width="stretch")


def show_checks(results: list[CheckResult], invoice: ExtractedInvoice, invoice_date) -> None:
    st.subheader("Checks")
    order = {Status.FAIL: 0, Status.WARNING: 1}
    problems = sorted((r for r in results if r.status != Status.PASS), key=lambda r: order[r.status])
    for r in problems:
        label = CHECK_LABELS.get(r.check_id, r.check_id)
        if r.status == Status.FAIL:
            st.error(f"**{label}:** {r.reason}", icon=":material/error:")
        else:
            st.warning(f"**{label}:** {r.reason}", icon=":material/warning:")
        if r.matches:
            show_matches(r, invoice, invoice_date)

    passed = [r for r in results if r.status == Status.PASS]
    with st.expander(f"Passed checks ({len(passed)})", expanded=not problems):
        for r in passed:
            st.markdown(f":material/check: **{CHECK_LABELS.get(r.check_id, r.check_id)}:** {r.reason}")


def show_fields(invoice: ExtractedInvoice, dates, corrected: bool = False) -> None:
    st.subheader("Fields, with your corrections" if corrected else "What the AI read")
    if invoice.unreadable:
        st.info("The AI could not read: " + "; ".join(invoice.unreadable), icon=":material/blur_on:")

    def read_as(d) -> str:
        return f"read as {d:%m/%d/%Y}" if d else "not used"

    rows = [
        ("Supplier", text(invoice.vendor_name)),
        ("Supplier address", text(invoice.vendor_address)),
        ("Supplier tax ID (EIN)", text(invoice.vendor_tax_id)),
        ("Billed to", text(invoice.bill_to_name)),
        ("Invoice number", text(invoice.invoice_number)),
        ("PO number", text(invoice.po_number)),
        ("Invoice date", f"{text(invoice.invoice_date_raw)} ({read_as(dates.invoice_date)})"
         if invoice.invoice_date_raw else "Not found"),
        ("Due date", f"{text(invoice.due_date_raw)} ({read_as(dates.due_date)})"
         if invoice.due_date_raw else "Not found"),
        ("Payment terms", text(invoice.payment_terms)),
        ("Currency", text(invoice.currency)),
        ("Subtotal", usd(invoice.subtotal)),
        ("Discount", usd(invoice.discount) if invoice.discount is not None else "None printed"),
        ("Shipping", usd(invoice.shipping) if invoice.shipping is not None else "None printed"),
        ("Sales tax", usd(invoice.tax) if invoice.tax is not None else "None printed"),
        ("Amount due", usd(invoice.total)),
        ("Bank routing number", text(invoice.bank_routing_number)),
        ("Bank account number", masked(invoice.bank_account_number)),
    ]
    st.dataframe([{"Field": k, "Value": v} for k, v in rows], hide_index=True, width="stretch")

    st.markdown("**Line items**")
    if invoice.line_items:
        st.dataframe(
            [{"Description": text(li.description),
              "Qty": f"{li.quantity.normalize():f}" if li.quantity is not None else "Not found",
              "Unit price": usd(li.unit_price), "Amount": usd(li.amount)} for li in invoice.line_items],
            hide_index=True, width="stretch",
        )
    else:
        st.caption("No line items found.")


def show_corrections(changes: list[corrections.Correction], cleared: list[CheckResult]) -> None:
    """Say what the clerk changed, and which problems their changes made go away."""
    def shown(field, value):
        return usd(value) if isinstance(value, Decimal) or field in MONEY_FIELDS else text(value)

    lines = "; ".join(f"{corrections.LABELS[c.field]}: {shown(c.field, c.ai_value)} → "
                      f"{shown(c.field, c.new_value)}" for c in changes)
    st.info(f"**Checks re-run with your corrections.** {lines}", icon=":material/edit_note:")
    if cleared:
        items = "\n".join(f"- **{CHECK_LABELS.get(r.check_id, r.check_id)}:** {r.reason}" for r in cleared)
        st.warning("**Cleared by your corrections.** On the AI's reading these were problems. "
                   "Confirm against the document that your correction is right:\n" + items,
                   icon=":material/rule:")


def show_correction_form(current: ExtractedInvoice, file_key: str, corrected: bool) -> None:
    """A form with the editable fields, filled with the current values."""
    with st.expander("Correct a misread field", expanded=corrected, icon=":material/edit:"):
        st.caption("Change only what the AI misread, as printed on the document. "
                   "The checks run again on your values; the AI's reading is kept for comparison.")
        with st.form(f"correct_{file_key}", border=False):
            widget = {field: f"fix_{file_key}_{field}" for field, _, _ in corrections.EDITABLE_FIELDS}
            for field, label, _ in corrections.EDITABLE_FIELDS:
                st.text_input(label, value=corrections.as_typed(getattr(current, field)), key=widget[field])
            submitted = st.form_submit_button("Re-run checks with these values", type="primary")
        if submitted:
            typed = {field: st.session_state[key] for field, key in widget.items()}
            _, _, errors = corrections.apply_corrections(st.session_state["ai_readings"][file_key], typed)
            if errors:
                for field, message in errors.items():
                    st.error(f"**{corrections.LABELS[field]}:** {message}", icon=":material/error:")
            else:
                st.session_state["corrections"][file_key] = typed
                st.rerun()
        if corrected and st.button("Undo my corrections", icon=":material/undo:"):
            del st.session_state["corrections"][file_key]
            for key in widget.values():
                st.session_state.pop(key, None)
            st.rerun()


def show_decision(invoice: ExtractedInvoice, report, file_key: str, cleared_count: int) -> None:
    """The clerk's decision. Off when a check blocks approval or the approval can't be recorded."""
    st.subheader("Decision")
    blockers = approvals.approval_blockers(invoice, report)
    if blockers:
        st.markdown("**Mark as approved is off:**\n" + "\n".join(f"- {b}" for b in blockers))
    confirmed = True
    if not blockers and approvals.needs_acknowledgement(report, cleared_count):
        confirmed = st.checkbox("I checked the issues above against the document.",
                                key=f"ack_{file_key}")
    if st.button("Mark as approved", type="primary", icon=":material/task_alt:",
                 disabled=bool(blockers) or not confirmed, key=f"approve_{file_key}"):
        st.session_state["approved"][file_key] = approvals.to_history(invoice, report.dates.invoice_date, date.today())
        st.rerun()
    st.caption("Approving adds this invoice to the history for this browser session, "
               "so a second copy is blocked as a duplicate.")


def show_approved_banner(record, file_key: str) -> None:
    st.success(f"**Approved by you on {record.paid_date:%m/%d/%Y}.** {record.vendor_name} invoice "
               f"{record.invoice_number} for {usd(record.total)} is now in this session's history: "
               "any copy of it will be blocked as a duplicate.", icon=":material/task_alt:")
    if st.button("Undo approval", icon=":material/undo:", key=f"unapprove_{file_key}"):
        del st.session_state["approved"][file_key]
        st.rerun()


def show_approved_list(approved: dict) -> None:
    with st.sidebar:
        st.subheader(f"Approved this session ({len(approved)})")
        if not approved:
            st.caption("Nothing approved yet.")
            return
        st.dataframe([{"Supplier": r.vendor_name, "Invoice #": r.invoice_number, "Amount": usd(r.total)}
                      for r in approved.values()], hide_index=True, width="stretch")
        st.caption("Kept only in this browser session. Refreshing the page clears it.")


# --- Page ---------------------------------------------------------------------------

DEMO_BANNER = "Demo mode: the AI reading step is replaced with saved readings. The checks are real."


def demo_forced() -> bool:
    """DEMO_MODE = true in the secrets keeps demo mode on even when a key is set (e.g. a key with no credit)."""
    try:
        return str(st.secrets.get("DEMO_MODE", "")).strip().lower() in {"1", "true", "yes"}
    except FileNotFoundError:
        return False


def read_demo(uploaded) -> tuple[bytes, str, ExtractedInvoice] | None:
    """Demo mode: a test invoice chosen from the list, or uploaded by hand. Never calls the AI."""
    st.info(f"**{DEMO_BANNER}**", icon=":material/science:")
    st.caption("The saved readings are the hand-checked correct values for each test invoice, "
               "so demo mode shows what the checks do, not how accurately the AI reads.")
    if uploaded is not None:
        match = demo.find_by_bytes(uploaded.getvalue())
        if match is None:
            # The file checks run before any AI call and cost nothing, so run them here too:
            # a locked or 6-page PDF should say so, not just "needs an API key".
            try:
                extract.prepare_content_block(uploaded.getvalue())
            except extract.ExtractionError as exc:
                st.error(str(exc), icon=":material/error:")
            else:
                st.warning("Live reading needs an API key with credit. The file itself is fine and "
                           "would be sent to the AI. In demo mode, choose one of the test invoices "
                           "below, or upload one of the files from tests/invoices.",
                           icon=":material/key_off:")
        else:
            return match.data, match.filename, match.reading

    by_label = {d.label: d for d in demo.demo_invoices()}
    choice = st.selectbox("Try a test invoice", list(by_label), index=None,
                          placeholder="Choose a test invoice")
    if choice is None:
        return None
    chosen = by_label[choice]
    return chosen.data, chosen.filename, chosen.reading


def read_live(uploaded, key: str) -> tuple[bytes, str, ExtractedInvoice] | None:
    """Live mode: the real AI reading, exactly as before."""
    if uploaded is None:
        st.info("Upload an invoice to see what the AI read and which checks it passes.", icon=":material/upload:")
        return None
    data = uploaded.getvalue()
    try:
        with st.spinner("Reading the invoice…"):
            extraction = extract.extract_invoice(data, get_client(key))
    except extract.ExtractionError as exc:
        st.error(str(exc), icon=":material/error:")
        return None
    if extraction.from_cache:
        st.caption("This file was read before, so the earlier reading was reused (no new AI call).")
    return data, uploaded.name, extraction.invoice


st.title("Invoice checker")
st.caption("The AI reads the invoice. Plain code checks it. You decide.")

key = api_key()
demo_mode = key is None or demo_forced()

uploaded = st.file_uploader("Upload a supplier invoice", type=["pdf", "png", "jpg", "jpeg"],
                            help="A PDF of up to 5 pages, or a photo or scan. 10 MB maximum.")
reading = read_demo(uploaded) if demo_mode else read_live(uploaded, key)
if reading is None:
    st.stop()
data, filename, ai_reading = reading
file_key = extract.file_hash(data)[:16]

# Corrections are kept per file for this browser session, on top of the AI's reading.
st.session_state.setdefault("ai_readings", {})[file_key] = ai_reading
saved = st.session_state.setdefault("corrections", {}).get(file_key)
invoice, changes, _ = corrections.apply_corrections(ai_reading, saved) if saved else (ai_reading, [], {})

# Approvals made in this session join the paid history. This file's own approval is left out,
# so its page shows the checks as they were when it was approved, not "duplicate of itself".
approved = st.session_state.setdefault("approved", {})
this_approval = approved.get(file_key)
history = load_paid_invoices() + [r for key, r in approved.items() if key != file_key]
suppliers = load_suppliers()
report = run_checks(invoice, history, suppliers)

show_approved_list(approved)
if this_approval:
    show_approved_banner(this_approval, file_key)
else:
    show_status(report.status, report.results)
cleared = []
if changes:
    ai_report = run_checks(ai_reading, history, suppliers)
    cleared = corrections.cleared_by_corrections(ai_report.results, report.results)
    show_corrections(changes, cleared)
left, right = st.columns([3, 2], gap="medium")  # the document needs the room more than the tables
with left:
    show_document(data, filename)
with right:
    show_checks(report.results, invoice, report.dates.invoice_date)
    show_fields(invoice, report.dates, corrected=bool(changes))
    if not this_approval:  # an approved invoice is settled: undo the approval to change it
        show_correction_form(invoice, file_key, corrected=bool(changes))
        show_decision(invoice, report, file_key, len(cleared))
