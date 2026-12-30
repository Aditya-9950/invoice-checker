"""extract.py tests. No network and no API key: the real SDK talks to a fake HTTP transport,
so these check the request we build and how we handle each kind of answer."""

import base64
import io
import json
from pathlib import Path

import anthropic
import httpx2
import pytest
from PIL import Image
from reportlab.pdfgen import canvas

import extract
from extract import ExtractionError, extract_invoice, file_hash, prepare_content_block
from tests.ground_truth import fields_for

INVOICES_DIR = Path(__file__).parent / "invoices"
CLEAN_PDF = (INVOICES_DIR / "01_clean.pdf").read_bytes()


@pytest.fixture(autouse=True)
def empty_cache():
    extract.clear_cache()
    yield
    extract.clear_cache()


# --- Fake Claude ------------------------------------------------------------------

def _answer_json() -> str:
    """What Claude would return for invoice 01: amounts as plain JSON numbers, as the schema demands."""
    return json.dumps(fields_for("01").model_dump(), default=float)


def _message(stop_reason="end_turn", text=None) -> dict:
    return {
        "id": "msg_test", "type": "message", "role": "assistant", "model": extract.MODEL,
        "content": [{"type": "text", "text": _answer_json() if text is None else text}],
        "stop_reason": stop_reason, "stop_sequence": None,
        "usage": {"input_tokens": 1000, "output_tokens": 500},
    }


class FakeClaude:
    """Answers each request with the next queued (status, body) and records the requests."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def handler(self, request):
        self.requests.append(request)
        status, body = self.answers.pop(0)
        return httpx2.Response(status, json=body)

    def client(self):
        return anthropic.Anthropic(api_key="test-key", max_retries=0,
                                   http_client=httpx2.Client(transport=httpx2.MockTransport(self.handler)))

    def body(self, n=0) -> dict:
        return json.loads(self.requests[n].content)


# --- Preparing files --------------------------------------------------------------

def _pdf_with_pages(n: int) -> bytes:
    out = io.BytesIO()
    c = canvas.Canvas(out)
    for i in range(n):
        c.drawString(72, 720, f"Page {i + 1}")
        c.showPage()
    c.save()
    return out.getvalue()


def _png(width: int, height: int) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(out, format="PNG")
    return out.getvalue()


def _decoded_image(block: dict) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(block["source"]["data"])))


def test_pdf_becomes_a_document_block():
    block = prepare_content_block(CLEAN_PDF)
    assert block["type"] == "document"
    assert block["source"]["media_type"] == "application/pdf"
    assert base64.b64decode(block["source"]["data"]) == CLEAN_PDF


@pytest.mark.parametrize("pages", [1, 5])
def test_pdf_up_to_5_pages_is_accepted(pages):
    assert prepare_content_block(_pdf_with_pages(pages))["type"] == "document"


def test_pdf_over_5_pages_is_refused_before_any_ai_call():
    fake = FakeClaude()  # no answers queued: any request would fail the test
    with pytest.raises(ExtractionError, match="6 pages; the limit is 5"):
        extract_invoice(_pdf_with_pages(6), fake.client())
    assert fake.requests == []


def test_damaged_pdf_gets_a_clear_message():
    with pytest.raises(ExtractionError, match="could not be opened"):
        prepare_content_block(b"%PDF-1.4 this is not really a pdf")


def test_renamed_text_file_is_refused():
    with pytest.raises(ExtractionError, match="isn't a PDF or an image"):
        prepare_content_block(b"just some text pretending to be an invoice")


def test_large_image_is_shrunk_to_2576_long_edge():
    img = _decoded_image(prepare_content_block(_png(5000, 3000)))
    assert img.format == "JPEG"
    assert img.size == (2576, 1546)


def test_small_image_is_not_enlarged():
    assert _decoded_image(prepare_content_block(_png(800, 600))).size == (800, 600)


def test_phone_photo_is_turned_upright():
    # A photo stored sideways with EXIF orientation 6 ("rotate 90° clockwise to view").
    img = Image.new("RGB", (400, 300), "white")
    exif = img.getexif()
    exif[0x0112] = 6
    out = io.BytesIO()
    img.save(out, format="JPEG", exif=exif.tobytes())
    assert _decoded_image(prepare_content_block(out.getvalue())).size == (300, 400)


def test_same_bytes_same_hash():
    assert file_hash(CLEAN_PDF) == file_hash(bytes(CLEAN_PDF))
    assert file_hash(CLEAN_PDF) != file_hash(CLEAN_PDF + b" ")


# --- Calling Claude -----------------------------------------------------------------

def test_successful_read_matches_ground_truth():
    fake = FakeClaude((200, _message()))
    result = extract_invoice(CLEAN_PDF, fake.client())
    assert result.invoice == fields_for("01")
    assert not result.from_cache


def test_request_uses_our_model_schema_and_settings():
    fake = FakeClaude((200, _message()))
    extract_invoice(CLEAN_PDF, fake.client())
    body = fake.body()
    assert body["model"] == "claude-opus-5-6"
    assert body["fallbacks"] == "default"
    assert body["output_config"]["effort"] == "medium"
    schema = body["output_config"]["format"]["schema"]
    assert schema["properties"]["total"]["type"] == ["number", "null"]
    assert len(schema["required"]) == 19  # every field required, null allowed
    assert body["messages"][0]["content"][0]["type"] == "document"
    assert "server-side-fallback-2026-07-01" in fake.requests[0].headers["anthropic-beta"]


def test_same_file_twice_is_only_paid_for_once():
    fake = FakeClaude((200, _message()))
    first = extract_invoice(CLEAN_PDF, fake.client())
    second = extract_invoice(CLEAN_PDF, fake.client())
    assert len(fake.requests) == 1
    assert second.from_cache and second.invoice == first.invoice


def test_schema_failure_is_retried_once():
    fake = FakeClaude((200, _message("schema_enforcement_failed", text="")), (200, _message()))
    assert extract_invoice(CLEAN_PDF, fake.client()).invoice == fields_for("01")
    assert len(fake.requests) == 2


def test_schema_failure_twice_gives_up():
    bad = (200, _message("schema_enforcement_failed", text=""))
    with pytest.raises(ExtractionError, match="usable reading"):
        extract_invoice(CLEAN_PDF, FakeClaude(bad, bad).client())


@pytest.mark.parametrize("stop_reason, message", [
    ("refusal", "declined"),
    ("max_tokens", "too long"),
])
def test_unusable_stop_reasons(stop_reason, message):
    with pytest.raises(ExtractionError, match=message):
        extract_invoice(CLEAN_PDF, FakeClaude((200, _message(stop_reason, text="{}"))).client())


def test_failures_are_not_cached():
    fake = FakeClaude((200, _message("refusal", text="{}")), (200, _message()))
    with pytest.raises(ExtractionError):
        extract_invoice(CLEAN_PDF, fake.client())
    assert extract_invoice(CLEAN_PDF, fake.client()).invoice == fields_for("01")


def test_cut_off_json_gives_a_clear_message():
    with pytest.raises(ExtractionError, match="incomplete"):
        extract_invoice(CLEAN_PDF, FakeClaude((200, _message(text='{"vendor_name": "Quill'))).client())


@pytest.mark.parametrize("status, message", [
    (401, "rejected the API key"),
    (429, "busy"),
    (500, "had a problem"),
])
def test_api_errors_become_clerk_messages(status, message):
    error = {"type": "error", "error": {"type": "api_error", "message": "x"}}
    with pytest.raises(ExtractionError, match=message):
        extract_invoice(CLEAN_PDF, FakeClaude((status, error)).client())


def test_no_credit_left_gets_its_own_message():
    error = {"type": "error", "error": {"type": "invalid_request_error",
                                        "message": "Your credit balance is too low to access the Anthropic API."}}
    with pytest.raises(ExtractionError, match="no credit left.*DEMO_MODE"):
        extract_invoice(CLEAN_PDF, FakeClaude((400, error)).client())
