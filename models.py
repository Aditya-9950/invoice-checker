"""What the AI is allowed to return when it reads an invoice.

Rules this schema enforces:
- The AI only copies what is printed. It never calculates or guesses.
- Every field is required but may be null, so "not found" is an explicit null,
  never a missing key. (Claude's structured-output docs recommend this pattern:
  optional properties can be dropped or made up.)
- Dates stay as raw text. Our code parses them, so the AI never decides
  whether 03/04 means March or April.
- Money is sent to the AI as a plain JSON number and parsed straight into
  Decimal by model_validate_json, so no float ever touches an amount.
"""

from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, WithJsonSchema

# number-or-null in the schema the AI sees. Pydantic's default for Decimal also
# allows strings, and a string like "$1,250.00" would fail validation.
Money = Annotated[Decimal | None, WithJsonSchema({"type": ["number", "null"]})]
Quantity = Annotated[Decimal | None, WithJsonSchema({"type": ["number", "null"]})]


class LineItem(BaseModel):
    description: str | None
    quantity: Quantity
    unit_price: Money
    amount: Money = Field(description="Line total exactly as printed. Do not calculate it.")


class ExtractedInvoice(BaseModel):
    # Who
    vendor_name: str | None
    vendor_address: str | None
    vendor_tax_id: str | None = Field(description="EIN/TIN exactly as printed.")
    bill_to_name: str | None = Field(description="Organisation the invoice is addressed to.")

    # Identifiers
    invoice_number: str | None
    po_number: str | None

    # Dates, kept as printed. Our code parses them, not the AI.
    invoice_date_raw: str | None = Field(description="Invoice date exactly as printed, e.g. '03/04/2026'.")
    due_date_raw: str | None = Field(description="Due date exactly as printed.")
    payment_terms: str | None = Field(description="E.g. 'Net 30', as printed.")

    # Money: values printed on the invoice only, never calculated
    currency: str | None = Field(description="ISO code if shown or clearly implied by a symbol, e.g. 'USD'.")
    line_items: list[LineItem]
    subtotal: Money = Field(description="As printed. If no subtotal is printed, null. Do not add up the lines.")
    tax: Money = Field(description="Sales tax as printed.")
    shipping: Money = Field(description="Shipping or delivery charge as printed.")
    discount: Money = Field(description="Positive number: the amount subtracted.")
    total: Money = Field(
        description="Amount due as printed. Negative if printed as a credit, e.g. '-50.00', '(50.00)' or '50.00 CR'."
    )

    # Payment details
    bank_routing_number: str | None = Field(description="As printed. Keep any masking, e.g. '*****0021'.")
    bank_account_number: str | None = Field(description="As printed. Keep any masking, e.g. '****4821'.")

    # Model's own notes on what it couldn't read. Shown to the clerk, never used in a decision.
    unreadable: list[str] = Field(description="Parts of the document you could not read clearly. Empty if none.")
