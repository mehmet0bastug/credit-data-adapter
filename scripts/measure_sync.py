"""Uploads two files to the bank, starts a sync and reports the time per stage.

python -m scripts.measure_sync credits.csv payments.csv --tenant BANK001 --loan-type RETAIL
"""

import argparse
import os
import time

import httpx

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("credits")
parser.add_argument("payments")
parser.add_argument("--tenant", default="BANK001")
parser.add_argument("--loan-type", default="RETAIL")
args = parser.parse_args()

bank_url = os.environ.get("BANK_URL", "http://127.0.0.1:8001")
api_url = os.environ.get("API_URL", "http://127.0.0.1:8000")
bank_key = os.environ.get("BANK_KEY", "demo-bank-key-001")
headers = {"X-API-Key": os.environ.get("API_KEY", "demo-api-key-001")}

started = time.monotonic()
with open(args.credits, "rb") as credits, open(args.payments, "rb") as payments:
    httpx.post(
        f"{bank_url}/v1/{args.tenant}/{args.loan_type}/upload",
        files={"credits": credits, "payments": payments},
        headers={"X-Bank-Key": bank_key},
        timeout=300,
    ).raise_for_status()
print(f"upload to the bank: {time.monotonic() - started:.1f}s", flush=True)

body = {"tenant_id": args.tenant, "loan_type": args.loan_type}
run = httpx.post(f"{api_url}/api/sync", json=body, headers=headers).raise_for_status().json()
status, since = "queued", time.monotonic()
while run["finished_at"] is None:
    time.sleep(0.1)
    run = httpx.get(f"{api_url}/api/sync/{run['sync_id']}", headers=headers).json()
    if run["status"] != status:
        print(f"{status}: {time.monotonic() - since:.1f}s", flush=True)
        status, since = run["status"], time.monotonic()
print(
    f"result: {run['status']} {run['failure_code'] or ''} credits={run['credit_rows']} payments={run['payment_rows']}"
)
print(f"queued to finished: {run['queued_at']} -> {run['finished_at']}")
