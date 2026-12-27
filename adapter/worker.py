"""The worker loop: poll the banks for new versions, then work off the queue one job at a time."""

import logging
import shutil
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg

from adapter import runs, storage
from adapter.client import BankClient, BankError
from adapter.contracts import LOAN_TYPES
from adapter.llm import CategoryMapper
from adapter.pipeline import run_sync

log = logging.getLogger(__name__)
IDLE_SECONDS = 1.0


class Worker:
    def __init__(
        self,
        conninfo: str,
        bank: BankClient,
        workdir: Path,
        poll_seconds: float = 15,
        mapper: CategoryMapper | None = None,
    ):
        self.conninfo = conninfo
        self.bank = bank
        self.workdir = workdir
        self.poll_seconds = poll_seconds
        self.mapper = mapper

    def run_forever(self, stop: threading.Event) -> None:
        with self.connect() as conn:
            self.recover(conn)
            next_poll = 0.0
            while not stop.is_set():
                if time.monotonic() >= next_poll:
                    self.poll(conn)
                    next_poll = time.monotonic() + self.poll_seconds
                if not self.work(conn):
                    stop.wait(IDLE_SECONDS)

    def connect(self) -> psycopg.Connection:
        return psycopg.connect(self.conninfo, autocommit=True, application_name="sync-worker")

    def poll(self, conn: psycopg.Connection) -> int:
        """Queues a job for every dataset whose bank version is new. Returns how many were queued."""
        queued = 0
        for tenant in runs.tenants(conn):
            for loan_type in LOAN_TYPES:
                try:
                    offered = self.bank.metadata(tenant, loan_type)
                except BankError as error:
                    log.warning("poll failed tenant=%s loan_type=%s code=%s", tenant, loan_type, error.code)
                    continue
                if offered and runs.enqueue_if_new(conn, tenant, loan_type, offered):
                    queued += 1
        return queued

    def work(self, conn: psycopg.Connection) -> int:
        """At most one job per tenant and round, so one busy bank cannot starve the others."""
        done = 0
        for tenant in runs.tenants(conn):
            run = runs.claim(conn, tenant)
            if run is None:
                continue
            with dataset_lock(conn, run.tenant, run.loan_type) as locked:
                if locked:
                    run_sync(conn, self.bank, run, self._dir(run.tenant, run.loan_type), self.mapper)
                    done += 1
                else:
                    # Only possible if a second worker is running; that worker will finish its job first.
                    runs.update(conn, run, status="queued")
        return done

    def recover(self, conn: psycopg.Connection) -> None:
        """After a crash the lock is free: requeue the job, remove staging tables and temporary files."""
        for tenant in runs.tenants(conn):
            for loan_type in LOAN_TYPES:
                with dataset_lock(conn, tenant, loan_type) as locked:
                    if locked:
                        runs.recover(conn, tenant, loan_type)
                        storage.drop_staging(conn, tenant, loan_type)
                        shutil.rmtree(self._dir(tenant, loan_type), ignore_errors=True)

    def _dir(self, tenant: str, loan_type: str) -> Path:
        return self.workdir / f"{tenant}_{loan_type}"


@contextmanager
def dataset_lock(conn: psycopg.Connection, tenant: str, loan_type: str) -> Iterator[bool]:
    """Session-level advisory lock: Postgres releases it by itself when the worker dies."""
    key = f"sync:{tenant}:{loan_type}"
    locked = conn.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", [key]).fetchone()[0]
    try:
        yield locked
    finally:
        if locked:
            conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", [key])
