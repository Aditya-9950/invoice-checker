"""The only place the AI is used: read an uploaded invoice into an ExtractedInvoice.

The AI reads; checks.py decides. Nothing here judges whether an invoice is safe.

Safeguards:
- PDFs over MAX_PDF_PAGES are refused before any AI call (cost grows with pages).
- Images are shrunk to MAX_IMAGE_EDGE px on the long edge (Claude would shrink
  them to this anyway) and turned upright from the phone's EXIF orientation.
- Files are opened with pypdf / Pillow first, so a renamed or corrupt file gets
  a clear message, not a stack trace.
- Successful results are cached by a SHA-256 hash of the file, so the same file
  is never paid for twice.
"""

import base64
import hashlib
import io
from collections import OrderedDict
from dataclasses import dataclass

import anthropic
import pydantic
from PIL import Image, ImageOps
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from models import ExtractedInvoice

MODEL = "claude-opus-5-6"
MAX_PDF_PAGES = 5
MAX_IMAGE_EDGE = 2576
CACHE_SIZE = 200

SYSTEM_PROMPT = """You read supplier invoices for a US city council's accounts payable team.
Your output is checked by code and then by a clerk, so accuracy matters more than completeness.

Rules:
- Copy every value exactly as printed. Never calculate, infer, correct or reformat a value.
- If a field is not printed on the invoice, return null. Do not fill it from another field
  (for example, never use the PO number as the invoice number).
- Dates: copy the characters exactly as printed (e.g. '14/12/2026'). Do not convert them.
- Amounts: plain numbers without currency symbols or thousands separators.
- If part of the document is unreadable, say which part in `unreadable` and use null for
  the affected fields rather than guessing."""

USER_INSTRUCTION = "Extract the fields of this invoice."


class ExtractionError(Exception):
    """A problem the clerk can act on. The message is shown to them as-is."""


@dataclass(frozen=True)
class Extraction:
    invoice: ExtractedInvoice
    file_hash: str
    from_cache: bool


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- Preparing the file -------------------------------------------------------------

def prepare_content_block(data: bytes) -> dict:
    """Turn uploaded bytes into a Claude content block, or raise ExtractionError."""
    if data.startswith(b"%PDF"):
        return _pdf_block(data)
    return _image_block(data)


def _pdf_block(data: bytes) -> dict:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExtractionError("This PDF is password-protected. Please upload an unprotected copy.")
        pages = len(reader.pages)
    except ExtractionError:
        raise
    except (PdfReadError, ValueError, OSError) as exc:
        raise ExtractionError("This PDF could not be opened. It may be damaged; try downloading it again.") from exc
    if pages == 0:
        raise ExtractionError("This PDF has no pages.")
    if pages > MAX_PDF_PAGES:
        raise ExtractionError(
            f"This PDF has {pages} pages; the limit is {MAX_PDF_PAGES}. "
            "Please upload only the invoice pages."
        )
    return {
        "type": "document",
        "source": {"type": "base64", "media_type": "application/pdf",
                   "data": base64.standard_b64encode(data).decode("ascii")},
    }


def _image_block(data: bytes) -> dict:
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            upright = ImageOps.exif_transpose(img)  # phone photos store rotation in EXIF
            upright = upright.convert("RGB")
    except (Image.UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        raise ExtractionError("This file isn't a PDF or an image the tool can read.") from exc

    upright.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE))  # only ever shrinks, keeps aspect ratio
    out = io.BytesIO()
    upright.save(out, format="JPEG", quality=92)  # high quality: compression artefacts hurt small text
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/jpeg",
                   "data": base64.standard_b64encode(out.getvalue()).decode("ascii")},
    }


# --- Calling Claude -----------------------------------------------------------------

_cache: "OrderedDict[str, ExtractedInvoice]" = OrderedDict()


def clear_cache() -> None:
    _cache.clear()


def extract_invoice(data: bytes, client: anthropic.Anthropic) -> Extraction:
    """Read one invoice. Raises ExtractionError with a clerk-friendly message on any failure."""
    digest = file_hash(data)
    if digest in _cache:
        _cache.move_to_end(digest)
        return Extraction(_cache[digest], digest, from_cache=True)

    block = prepare_content_block(data)  # before the AI call: refused files cost nothing
    invoice = _call_claude(block, client)

    _cache[digest] = invoice  # only successes are cached
    if len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)
    return Extraction(invoice, digest, from_cache=False)


# The schema the API enforces, built once. create() + our own validation, not parse():
# parse() validates the reply before we can look at stop_reason, so a refusal or a
# cut-off answer would surface as a confusing validation error.
_OUTPUT_FORMAT = {"type": "json_schema", "schema": anthropic.transform_schema(ExtractedInvoice)}

_UNUSABLE = "The AI could not produce a usable reading. Please try again or enter it by hand."


def _call_claude(block: dict, client: anthropic.Anthropic) -> ExtractedInvoice:
    # One retry only for schema_enforcement_failed, which the docs say can succeed on resend.
    for attempt in range(2):
        try:
            response = client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": [block, {"type": "text", "text": USER_INSTRUCTION}]}],
                output_config={"format": _OUTPUT_FORMAT, "effort": "medium"},
                # If the model declines, the API retries on its default fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as exc:
            raise ExtractionError(
                "The AI service rejected the API key. Check the app's secrets, or remove the key to use demo mode."
            ) from exc
        except anthropic.PermissionDeniedError as exc:
            raise ExtractionError("The API key is not allowed to use this model.") from exc
        except anthropic.RateLimitError as exc:
            raise ExtractionError("The AI service is busy. Please try again in a minute.") from exc
        except anthropic.BadRequestError as exc:
            if "credit balance" in str(exc.message).lower():
                raise ExtractionError(
                    "The API account has no credit left. Add credit, or set DEMO_MODE = true in the "
                    "app's secrets to try the test invoices without AI calls."
                ) from exc
            raise ExtractionError(f"The AI service could not accept this file: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise ExtractionError(f"The AI service had a problem ({exc.status_code}). Please try again.") from exc
        except anthropic.APIConnectionError as exc:
            raise ExtractionError("Could not reach the AI service. Check the internet connection.") from exc

        # Look at why the model stopped BEFORE reading its answer.
        if response.stop_reason == "schema_enforcement_failed" and attempt == 0:
            continue
        if response.stop_reason == "refusal":
            raise ExtractionError("The AI declined to read this file. Please enter the invoice by hand.")
        if response.stop_reason == "max_tokens":
            raise ExtractionError("The invoice was too long for one reading. Please upload only the invoice pages.")
        if response.stop_reason != "end_turn":
            raise ExtractionError(_UNUSABLE)

        texts = [b.text for b in response.content if b.type == "text"]
        if not texts:
            raise ExtractionError(_UNUSABLE)
        try:
            # Straight from JSON text into Decimal: amounts never pass through float.
            return ExtractedInvoice.model_validate_json(texts[-1])
        except pydantic.ValidationError as exc:
            raise ExtractionError("The AI's answer was incomplete. Please try again.") from exc

    raise ExtractionError(_UNUSABLE)
