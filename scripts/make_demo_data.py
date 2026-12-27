"""Fills empty banks with demo data, so that `docker compose up` ends with three loaded tenants.

With the real files in data/raw they are split between the banks; otherwise the data is synthetic.
"""

import csv
import hashlib
import os
import sys
import tempfile
from pathlib import Path

import httpx

from scripts.synthetic import portfolio, to_csv

RAW = Path(os.environ.get("RAW_DIR", "data/raw"))
LOAN_TYPES = ("RETAIL", "COMMERCIAL")
TENANTS = ("BANK001", "BANK002", "BANK003")
SYNTHETIC_CREDITS = {"RETAIL": 1500, "COMMERCIAL": 600}


def bank_of(customer_id: str) -> str:
    # Not hash(): Python randomizes it per process.
    return f"BANK{int(hashlib.sha256(customer_id.encode()).hexdigest(), 16) % 3 + 1:03}"


def raw_files(loan_type: str) -> tuple[Path, Path]:
    name = loan_type.lower()
    return RAW / f"{name}_credit_masked.csv", RAW / f"{name}_payment_plan_masked.csv"


def split_raw(loan_type: str, target: Path) -> None:
    """Writes {tenant}_credits.csv and {tenant}_payments.csv. Payments follow their credit."""
    credits, payments = raw_files(loan_type)
    owner = {}

    def tenant_of_credit(row):
        owner[row["loan_account_number"]] = bank_of(row["customer_id"])
        return owner[row["loan_account_number"]]

    _split(credits, target, "credits", tenant_of_credit)
    _split(payments, target, "payments", lambda row: owner[row["loan_account_number"]])


def _split(source: Path, target: Path, dataset: str, tenant_of) -> None:
    outputs = {tenant: (target / f"{tenant}_{dataset}.csv").open("w", newline="") for tenant in TENANTS}
    with source.open(newline="") as file:
        reader = csv.DictReader(file, delimiter=";")
        writers = {}
        for tenant, output in outputs.items():
            writers[tenant] = csv.DictWriter(output, reader.fieldnames, delimiter=";")
            writers[tenant].writeheader()
        for row in reader:
            writers[tenant_of(row)].writerow(row)
    for output in outputs.values():
        output.close()


def make_files(loan_type: str, target: Path) -> str:
    if all(path.exists() for path in raw_files(loan_type)):
        split_raw(loan_type, target)
        return "data/raw"
    for seed, tenant in enumerate(TENANTS, start=1):
        credits, payments = portfolio(loan_type, SYNTHETIC_CREDITS[loan_type], seed=seed)
        (target / f"{tenant}_credits.csv").write_bytes(to_csv(credits))
        (target / f"{tenant}_payments.csv").write_bytes(to_csv(payments))
    return "synthetic"


def main() -> None:
    keys = dict(item.split(":", 1) for item in os.environ["BANK_KEYS"].split(","))
    with httpx.Client(base_url=os.environ["BANK_URL"], timeout=120) as bank:
        for loan_type in LOAN_TYPES:
            empty = [
                tenant
                for tenant in TENANTS
                if bank.get(f"/v1/{tenant}/{loan_type}/metadata", headers={"X-Bank-Key": keys[tenant]}).status_code
                == 404
            ]
            if not empty:
                print(f"{loan_type}: banks already have data, nothing to do")
                continue
            with tempfile.TemporaryDirectory() as directory:
                source = make_files(loan_type, Path(directory))
                for tenant in empty:
                    names = ("credits", "payments")
                    files = {name: (Path(directory) / f"{tenant}_{name}.csv").open("rb") for name in names}
                    url = f"/v1/{tenant}/{loan_type}/upload"
                    bank.post(url, files=files, headers={"X-Bank-Key": keys[tenant]}).raise_for_status()
                    print(f"{loan_type}: uploaded {source} data for {tenant}")


if __name__ == "__main__":
    sys.exit(main())
