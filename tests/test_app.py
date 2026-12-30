"""The page, run headless with Streamlit's AppTest. The AI call is replaced by the
ground-truth reading, so this tests what the clerk sees, not the model."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import extract
from tests.ground_truth import INVOICES, fields_for

APP = str(Path(__file__).parent.parent / "app.py")
INVOICES_DIR = Path(__file__).parent / "invoices"


@pytest.fixture(autouse=True)
def fresh_cache():
    extract.clear_cache()
    yield
    extract.clear_cache()


@pytest.fixture
def ai_reads(monkeypatch):
    """Make the AI 'read' a given ground-truth invoice; counts the calls."""
    calls = []

    def use(invoice_id):
        def fake_call(block, client):
            calls.append(invoice_id)
            return fields_for(invoice_id)
        monkeypatch.setattr(extract, "_call_claude", fake_call)
        return calls
    return use


def page(with_key=True, demo_flag=None) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60)
    # Always set the secret: AppTest would otherwise read a real key from .streamlit/secrets.toml.
    # No real call is made either way: the tests that upload replace extract._call_claude.
    at.secrets["ANTHROPIC_API_KEY"] = "test-key" if with_key else ""
    at.secrets["DEMO_MODE"] = demo_flag or ""
    return at.run()


def upload(at: AppTest, invoice_id: str) -> AppTest:
    name = INVOICES[invoice_id]["file"]
    at.file_uploader[0].upload(name, (INVOICES_DIR / name).read_bytes(), "application/pdf")
    return at.run()


def texts(elements) -> list[str]:
    return [e.value for e in elements]


# --- Demo mode --------------------------------------------------------------------

DEMO_BANNER = "Demo mode: the AI reading step is replaced with saved readings. The checks are real."


@pytest.fixture
def no_ai_calls(monkeypatch):
    def fail(block, client):
        raise AssertionError("demo mode must never call the AI")
    monkeypatch.setattr(extract, "_call_claude", fail)


def test_no_api_key_starts_demo_mode(no_ai_calls):
    at = page(with_key=False)
    assert not at.exception
    assert DEMO_BANNER in texts(at.info)[0]
    assert at.selectbox[0].label == "Try a test invoice"
    assert len(at.selectbox[0].options) == 7


def test_demo_flag_forces_demo_mode_even_with_a_key(no_ai_calls):
    at = page(with_key=True, demo_flag="true")
    assert DEMO_BANNER in texts(at.info)[0]


def test_demo_test_invoice_runs_the_real_checks(no_ai_calls):
    at = page(with_key=False)
    at.selectbox[0].select("03 · Exact duplicate").run()
    assert not at.exception
    assert texts(at.error)[0].startswith("**Blocked: do not approve.**")
    assert list(at.dataframe[0].value["Invoice #"]) == ["INV0042", "INV-0042"]


@pytest.mark.parametrize("invoice_id", [i for i in sorted(INVOICES) if i != "08"])
def test_every_demo_invoice_gets_its_expected_banner(no_ai_calls, invoice_id):
    at = page(with_key=False)
    label = next(o for o in at.selectbox[0].options if o.startswith(invoice_id))
    at.selectbox[0].select(label).run()
    status = INVOICES[invoice_id]["expected"]["status"]
    banner = {"blocked": at.error, "needs_review": at.warning, "no_issues": at.success}[status]
    prefix = {"blocked": "**Blocked", "needs_review": "**Needs a human look", "no_issues": "**No issues found"}[status]
    assert texts(banner)[0].startswith(prefix)


def test_demo_upload_of_a_test_file_uses_its_saved_reading(no_ai_calls):
    at = upload(page(with_key=False), "02")
    assert not at.exception
    assert any("Line items add up to $2,560.00" in t for t in texts(at.error))


def test_demo_upload_of_a_new_file_explains_live_reading_needs_a_key(no_ai_calls):
    at = page(with_key=False)
    photo = (Path(__file__).parent / "messy" / "01_phone_photo_sideways_blurry.jpg").read_bytes()
    at.file_uploader[0].upload("photo.jpg", photo, "image/jpeg")
    at.run()
    assert not at.exception
    assert "Live reading needs an API key with credit. The file itself is fine" in texts(at.warning)[0]


# --- Live mode ----------------------------------------------------------------------


def test_before_upload_shows_instructions():
    at = page()
    assert not at.exception
    assert "Upload an invoice" in texts(at.info)[0]


def test_clean_invoice_shows_no_issues(ai_reads):
    ai_reads("01")
    at = upload(page(), "01")
    assert not at.exception
    assert texts(at.success)[0].startswith("**No issues found.**")
    assert not at.error and not at.warning
    assert at.expander[0].label.startswith("Passed checks (")


def test_bad_maths_needs_review_with_reason(ai_reads):
    ai_reads("02")
    at = upload(page(), "02")
    assert texts(at.warning)[0].startswith("**Needs a human look:** 1 issue")
    assert any("Line items add up to $2,560.00, but the subtotal says $2,650.00" in t for t in texts(at.error))


def test_exact_duplicate_is_blocked_and_shows_the_paid_invoice(ai_reads):
    ai_reads("03")
    at = upload(page(), "03")
    banner = texts(at.error)[0]
    assert banner.startswith("**Blocked: do not approve.**") and "INV-0042" in banner
    comparison = at.dataframe[0].value
    assert list(comparison["Invoice #"]) == ["INV0042", "INV-0042"]
    assert list(comparison["Paid on"]) == ["Not paid", "12/04/2026"]


def test_changed_bank_details_shown_without_full_account_number(ai_reads):
    ai_reads("05")
    at = upload(page(), "05")
    assert any("Bank details differ from the supplier record" in t for t in texts(at.error))
    fields = at.dataframe[0].value
    account = fields.loc[fields["Field"] == "Bank account number", "Value"].item()
    assert account == "••••5530"


def test_day_first_dates_are_shown_as_read(ai_reads):
    ai_reads("07")
    at = upload(page(), "07")
    fields = at.dataframe[0].value
    assert fields.loc[fields["Field"] == "Invoice date", "Value"].item() == "14/12/2026 (read as 12/14/2026)"
    assert any("written day-first" in t for t in texts(at.warning))


def test_refused_file_shows_message_and_no_ai_call(ai_reads, tmp_path):
    calls = ai_reads("01")
    at = page()
    at.file_uploader[0].upload("notes.pdf", b"not really a pdf", "application/pdf")
    at.run()
    assert not at.exception
    assert "isn't a PDF or an image" in texts(at.error)[0]
    assert calls == []


def test_same_file_again_reuses_the_reading(ai_reads):
    calls = ai_reads("01")
    upload(page(), "01")
    at = upload(page(), "01")
    assert calls == ["01"]
    assert any("no new AI call" in c.value for c in at.caption)


@pytest.mark.parametrize("invoice_id", [i for i in sorted(INVOICES) if i != "08"])
def test_every_test_invoice_renders_with_expected_banner(ai_reads, invoice_id):
    ai_reads(invoice_id)
    at = upload(page(), invoice_id)
    assert not at.exception
    status = INVOICES[invoice_id]["expected"]["status"]
    if status == "blocked":
        assert texts(at.error)[0].startswith("**Blocked")
    elif status == "needs_review":
        assert texts(at.warning)[0].startswith("**Needs a human look")
    else:
        assert texts(at.success)[0].startswith("**No issues found")


# --- Clerk corrections (run in demo mode: no AI involved) ---------------------------

def demo_page_with(invoice_id: str) -> AppTest:
    at = page(with_key=False)
    label = next(o for o in at.selectbox[0].options if o.startswith(invoice_id))
    return at.selectbox[0].select(label).run()


def correct(at: AppTest, **typed) -> AppTest:
    for field, value in typed.items():
        next(t for t in at.text_input if t.key.endswith(f"_{field}")).input(value)
    next(b for b in at.button if b.label == "Re-run checks with these values").click()
    return at.run()


def test_correction_form_is_filled_with_the_ai_reading(no_ai_calls):
    at = demo_page_with("02")
    subtotal = next(t for t in at.text_input if t.key.endswith("_subtotal"))
    assert subtotal.value == "2650.00"


def test_correcting_a_misread_amount_reruns_the_checks(no_ai_calls):
    at = correct(demo_page_with("02"), subtotal="2,560.00", total="2560.00")
    assert not at.exception
    assert texts(at.success)[0].startswith("**No issues found.**")
    info = next(t for t in texts(at.info) if "Checks re-run with your corrections" in t)
    assert "Subtotal: $2,650.00 → $2,560.00" in info
    cleared = next(t for t in texts(at.warning) if "Cleared by your corrections" in t)
    assert "Lines vs subtotal" in cleared


def test_editing_past_a_duplicate_block_is_shown_not_hidden(no_ai_calls):
    at = correct(demo_page_with("03"), invoice_number="INV0043")
    assert not any(t.startswith("**Blocked") for t in texts(at.error))
    cleared = next(t for t in texts(at.warning) if "Cleared by your corrections" in t)
    assert "Exact duplicate" in cleared and "INV-0042" in cleared


def test_a_bad_amount_is_refused_and_nothing_changes(no_ai_calls):
    at = correct(demo_page_with("02"), total="lots")
    assert any("is not an amount" in t for t in texts(at.error))
    assert texts(at.warning)[0].startswith("**Needs a human look")
    assert not any("Checks re-run" in t for t in texts(at.info))


def test_undo_goes_back_to_the_ai_reading(no_ai_calls):
    at = correct(demo_page_with("02"), subtotal="2560.00", total="2560.00")
    next(b for b in at.button if b.label == "Undo my corrections").click()
    at.run()
    assert texts(at.warning)[0].startswith("**Needs a human look")
    assert next(t for t in at.text_input if t.key.endswith("_subtotal")).value == "2650.00"


# --- Mark as approved ---------------------------------------------------------------

def approve_button(at: AppTest):
    return next(b for b in at.button if b.label == "Mark as approved")


def test_clean_invoice_can_be_approved_and_shows_in_the_sidebar(no_ai_calls):
    at = demo_page_with("01")
    assert not approve_button(at).disabled
    approve_button(at).click()
    at.run()
    assert not at.exception
    assert texts(at.success)[0].startswith("**Approved by you on")
    assert at.sidebar.subheader[0].value == "Approved this session (1)"
    assert not any(b.label == "Mark as approved" for b in at.button)  # settled: no second approval


def test_blocked_invoice_cannot_be_approved(no_ai_calls):
    at = demo_page_with("03")
    assert approve_button(at).disabled
    assert any("Mark as approved is off" in m.value for m in at.markdown)


def test_issues_need_the_confirmation_box_first(no_ai_calls):
    at = demo_page_with("02")
    assert approve_button(at).disabled
    at.checkbox[0].check().run()
    assert not approve_button(at).disabled


def test_a_resent_copy_of_an_approved_invoice_is_blocked(ai_reads):
    ai_reads("01")
    at = upload(page(), "01")
    approve_button(at).click()
    at.run()
    # The supplier sends the same invoice again as a new file (different bytes, same reading).
    resent = (INVOICES_DIR / INVOICES["01"]["file"]).read_bytes() + b"\n% resent"
    at.file_uploader[0].upload("resent.pdf", resent, "application/pdf")
    at.run()
    assert not at.exception
    banner = texts(at.error)[0]
    assert banner.startswith("**Blocked: do not approve.**") and "already approved on" in banner
    comparison = at.dataframe[0].value
    assert list(comparison[""]) == ["This invoice", "Already approved"]
    assert approve_button(at).disabled


def test_undo_approval_brings_the_decision_back(no_ai_calls):
    at = demo_page_with("01")
    approve_button(at).click()
    at.run()
    next(b for b in at.button if b.label == "Undo approval").click()
    at.run()
    assert at.sidebar.subheader[0].value == "Approved this session (0)"
    assert not approve_button(at).disabled
