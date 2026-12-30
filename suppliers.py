"""The council's approved-supplier records (seeded from data/seed/suppliers.json)."""

import json
from dataclasses import dataclass
from pathlib import Path

SEED_SUPPLIERS = Path(__file__).parent / "data" / "seed" / "suppliers.json"


@dataclass(frozen=True)
class Supplier:
    vendor_name: str
    vendor_tax_id: str
    bank_routing_number: str
    bank_account_number: str


def load_suppliers(path: Path = SEED_SUPPLIERS) -> list[Supplier]:
    rows = json.loads(path.read_text(encoding="utf-8"))["suppliers"]
    return [Supplier(**row) for row in rows]
