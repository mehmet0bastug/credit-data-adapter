"""Synthetic portfolios with the banks' column layout. Used for clean clones and by the tests.

python3 -m scripts.synthetic RETAIL 1000 data/sample --seed 7 [--broken]
"""

from __future__ import annotations

import argparse
import csv
import io
import random
from datetime import date, timedelta
from pathlib import Path

COMMERCIAL_CREDITS = """loan_account_number customer_type customer_id loan_product_type loan_status_code
loan_status_flag days_past_due final_maturity_date total_installment_count outstanding_installment_count
paid_installment_count first_payment_date original_loan_amount outstanding_principal_balance nominal_interest_rate
total_interest_amount kkdf_rate kkdf_amount bsmv_rate bsmv_amount grace_period_months installment_frequency
loan_start_date loan_closing_date customer_region_code sector_code internal_credit_rating default_probability
risk_class customer_segment internal_rating external_rating""".split()
RETAIL_CREDITS = """customer_id customer_type loan_account_number loan_status_code days_past_due final_maturity_date
total_installment_count outstanding_installment_count paid_installment_count first_payment_date original_loan_amount
outstanding_principal_balance nominal_interest_rate total_interest_amount kkdf_rate kkdf_amount bsmv_rate bsmv_amount
grace_period_months installment_frequency loan_start_date loan_closing_date insurance_included customer_district_code
customer_province_code internal_rating external_rating""".split()
PAYMENTS = """loan_account_number installment_number actual_payment_date scheduled_payment_date installment_amount
principal_component interest_component kkdf_component bsmv_component installment_status remaining_principal
remaining_interest remaining_kkdf remaining_bsmv""".split()
CREDITS = {"RETAIL": RETAIL_CREDITS, "COMMERCIAL": COMMERCIAL_CREDITS}
AS_OF = date(2025, 6, 30)


def portfolio(loan_type: str, count: int, seed: int = 1, prefix: str = "SYN") -> tuple[list[dict], list[dict]]:
    """Credits and payment plans that are consistent with each other. Same arguments, same data."""
    rng = random.Random(f"{loan_type}-{seed}")
    credits, payments = [], []
    for number in range(1, count + 1):
        loan = f"{prefix}-{loan_type[0]}{seed}-{number:06}"
        total = rng.randint(3, 12)
        paid = rng.randint(0, total - 1)
        principal = rng.randint(1, 60) * 100
        rate = rng.randint(3000, 6000) if loan_type == "RETAIL" else rng.randint(100, 800)
        start = AS_OF - timedelta(days=30 * paid + rng.randint(1, 28))
        due = [start + timedelta(days=30 * i) for i in range(1, total + 1)]
        late = loan_type == "COMMERCIAL" and rng.random() < 0.2
        credit = {
            "loan_account_number": loan,
            "customer_id": f"SYNC-{rng.randint(1, count):05}",
            "customer_type": "I" if loan_type == "RETAIL" else rng.choice("TV"),
            "loan_status_code": "A",
            "loan_status_flag": "A",
            "loan_product_type": "4",
            "days_past_due": rng.choice([5, 20, 45, 75, 120]) if late else 0,
            "final_maturity_date": f"{due[-1]:%Y%m%d}",
            "total_installment_count": total,
            "outstanding_installment_count": total - paid,
            "paid_installment_count": paid,
            "first_payment_date": f"{due[0]:%Y%m%d}",
            "original_loan_amount": principal * total,
            "outstanding_principal_balance": principal * (total - paid),
            "nominal_interest_rate": f"{rate / 100:.2f}",
            "total_interest_amount": f"{principal * total * rate / 120000:.2f}",
            "kkdf_rate": "15.00" if loan_type == "RETAIL" else "0",
            "kkdf_amount": "0",
            "bsmv_rate": "15.00" if loan_type == "RETAIL" else "5.00",
            "bsmv_amount": "0",
            "grace_period_months": 0,
            "installment_frequency": 1,
            "loan_start_date": f"{start:%Y%m%d}",
            "loan_closing_date": "",
            "insurance_included": rng.choice("EH"),
            "customer_district_code": f"DISTRICT_{rng.choice('ABC')}",
            "customer_province_code": f"PROVINCE_{rng.randint(1, 20)}",
            "customer_region_code": f"REGION_{rng.randint(1, 20)}",
            "sector_code": rng.randint(1, 19),
            "internal_credit_rating": rng.randint(1, 20),
            "default_probability": f"{rng.randint(1, 3000) / 10000:.4f}",
            "risk_class": rng.randint(1, 3),
            "customer_segment": rng.randint(1, 4),
            "internal_rating": rng.randint(1, 15) if rng.random() > 0.02 else "",
            "external_rating": rng.randint(1, 1000) if rng.random() > 0.02 else "",
        }
        credits.append({name: str(credit[name]) for name in CREDITS[loan_type]})
        for i, day in enumerate(due, start=1):
            closed = i <= paid
            interest = f"{principal * (total - i + 1) * rate / 120000:.2f}"
            payment = {
                "loan_account_number": loan,
                "installment_number": i,
                "actual_payment_date": f"{min(day, AS_OF):%Y%m%d}" if closed else "",
                "scheduled_payment_date": f"{day:%Y-%m-%d}",
                "installment_amount": f"{principal + float(interest):.2f}",
                "principal_component": principal,
                "interest_component": interest,
                "kkdf_component": 0,
                "bsmv_component": 0,
                "installment_status": "K" if closed else "A",
                "remaining_principal": 0 if closed else principal,
                "remaining_interest": 0 if closed else interest,
                "remaining_kkdf": 0,
                "remaining_bsmv": 0,
            }
            payments.append({name: str(payment[name]) for name in PAYMENTS})
    return credits, payments


def to_csv(rows: list[dict], columns: list[str] | None = None) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, columns or list(rows[0]), delimiter=";", lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("loan_type", choices=["RETAIL", "COMMERCIAL"])
    parser.add_argument("count", type=int)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--broken", action="store_true", help="add an impossible date and an orphan payment")
    args = parser.parse_args()
    credits, payments = portfolio(args.loan_type, args.count, args.seed)
    if args.broken:
        credits[0]["loan_start_date"] = "20250230"
        payments[-1]["loan_account_number"] = "NO-SUCH-LOAN"
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "credits.csv").write_bytes(to_csv(credits))
    (args.out_dir / "payments.csv").write_bytes(to_csv(payments))
    print(f"{args.out_dir}: {len(credits)} credits, {len(payments)} payments")
