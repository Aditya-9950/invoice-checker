"""Demo mode: the 7 test invoices with saved readings, for running without API credit.

The saved readings are the hand-checked correct values in tests/invoices/ground_truth.json.
So demo mode shows what the CHECKS do; it says nothing about how accurately the AI reads.
"""

import hashlib
import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from models import ExtractedInvoice

INVOICES_DIR = Path(__file__).parent / "tests" / "invoices"


@dataclass(frozen=True)
class DemoInvoice:
    invoice_id: str
    label: str
    filename: str
    data: bytes
    reading: ExtractedInvoice


def _label(invoice_id: str, filename: str) -> str:
    # "02_bad_maths.pdf" -> "02 · Bad maths"
    words = Path(filename).stem.split("_")[1:]
    return f"{invoice_id} · {' '.join(words).capitalize()}"


@cache
def demo_invoices() -> tuple[DemoInvoice, ...]:
    ground_truth = json.loads((INVOICES_DIR / "ground_truth.json").read_text(encoding="utf-8"))
    return tuple(
        DemoInvoice(
            invoice_id=inv["id"],
            label=_label(inv["id"], inv["file"]),
            filename=inv["file"],
            data=(INVOICES_DIR / inv["file"]).read_bytes(),
            reading=ExtractedInvoice.model_validate(inv["fields"]),
        )
        for inv in ground_truth["invoices"]
        if inv["file"].endswith(".pdf")  # 08 is a photo that is not generated yet
    )


def find_by_bytes(data: bytes) -> DemoInvoice | None:
    """A test invoice uploaded by hand still gets its saved reading."""
    digest = hashlib.sha256(data).digest()
    return next((d for d in demo_invoices() if hashlib.sha256(d.data).digest() == digest), None)
