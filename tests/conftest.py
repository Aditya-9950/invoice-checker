import pytest

from models import ExtractedInvoice
from tests.ground_truth import fields_for


@pytest.fixture
def clean_invoice() -> ExtractedInvoice:
    return fields_for("01")
