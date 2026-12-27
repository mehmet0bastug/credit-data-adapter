"""Real files against independently computed totals. Both live in data/, which is not in the repository."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from scripts import make_demo_data
from tests.conftest import TENANTS

ROOT = Path(__file__).resolve().parent.parent
REFERENCE = ROOT / "data" / "reference.json"

pytestmark = pytest.mark.skipif(
    not (REFERENCE.exists() and (ROOT / "data" / "raw").exists()),
    reason="data/raw and data/reference.json are private and not available here",
)


@pytest.mark.parametrize("loan_type", ["COMMERCIAL", "RETAIL"])
def test_real_data_matches_the_reference(stack, tmp_path, monkeypatch, loan_type):
    expected = json.loads(REFERENCE.read_text())[loan_type]
    monkeypatch.setattr(make_demo_data, "RAW", ROOT / "data" / "raw")
    make_demo_data.split_raw(loan_type, tmp_path)
    for tenant in TENANTS:
        files = [(tmp_path / f"{tenant}_{name}.csv").read_bytes() for name in ("credits", "payments")]
        stack.upload(tenant, loan_type, *files)
        run = stack.sync(tenant, loan_type)
        assert (run["status"], run["error_count"]) == ("succeeded", 0)
        assert [run["credit_rows"], run["payment_rows"]] == expected["tenants"][tenant]

    # Tenant isolation makes a cross-bank query impossible, so sums are collected bank by bank.
    warnings, sums = dict.fromkeys(expected["warnings"], 0), {}
    for tenant in TENANTS:
        with stack.conn.transaction():
            stack.conn.execute("SELECT set_config('app.tenant_id', %s, true)", [tenant])
            for code, total in stack.conn.execute("SELECT code, sum(total)::int FROM ops.sync_issue_counts GROUP BY 1"):
                warnings[code] = warnings.get(code, 0) + total
            row = stack.conn.execute(
                """SELECT sum(original_loan_amount), sum(outstanding_principal_balance), count(*),
                          sum(nominal_interest_rate), sum(nominal_interest_rate ^ 2),
                          count(*) FILTER (WHERE internal_rating IS NULL),
                          count(*) FILTER (WHERE external_rating IS NULL),
                          sum(outstanding_principal_balance * nominal_interest_rate)
                   FROM warehouse.credits WHERE tenant_id = %s AND loan_type = %s""",
                [tenant, loan_type],
            ).fetchone()
            row += stack.conn.execute(
                """SELECT sum(installment_amount), count(*) FILTER (WHERE installment_status = 'CLOSED'),
                          count(*) FILTER (WHERE installment_status = 'ACTIVE')
                   FROM warehouse.payments WHERE tenant_id = %s AND loan_type = %s""",
                [tenant, loan_type],
            ).fetchone()
        sums = {i: sums.get(i, 0) + value for i, value in enumerate(row)}
    assert warnings == expected["warnings"]

    original, balance, count, rate, rate_squares, no_internal, no_external, weighted, installments, closed, active = (
        sums.values()
    )
    mean = rate / count
    stddev = ((rate_squares - count * mean**2) / (count - 1)).sqrt()
    assert original == Decimal(expected["sum_original_loan_amount"])
    assert balance == Decimal(expected["sum_outstanding_principal_balance"])
    assert installments == Decimal(expected["sum_installment_amount"])
    assert (closed, active) == (expected["closed_installments"], expected["active_installments"])
    assert (no_internal, no_external) == (expected["null_internal_rating"], expected["null_external_rating"])
    assert round(mean, 8) == Decimal(expected["nominal_interest_rate_avg"])
    assert round(stddev, 8) == Decimal(expected["nominal_interest_rate_stddev"])
    assert round(weighted / balance, 8) == round(Decimal(expected["wac"]), 8)
