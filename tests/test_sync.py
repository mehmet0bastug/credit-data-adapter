"""Failure paths of the sync: whatever goes wrong, the active version stays."""

import threading
from decimal import Decimal

import psycopg
import pytest

from adapter import runs, storage
from adapter.client import BankError
from adapter.pipeline import run_sync
from adapter.worker import dataset_lock
from scripts.synthetic import portfolio, to_csv
from tests.conftest import connect


@pytest.fixture
def loaded(stack):
    """Version 1 is active."""
    stack.upload("BANK001", "RETAIL", *portfolio("RETAIL", 20))
    assert stack.sync()["status"] == "succeeded"
    return stack


def issue_codes(stack, run):
    with stack.conn.transaction():
        stack.conn.execute("SELECT set_config('app.tenant_id', 'BANK001', true)")
        rows = stack.conn.execute(
            "SELECT code, total FROM ops.sync_issue_counts WHERE sync_id = %s AND severity = 'ERROR'", [run["sync_id"]]
        )
        return dict(rows.fetchall())


def staging_tables(conn):
    query = "SELECT count(*) FROM pg_tables WHERE schemaname = 'warehouse' AND tablename LIKE 'stg%'"
    return conn.execute(query).fetchone()[0]


def test_unchanged_version_is_no_change(loaded):
    assert loaded.sync()["status"] == "no_change"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda c, p: (to_csv(c).split(b"\r\n")[0] + b"\r\n", p), {"EMPTY_DATASET": 1}),
        (lambda c, p: (c, to_csv(p).split(b"\r\n")[0] + b"\r\n"), {"EMPTY_DATASET": 1}),
        (lambda c, p: (c, p + [p[0] | {"loan_account_number": "GHOST"}]), {"ORPHAN_PAYMENT": 1}),
        (lambda c, p: (c, p + [p[0]]), {"DUPLICATE_INSTALLMENT": 1}),
        (lambda c, p: (c + [c[0]], p), {"DUPLICATE_LOAN": 1}),
        (lambda c, p: (to_csv(c) + b"only;three;fields\r\n", p), {"ROW_WIDTH_MISMATCH": 1}),
        (lambda c, p: ([c[0] | {"loan_status_code": "KPL"}] + c[1:], p), {"UNKNOWN_CATEGORY": 1}),
        (lambda c, p: ([c[0] | {"final_maturity_date": "20200101"}] + c[1:], p), {"MATURITY_BEFORE_START": 1}),
        (lambda c, p: ([c[0] | {"original_loan_amount": "12,3,4"}] + c[1:], p), {"INVALID_NUMBER": 1}),
        (lambda c, p: ([c[0] | {"original_loan_amount": "28.370"}] + c[1:], p), {"AMBIGUOUS_NUMBER": 1}),
        (lambda c, p: ([c[0] | {"original_loan_amount": "28,370"}] + c[1:], p), {"AMBIGUOUS_NUMBER": 1}),
        (lambda c, p: ([c[0] | {"days_past_due": "1.000"}] + c[1:], p), {"AMBIGUOUS_NUMBER": 1}),
        (lambda c, p: ([c[0] | {"nominal_interest_rate": "1.850 bps"}] + c[1:], p), {"AMBIGUOUS_NUMBER": 1}),
        (lambda c, p: (c, [p[0] | {"installment_amount": "2.500"}] + p[1:]), {"AMBIGUOUS_NUMBER": 1}),
        (lambda c, p: ([c[0] | {"nominal_interest_rate": "-5"}] + c[1:], p), {"OUT_OF_RANGE": 1}),
        (lambda c, p: ([c[0] | {"customer_id": " "}] + c[1:], p), {"REQUIRED_EMPTY": 1}),
        (lambda c, p: ([{k: v for k, v in row.items() if k != "customer_id"} for row in c], p), {"MISSING_COLUMN": 1}),
    ],
)
def test_invalid_versions_are_rejected(loaded, change, expected):
    loaded.upload("BANK001", "RETAIL", *change(*portfolio("RETAIL", 5, seed=2)))
    run = loaded.sync()
    assert run["status"] == "rejected"
    assert issue_codes(loaded, run) == expected
    assert loaded.get("/api/data")["snapshot_version"] == 1
    assert len(loaded.rows()) == 20


def test_file_of_the_wrong_loan_type_is_rejected(loaded):
    loaded.upload("BANK001", "RETAIL", *portfolio("COMMERCIAL", 5))
    run = loaded.sync()
    assert run["status"] == "rejected"
    assert issue_codes(loaded, run) == {"MISSING_COLUMN": 3}


def test_dirty_but_correctable_values_are_normalized(stack):
    credits, payments = portfolio("RETAIL", 3)
    credits[0] |= {"nominal_interest_rate": "1850 bps", "loan_start_date": "15.01.2024", "loan_status_code": "KAPALI"}
    credits[1] |= {"nominal_interest_rate": "%18,5", "loan_start_date": "2024-01-15", "insurance_included": "hayır"}
    credits[2] |= {
        "nominal_interest_rate": "0.185",
        "loan_start_date": "20240115",
        "original_loan_amount": "1.234.567,50",
    }
    payments[0] |= {"installment_status": "Paid"}
    stack.upload("BANK001", "RETAIL", credits, payments)
    assert stack.sync()["status"] == "succeeded"
    rows = stack.rows()
    assert {row["nominal_interest_rate"] for row in rows} == {"0.185"}
    assert {row["loan_start_date"] for row in rows} == {"2024-01-15"}
    assert [row["loan_status_code"] for row in rows] == ["CLOSED", "ACTIVE", "ACTIVE"]
    assert rows[1]["insurance_included"] is False
    assert rows[2]["original_loan_amount"] == "1234567.5"


def test_unambiguous_separators_still_load(stack):
    credits, payments = portfolio("COMMERCIAL", 6)
    amounts = ["0.185", "785.08", "1.234,56", "1,234.56", "28370.125", "1.234.567"]
    for credit, amount in zip(credits, amounts, strict=True):
        credit["original_loan_amount"] = amount
    credits[0]["default_probability"] = "1.000"  # a probability has no thousands, so nothing is ambiguous
    stack.upload("BANK001", "COMMERCIAL", credits, payments)
    assert stack.sync(loan_type="COMMERCIAL")["error_count"] == 0
    rows = stack.rows(loan_type="COMMERCIAL")
    assert [Decimal(row["original_loan_amount"]) for row in rows] == [
        Decimal(value) for value in ("0.185", "785.08", "1234.56", "1234.56", "28370.125", "1234567")
    ]
    assert Decimal(rows[0]["default_probability"]) == 1


def test_text_survives_the_copy_format(stack):
    credits, payments = portfolio("RETAIL", 1)
    credits[0]["customer_id"] = r'a\N "x" \. ş'
    stack.upload("BANK001", "RETAIL", credits, payments)
    assert stack.sync()["status"] == "succeeded"
    assert stack.rows()[0]["customer_id"] == r'a\N "x" \. ş'


def test_error_in_the_middle_of_the_swap_rolls_everything_back(loaded, monkeypatch):
    before = loaded.rows(), loaded.rows(dataset="payments")

    def fail(*args):
        raise RuntimeError("power cut")

    monkeypatch.setattr(storage, "_write_profiles", fail)  # both partitions are already swapped at this point
    loaded.upload("BANK001", "RETAIL", *portfolio("RETAIL", 5, seed=2))
    run = loaded.sync()
    assert (run["status"], run["failure_code"]) == ("failed", "LOAD_FAILED")
    assert (loaded.rows(), loaded.rows(dataset="payments")) == before
    assert loaded.get("/api/data")["snapshot_version"] == 1
    assert staging_tables(loaded.conn) == 0

    monkeypatch.undo()
    assert loaded.sync()["status"] == "succeeded"
    assert len(loaded.rows()) == 5


def test_a_reader_delays_the_swap_but_never_sees_a_mix(loaded, monkeypatch):
    """The reader holds its lock across the swap attempt; the swap gives up and retries afterwards."""
    loaded.upload("BANK001", "RETAIL", *portfolio("RETAIL", 5, seed=2))
    versions = """SELECT
        (SELECT max(snapshot_version) FROM warehouse.credits WHERE tenant_id = 'BANK001' AND loan_type = 'RETAIL'),
        (SELECT max(snapshot_version) FROM warehouse.payments WHERE tenant_id = 'BANK001' AND loan_type = 'RETAIL')"""
    original, attempts = storage._swap, []
    with connect("api_user") as reader:
        reader.execute("SELECT set_config('app.tenant_id', 'BANK001', false)")
        reader.execute(versions)

        def swap(conn, dataset, snapshot):
            conn.execute("SET LOCAL lock_timeout = '50ms'")
            attempts.append(dataset)
            try:
                original(conn, dataset, snapshot)
            except psycopg.errors.LockNotAvailable:
                assert reader.execute(versions).fetchone() == (1, 1)
                reader.commit()
                raise

        monkeypatch.setattr(storage, "_swap", swap)
        assert loaded.sync()["status"] == "succeeded"
        assert attempts == ["credits", "credits", "payments"]
        reader.execute("SELECT set_config('app.tenant_id', 'BANK001', true)")
        assert reader.execute(versions).fetchone() == (2, 2)


def test_network_errors_are_retried_three_times(loaded, monkeypatch, tmp_path):
    calls, waits = [], []

    def metadata(*args):
        calls.append(args)
        raise BankError("BANK_UNREACHABLE", "down", retryable=True)

    monkeypatch.setattr(loaded.worker.bank, "metadata", metadata)
    loaded.request("POST", "/api/sync", json={"tenant_id": "BANK001", "loan_type": "RETAIL"})
    run = runs.claim(loaded.conn, "BANK001")
    assert run_sync(loaded.conn, loaded.worker.bank, run, tmp_path / "job", sleep=waits.append) == "failed"
    assert (len(calls), waits) == (3, [1, 2])
    assert loaded.request("GET", f"/api/sync/{run.id}").json()["failure_code"] == "BANK_UNREACHABLE"


def test_version_replaced_during_the_transfer_starts_over(loaded, monkeypatch):
    bank, download, versions = loaded.worker.bank, loaded.worker.bank.download, []

    def racing(tenant, loan_type, dataset, version, target):
        if not versions:  # two uploads push the offered version out before the download starts
            for seed in (3, 4):
                loaded.upload(tenant, loan_type, *portfolio("RETAIL", 7, seed=seed))
        versions.append(version)
        return download(tenant, loan_type, dataset, version, target)

    monkeypatch.setattr(bank, "download", racing)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    loaded.upload("BANK001", "RETAIL", *portfolio("RETAIL", 5, seed=2))
    assert loaded.sync()["status"] == "succeeded"
    assert versions == [2, 4, 4]
    assert len(loaded.rows()) == 7


def test_sync_without_bank_data_fails_with_a_clear_code(stack):
    assert stack.sync()["failure_code"] == "NO_DATA"


def test_poll_picks_up_new_versions_only(stack):
    assert stack.worker.poll(stack.conn) == 0
    stack.upload("BANK001", "RETAIL", *portfolio("RETAIL", 5))
    stack.upload("BANK002", "COMMERCIAL", *portfolio("COMMERCIAL", 5))
    assert stack.worker.poll(stack.conn) == 2
    assert stack.worker.poll(stack.conn) == 0  # already queued
    stack.drain()
    assert stack.worker.poll(stack.conn) == 0  # already loaded
    assert stack.get("/api/sync")["syncs"][0]["trigger"] == "poll"


def test_rejected_version_is_not_retried_by_the_poller(loaded):
    credits, payments = portfolio("RETAIL", 5, seed=2)
    loaded.upload("BANK001", "RETAIL", credits[:4], payments)
    assert loaded.worker.poll(loaded.conn) == 1
    loaded.drain()
    assert loaded.worker.poll(loaded.conn) == 0
    assert loaded.sync()["status"] == "rejected"  # by hand it is possible
    loaded.upload("BANK001", "RETAIL", credits, payments)
    assert loaded.worker.poll(loaded.conn) == 1


def test_bank_reset_to_a_lower_version_is_noticed(loaded):
    with loaded.conn.transaction():
        loaded.conn.execute("SELECT set_config('app.tenant_id', 'BANK001', true)")
        loaded.conn.execute("UPDATE warehouse.snapshots SET version = 9")
    assert loaded.worker.poll(loaded.conn) == 1


def test_two_sync_requests_at_once_create_one_job(loaded):
    barrier, results = threading.Barrier(8), []

    def post():
        barrier.wait()
        body = {"tenant_id": "BANK001", "loan_type": "RETAIL"}
        results.append(loaded.request("POST", "/api/sync", json=body).json())

    threads = [threading.Thread(target=post) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 8
    assert len({result["sync_id"] for result in results}) == 1
    assert sum(result["created"] for result in results) == 1


def test_interrupted_job_is_recovered_only_when_its_worker_is_gone(loaded):
    loaded.upload("BANK001", "RETAIL", *portfolio("RETAIL", 5, seed=2))
    loaded.request("POST", "/api/sync", json={"tenant_id": "BANK001", "loan_type": "RETAIL"})
    run = runs.claim(loaded.conn, "BANK001")
    loaded.conn.execute("CREATE TABLE warehouse.stg_credits_bank001_retail (x int)")

    def status():
        return loaded.request("GET", f"/api/sync/{run.id}").json()["status"]

    with loaded.worker.connect() as other, dataset_lock(other, "BANK001", "RETAIL") as locked:
        assert locked
        loaded.worker.recover(loaded.conn)
        assert (status(), staging_tables(loaded.conn)) == ("fetching", 1)
    loaded.worker.recover(loaded.conn)
    assert (status(), staging_tables(loaded.conn)) == ("queued", 0)
    loaded.drain()
    assert status() == "succeeded"


def test_job_that_keeps_crashing_is_given_up(loaded):
    loaded.request("POST", "/api/sync", json={"tenant_id": "BANK001", "loan_type": "RETAIL"})
    for _ in range(runs.MAX_CRASHES):
        run = runs.claim(loaded.conn, "BANK001")
        loaded.worker.recover(loaded.conn)
    assert loaded.request("GET", f"/api/sync/{run.id}").json()["failure_code"] == "WORKER_CRASHED"
