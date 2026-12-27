"""Profiling, portfolio, validation and upload endpoints."""

import statistics
from collections import Counter
from decimal import Decimal

import httpx
import pytest

from scripts.synthetic import portfolio, to_csv

SCOPE = {"tenant_id": "BANK001", "loan_type": "RETAIL"}


def load(stack, credits, payments, loan_type="RETAIL"):
    stack.upload("BANK001", loan_type, credits, payments)
    run = stack.sync(loan_type=loan_type)
    assert run["status"] == "succeeded"
    return run


def test_profile_matches_python_statistics(stack):
    credits, payments = portfolio("RETAIL", 80)
    load(stack, credits, payments)
    body = stack.get("/api/profiling")
    assert (body["snapshot_version"], body["row_count"], len(body["columns"])) == (1, 80, 27)
    columns = {column["column_name"]: column for column in body["columns"]}

    amounts = [Decimal(c["original_loan_amount"]) for c in credits]
    amount = columns["original_loan_amount"]
    assert (Decimal(amount["min_value"]), Decimal(amount["max_value"])) == (min(amounts), max(amounts))
    assert float(amount["avg_value"]) == pytest.approx(float(statistics.mean(amounts)))
    assert float(amount["stddev_value"]) == pytest.approx(statistics.stdev(map(float, amounts)))

    provinces = Counter(c["customer_province_code"] for c in credits)
    province = columns["customer_province_code"]
    assert province["distinct_count"] == len(provinces)
    assert province["top_count"] == max(provinces.values()) == provinces[province["top_value"]]
    assert province["avg_value"] is None

    empty = columns["loan_closing_date"]
    assert (empty["null_ratio"], empty["min_value"]) == (1, None)
    assert columns["customer_id"]["distinct_count"] == len({c["customer_id"] for c in credits})
    assert columns["customer_id"]["top_value"] is None
    assert columns["loan_start_date"]["min_value"].count("-") == 2
    assert len(stack.get("/api/profiling", dataset="payments")["columns"]) == 14


def test_profile_of_a_single_row_has_no_stddev(stack):
    load(stack, *portfolio("RETAIL", 1))
    columns = {c["column_name"]: c for c in stack.get("/api/profiling")["columns"]}
    assert columns["original_loan_amount"]["stddev_value"] is None


def test_numeric_looking_codes_are_categorical(stack):
    load(stack, *portfolio("COMMERCIAL", 10), loan_type="COMMERCIAL")
    columns = {c["column_name"]: c for c in stack.get("/api/profiling", loan_type="COMMERCIAL")["columns"]}
    for name in ("sector_code", "risk_class", "customer_segment", "loan_product_type", "internal_rating"):
        assert columns[name]["role"] == "categorical"


def test_portfolio_totals(stack):
    credits, payments = portfolio("COMMERCIAL", 60)
    load(stack, credits, payments, loan_type="COMMERCIAL")
    body = stack.get("/api/portfolio", loan_type="COMMERCIAL")
    balances = [Decimal(c["outstanding_principal_balance"]) for c in credits]
    weighted = sum(b * Decimal(c["nominal_interest_rate"]) / 100 for b, c in zip(balances, credits, strict=True))
    assert (body["credit_count"], Decimal(body["total_balance"])) == (60, sum(balances))
    assert Decimal(body["wac"]) == round(weighted / sum(balances), 8)
    assert [b["bucket"] for b in body["delinquency"]] == ["0", "1-30", "31-60", "61-90", "90+"]
    assert sum(b["credits"] for b in body["delinquency"]) == sum(r["credits"] for r in body["ratings"]) == 60
    active = [p for p in payments if p["installment_status"] == "A"]
    months = body["principal_by_month"]
    assert sum(Decimal(m["principal"]) for m in months) == sum(Decimal(p["remaining_principal"]) for p in active)
    assert [m["month"] for m in months] == sorted({p["scheduled_payment_date"][:7] for p in active})
    dates = [p["actual_payment_date"] for p in payments] + [c["loan_start_date"] for c in credits]
    assert body["reference_date"].replace("-", "") == max(dates)


@pytest.mark.parametrize(
    "days, bucket", [(0, "0"), (1, "1-30"), (30, "1-30"), (31, "31-60"), (90, "61-90"), (91, "90+")]
)
def test_delinquency_bucket_borders(stack, days, bucket):
    credits, payments = portfolio("RETAIL", 1)
    credits[0]["days_past_due"] = str(days)
    load(stack, credits, payments)
    filled = [b["bucket"] for b in stack.get("/api/portfolio")["delinquency"] if b["credits"]]
    assert filled == [bucket]


def test_portfolio_with_zero_balance_does_not_divide_by_zero(stack):
    credits, payments = portfolio("RETAIL", 1)
    credits[0]["outstanding_principal_balance"] = "0"
    load(stack, credits, payments)
    body = stack.get("/api/portfolio")
    assert (body["wac"], body["wam_days"], body["total_balance"]) == (None, None, "0")


def test_everything_is_empty_before_the_first_sync(stack):
    assert stack.get("/api/profiling")["columns"] == []
    assert stack.get("/api/validation") == {"sync": None, "active": None, "counts": [], "issues": []}
    body = stack.get("/api/portfolio")
    assert (body["credit_count"], body["snapshot_version"], body["principal_by_month"]) == (0, None, [])


def test_validation_shows_the_rejected_version_next_to_the_active_one(stack):
    load(stack, *portfolio("RETAIL", 5))
    credits, payments = portfolio("RETAIL", 6, seed=2)
    credits[1]["loan_start_date"] = "<script>alert(1)</script>"
    credits[2]["outstanding_principal_balance"] = "99999999"
    payments[0]["loan_account_number"] = "GHOST"
    stack.upload("BANK001", "RETAIL", credits, payments)
    run = stack.sync()
    body = stack.get("/api/validation")
    assert (body["sync"]["sync_id"], body["sync"]["status"]) == (run["sync_id"], "rejected")
    assert (body["sync"]["bank_version"], body["active"]["version"]) == (2, 1)
    errors = {c["code"]: c["total"] for c in body["counts"] if c["severity"] == "ERROR"}
    assert errors == {"INVALID_DATE": 1, "ORPHAN_PAYMENT": 1}

    (issue,) = stack.get("/api/validation", code="INVALID_DATE")["issues"]
    assert (issue["dataset"], issue["line"], issue["column_name"]) == ("credits", 3, "loan_start_date")
    assert issue["raw_value"] == "<script>alert(1)</script>"
    warnings = stack.get("/api/validation", severity="WARNING")["issues"]
    assert "BALANCE_GT_ORIGINAL" in {i["code"] for i in warnings}
    assert {i["dataset"] for i in stack.get("/api/validation", dataset="payments")["issues"]} == {"payments"}

    first = stack.get("/api/sync")["syncs"][-1]["sync_id"]
    assert stack.get("/api/validation", sync_id=first)["sync"]["status"] == "succeeded"
    other = {"tenant_id": "BANK002", "loan_type": "RETAIL", "sync_id": first}
    assert stack.request("GET", "/api/validation", "BANK002", params=other).status_code == 404


def test_validation_parameters(stack):
    for params in ({"sync_id": "x"}, {"severity": "INFO"}, {"code": "a'b"}, {"dataset": "x"}, {"limit": "5000"}):
        assert stack.request("GET", "/api/validation", params=SCOPE | params).status_code == 400, params


def post_upload(stack, data=None, tenant="BANK001", **files):
    files = {name: (f"{name}.csv", content) for name, content in files.items()}
    return stack.request("POST", "/api/upload", tenant, data=SCOPE | (data or {}), files=files)


def test_upload_full_then_update(stack):
    credits, payments = portfolio("RETAIL", 10)
    response = post_upload(stack, credits=to_csv(credits), payments=to_csv(payments))
    assert (response.status_code, response.json()["version"]) == (201, 1)
    assert stack.sync()["status"] == "succeeded"

    changed = credits[0] | {"days_past_due": "15"}
    response = post_upload(stack, {"mode": "update"}, credits=to_csv([changed]))
    assert (response.status_code, response.json()["rows"]["credits"]) == (201, 10)
    assert stack.sync()["status"] == "succeeded"
    rows = {row["loan_account_number"]: row["days_past_due"] for row in stack.rows()}
    assert rows[changed["loan_account_number"]] == 15
    assert len(rows) == 10


def test_upload_errors(stack):
    csv = to_csv(portfolio("RETAIL", 1)[0])
    assert post_upload(stack, credits=csv).json()["error"]["code"] == "MISSING_FILE"
    assert post_upload(stack, {"mode": "append"}, credits=csv, payments=csv).status_code == 400
    assert post_upload(stack, {"tenant_id": "BANK002"}, credits=csv, payments=csv).status_code == 403
    assert post_upload(stack, {"mode": "update"}, credits=csv).json()["error"]["code"] == "BANK_REJECTED_FILE"
    # A multipart request without a boundary is the client's mistake, not a server error.
    headers = {"X-API-Key": "test-api-BANK001", "Content-Type": "multipart/form-data"}
    assert httpx.post(f"{stack.api_url}/api/upload", content=b"x", headers=headers).status_code == 400


def test_upload_size_limit(stack, monkeypatch):
    from api.ops import views

    monkeypatch.setattr(views, "MAX_FILE_BYTES", 1000)
    response = post_upload(stack, credits=b"x" * 1001, payments=b"x")
    assert (response.status_code, response.json()["error"]["code"]) == (413, "FILE_TOO_LARGE")


def test_upload_when_the_bank_is_down(stack, monkeypatch):
    from django.conf import settings

    monkeypatch.setattr(settings, "BANK_URL", "http://127.0.0.1:1")
    response = post_upload(stack, credits=b"a", payments=b"a")
    assert (response.status_code, response.json()["error"]["code"]) == (502, "BANK_UNREACHABLE")
