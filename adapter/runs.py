"""The job queue: rows in ops.sync_runs."""

from dataclasses import dataclass

import psycopg
from psycopg import sql

from adapter.client import Metadata
from adapter.db import tenant_transaction

ACTIVE = ("queued", "fetching", "validating", "loading")
MAX_CRASHES = 3
FAILED_RETRY_SECONDS = 300


@dataclass(frozen=True)
class Run:
    id: str
    tenant: str
    loan_type: str
    trigger: str


def tenants(conn: psycopg.Connection) -> list[str]:
    return [tenant for (tenant,) in conn.execute("SELECT tenant_id FROM ops.tenants ORDER BY tenant_id")]


def claim(conn: psycopg.Connection, tenant: str) -> Run | None:
    with tenant_transaction(conn, tenant):
        row = conn.execute(
            """UPDATE ops.sync_runs SET status = 'fetching', started_at = now(), attempt = attempt + 1
               WHERE tenant_id = %(tenant)s AND id = (
                   SELECT id FROM ops.sync_runs WHERE tenant_id = %(tenant)s AND status = 'queued'
                   ORDER BY queued_at LIMIT 1 FOR UPDATE SKIP LOCKED)
               RETURNING id::text, tenant_id, loan_type, trigger""",
            {"tenant": tenant},
        ).fetchone()
    return Run(*row) if row else None


def update(conn: psycopg.Connection, run: Run, **fields) -> None:
    assignments = sql.SQL(", ").join(
        sql.SQL("{} = {}").format(sql.Identifier(name), sql.Placeholder(name)) for name in fields
    )
    query = sql.SQL("UPDATE ops.sync_runs SET {} WHERE id = %(id)s AND tenant_id = %(tenant)s").format(assignments)
    with tenant_transaction(conn, run.tenant):
        conn.execute(query, fields | {"id": run.id, "tenant": run.tenant})


def finish(conn: psycopg.Connection, run: Run, status: str, **fields) -> None:
    with conn.transaction():
        update(conn, run, status=status, **fields)
        with tenant_transaction(conn, run.tenant):
            conn.execute(
                "UPDATE ops.sync_runs SET finished_at = now() WHERE id = %s AND tenant_id = %s",
                [run.id, run.tenant],
            )


def save_report(conn: psycopg.Connection, run: Run, report: dict) -> None:
    """Exact totals per code plus the capped details."""
    totals = {"ERROR": 0, "WARNING": 0}
    for count in report["counts"]:
        totals[count["severity"]] += count["total"]
    with tenant_transaction(conn, run.tenant), conn.cursor() as cursor:
        # A job that was requeued after a crash may have written its report already.
        for table in ("sync_issue_counts", "sync_issues"):
            query = sql.SQL("DELETE FROM {} WHERE sync_id = %s AND tenant_id = %s")
            cursor.execute(query.format(sql.Identifier("ops", table)), [run.id, run.tenant])
        cursor.executemany(
            """INSERT INTO ops.sync_issue_counts (sync_id, tenant_id, dataset, severity, code, total)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            [(run.id, run.tenant, c["dataset"], c["severity"], c["code"], c["total"]) for c in report["counts"]],
        )
        cursor.executemany(
            """INSERT INTO ops.sync_issues
                   (sync_id, tenant_id, dataset, severity, code, line, column_name, raw_value, message)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            [
                (run.id, run.tenant, i["dataset"], i["severity"], i["code"])
                + (i["line"], i["column"], i["raw_value"], i["message"])
                for i in report["issues"]
            ],
        )
        cursor.execute(
            """UPDATE ops.sync_runs SET credit_rows = %s, payment_rows = %s, error_count = %s, warning_count = %s
               WHERE id = %s AND tenant_id = %s""",
            [
                report["credit_rows"],
                report["payment_rows"],
                totals["ERROR"],
                totals["WARNING"],
                run.id,
                run.tenant,
            ],
        )


def active_version(conn: psycopg.Connection, tenant: str, loan_type: str) -> Metadata | None:
    with tenant_transaction(conn, tenant):
        row = conn.execute(
            "SELECT version, checksum FROM warehouse.snapshots WHERE tenant_id = %s AND loan_type = %s",
            [tenant, loan_type],
        ).fetchone()
    return Metadata(*row) if row else None


def enqueue_if_new(conn: psycopg.Connection, tenant: str, loan_type: str, offered: Metadata) -> bool:
    """Called by the poller. A rejected version waits for a new version or a manual sync."""
    if active_version(conn, tenant, loan_type) == offered:
        return False
    with tenant_transaction(conn, tenant):
        last = conn.execute(
            """SELECT status, bank_version, bank_checksum, finished_at > now() - make_interval(secs => %s)
               FROM ops.sync_runs WHERE tenant_id = %s AND loan_type = %s AND finished_at IS NOT NULL
               ORDER BY finished_at DESC LIMIT 1""",
            [FAILED_RETRY_SECONDS, tenant, loan_type],
        ).fetchone()
        if last:
            status, version, checksum, recent = last
            if status == "rejected" and Metadata(version, checksum) == offered:
                return False
            if status == "failed" and recent:
                return False
        created = conn.execute(
            """INSERT INTO ops.sync_runs (tenant_id, loan_type, trigger) VALUES (%s, %s, 'poll')
               ON CONFLICT DO NOTHING""",
            [tenant, loan_type],
        )
    return created.rowcount == 1


def recover(conn: psycopg.Connection, tenant: str, loan_type: str) -> None:
    """The caller holds the dataset lock, so an unfinished run has no living worker."""
    with tenant_transaction(conn, tenant):
        conn.execute(
            """UPDATE ops.sync_runs SET
                   status = CASE WHEN attempt >= %(max)s THEN 'failed' ELSE 'queued' END,
                   finished_at = CASE WHEN attempt >= %(max)s THEN now() END,
                   failure_code = CASE WHEN attempt >= %(max)s THEN 'WORKER_CRASHED' END,
                   failure_message = CASE WHEN attempt >= %(max)s THEN 'the worker stopped during this job' END
               WHERE tenant_id = %(tenant)s AND loan_type = %(loan_type)s
                 AND status IN ('fetching', 'validating', 'loading')""",
            {"max": MAX_CRASHES, "tenant": tenant, "loan_type": loan_type},
        )
