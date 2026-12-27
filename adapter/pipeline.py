"""One sync job from start to finish. No HTTP call happens inside a database transaction."""

import logging
import shutil
import time
from collections.abc import Callable
from pathlib import Path

import psycopg

from adapter import core, runs, storage
from adapter.client import BankClient, BankError, Metadata, with_retries
from adapter.contracts import DATASETS, load_contract
from adapter.llm import CategoryMapper
from adapter.runs import Run

log = logging.getLogger(__name__)


def run_sync(
    conn: psycopg.Connection,
    bank: BankClient,
    run: Run,
    workdir: Path,
    mapper: CategoryMapper | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Returns the final status. `conn` is in autocommit mode."""
    started = time.monotonic()
    try:
        status = _run(conn, bank, run, workdir, mapper, sleep)
    except BankError as error:
        status = "failed"
        runs.finish(conn, run, status, failure_code=error.code, failure_message=error.message)
    except Exception as error:
        # The type is enough for the log line: messages can contain row values.
        log.error("sync crashed sync_id=%s error=%s", run.id, type(error).__name__)
        status = "failed"
        message = str(error) if isinstance(error, storage.LoadError) else "unexpected error, see the worker log"
        runs.finish(conn, run, status, failure_code="LOAD_FAILED", failure_message=message)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    seconds = time.monotonic() - started
    log.info("sync finished sync_id=%s tenant=%s status=%s seconds=%.1f", run.id, run.tenant, status, seconds)
    return status


def _run(
    conn: psycopg.Connection,
    bank: BankClient,
    run: Run,
    workdir: Path,
    mapper: CategoryMapper | None,
    sleep: Callable[[float], None],
) -> str:
    shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True)

    active = runs.active_version(conn, run.tenant, run.loan_type)
    offered = with_retries(lambda: _fetch(bank, run, active, workdir), sleep)
    runs.update(conn, run, bank_version=offered.version, bank_checksum=offered.checksum)
    if offered == active:
        runs.finish(conn, run, "no_change")
        return "no_change"

    runs.update(conn, run, status="validating")
    report = core.process(run.tenant, run.loan_type, offered.version, workdir)
    if mapper and only_unknown_categories(report):
        codes = category_codes(run.loan_type)
        if solved := mapper.resolve(conn, run.tenant, report["unknown_values"], codes):
            report = core.process(run.tenant, run.loan_type, offered.version, workdir, solved)
    runs.save_report(conn, run, report)
    if report["has_errors"]:
        runs.finish(conn, run, "rejected")
        return "rejected"

    runs.update(conn, run, status="loading")
    snapshot = storage.Snapshot(
        tenant=run.tenant,
        loan_type=run.loan_type,
        version=offered.version,
        checksum=offered.checksum,
        sync_id=run.id,
        rows={"credits": report["credit_rows"], "payments": report["payment_rows"]},
    )
    try:
        profiles = storage.load_staging(conn, snapshot, workdir)
        storage.publish(conn, snapshot, profiles)
    except Exception:
        storage.drop_staging(conn, run.tenant, run.loan_type)
        raise
    return "succeeded"


def _fetch(bank: BankClient, run: Run, active: Metadata | None, workdir: Path) -> Metadata:
    """Metadata and both files of the same version. Retried as a whole, because a version can disappear."""
    offered = bank.metadata(run.tenant, run.loan_type)
    if offered is None:
        raise BankError("NO_DATA", "the bank has no data for this dataset", retryable=False)
    # != and not >: the numbers restart when a bank is reset.
    if offered != active:
        for dataset in DATASETS:
            target = workdir / f"{dataset}.ndjson"
            bank.download(run.tenant, run.loan_type, dataset, offered.version, target)
    return offered


def only_unknown_categories(report: dict) -> bool:
    """With any other error the version is rejected anyway, so there is no reason to send values out."""
    return {count["code"] for count in report["counts"] if count["severity"] == "ERROR"} == {"UNKNOWN_CATEGORY"}


def category_codes(loan_type: str) -> dict[str, set[str]]:
    """Column -> allowed codes, from the contracts."""
    contracts = [load_contract(loan_type, dataset) for dataset in DATASETS]
    return {column: set(codes) for contract in contracts for column, codes in contract.categories.items()}
