"""Loads tests/invoices/ground_truth.json for the tests."""

import json
from pathlib import Path

from models import ExtractedInvoice

GROUND_TRUTH = json.loads((Path(__file__).parent / "invoices" / "ground_truth.json").read_text(encoding="utf-8"))
INVOICES = {inv["id"]: inv for inv in GROUND_TRUTH["invoices"]}


def fields_for(invoice_id: str) -> ExtractedInvoice:
    """The perfect extraction of a test invoice (08 reuses 01's fields)."""
    inv = INVOICES[invoice_id]
    source = INVOICES[inv["derived_from"]] if inv.get("derived_from") else inv
    return ExtractedInvoice.model_validate(source["fields"])
