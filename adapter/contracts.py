"""Column contracts. The same TOML files are read by the Rust core."""

import tomllib
from dataclasses import dataclass
from pathlib import Path

CONTRACTS_DIR = Path(__file__).resolve().parent.parent / "contracts"
LOAN_TYPES = ("RETAIL", "COMMERCIAL")
DATASETS = ("credits", "payments")

PG_TYPES = {
    "text": "text",
    "category": "text",
    "integer": "integer",
    "money": "numeric",
    "rate_percent": "numeric",
    "fraction": "numeric",
    "date": "date",
    "boolean": "boolean",
}


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    role: str
    required: bool
    min: int | None = None
    max: int | None = None
    max_length: int | None = None


@dataclass(frozen=True)
class Contract:
    loan_type: str
    dataset: str
    columns: tuple[Column, ...]
    categories: dict[str, dict[str, list[str]]]


def load_contract(loan_type: str, dataset: str) -> Contract:
    if loan_type not in LOAN_TYPES or dataset not in DATASETS:
        raise ValueError("unknown loan_type or dataset")
    path = CONTRACTS_DIR / f"{loan_type.lower()}_{dataset}.toml"
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return Contract(
        loan_type=raw["loan_type"],
        dataset=raw["dataset"],
        columns=tuple(Column(**column) for column in raw["columns"]),
        categories=raw["categories"],
    )
