"""The council's record of invoices already paid (seeded from data/seed/history.json)."""

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

SEED_HISTORY = Path(__file__).parent / "data" / "seed" / "history.json"


@dataclass(frozen=True)
class PaidInvoice:
    vendor_name: str
    invoice_number: str
    invoice_date: date
    total: Decimal
    paid_date: date
    # True for invoices a clerk marked as approved in this browser session (not yet paid).
    approved_in_session: bool = False

    @property
    def recorded_as(self) -> str:
        return "approved" if self.approved_in_session else "paid"


def load_paid_invoices(path: Path = SEED_HISTORY) -> list[PaidInvoice]:
    rows = json.loads(path.read_text(encoding="utf-8"))["paid_invoices"]
    return [
        PaidInvoice(
            vendor_name=row["vendor_name"],
            invoice_number=row["invoice_number"],
            invoice_date=date.fromisoformat(row["invoice_date"]),
            total=Decimal(row["total"]),
            paid_date=date.fromisoformat(row["paid_date"]),
        )
        for row in rows
    ]
