"""Messy uploads (made by scripts/make_messy_invoices.py): what the clerk sees before any AI call.

Run in live mode and in demo mode. The AI call is replaced with a stub that records it,
so nothing is ever sent anywhere. What the AI would read from the photo is NOT tested here.
"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import extract

ROOT = Path(__file__).parent.parent
MESSY = Path(__file__).parent / "messy"

REFUSED = {
    "six_pages.pdf": "This PDF has 6 pages; the limit is 5. Please upload only the invoice pages.",
    "broken.pdf": "This PDF could not be opened. It may be damaged; try downloading it again.",
    "notes_renamed.pdf": "This file isn't a PDF or an image the tool can read.",
    "password_protected.pdf": "This PDF is password-protected. Please upload an unprotected copy.",
}
PHOTO = "01_phone_photo_sideways_blurry.jpg"


@pytest.fixture
def ai_calls(monkeypatch):
    calls = []

    def stub(block, client):
        calls.append(block)
        raise extract.ExtractionError("stub: the AI would be called here")
    monkeypatch.setattr(extract, "_call_claude", stub)
    extract.clear_cache()
    yield calls
    extract.clear_cache()


def run_upload(name: str, demo: bool) -> AppTest:
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.secrets["ANTHROPIC_API_KEY"] = "" if demo else "test-key"
    at.secrets["DEMO_MODE"] = ""
    at.run()
    mime = "image/jpeg" if name.endswith(".jpg") else "application/pdf"
    at.file_uploader[0].upload(name, (MESSY / name).read_bytes(), mime)
    return at.run()


@pytest.mark.parametrize("demo", [False, True], ids=["live", "demo"])
@pytest.mark.parametrize("name", sorted(REFUSED))
def test_bad_files_are_refused_with_a_plain_reason_and_no_ai_call(ai_calls, name, demo):
    at = run_upload(name, demo)
    assert not at.exception
    assert REFUSED[name] in [e.value for e in at.error]
    assert ai_calls == []
    assert not any(w.value.startswith("**Needs") for w in at.warning)  # no checks ran on it


def test_photo_passes_the_file_checks_and_is_shrunk_before_the_ai_call(ai_calls):
    run_upload(PHOTO, demo=False)
    assert len(ai_calls) == 1
    block = ai_calls[0]
    assert block["type"] == "image" and block["source"]["media_type"] == "image/jpeg"


def test_photo_in_demo_mode_says_the_file_is_fine_but_needs_a_key(ai_calls):
    at = run_upload(PHOTO, demo=True)
    assert ai_calls == []
    assert "The file itself is fine" in at.warning[0].value


def test_photo_is_shrunk_to_the_long_edge_limit():
    import base64, io
    from PIL import Image
    block = extract.prepare_content_block((MESSY / PHOTO).read_bytes())
    image = Image.open(io.BytesIO(base64.b64decode(block["source"]["data"])))
    assert max(image.size) == extract.MAX_IMAGE_EDGE  # 4032x3024 in, 2576x1932 out
