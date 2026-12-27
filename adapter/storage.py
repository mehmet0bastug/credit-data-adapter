"""Warehouse loading: COPY into staging tables, then swap them in with one short transaction."""

import logging
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import sql

from adapter.contracts import DATASETS, load_contract
from adapter.db import tenant_transaction
from adapter.profiling import profile_table

log = logging.getLogger(__name__)
SWAP_ATTEMPTS = 5
CHUNK = 1 << 20


class LoadError(Exception):
    pass


@dataclass(frozen=True)
class Snapshot:
    tenant: str
    loan_type: str
    version: int
    checksum: str
    sync_id: str
    rows: dict[str, int]  # per dataset, as counted by the Rust core


def _table(name: str) -> sql.Identifier:
    return sql.Identifier("warehouse", name)


def _names(dataset: str, tenant: str, loan_type: str) -> tuple[str, str, str]:
    branch = f"{dataset}_{tenant.lower()}"
    leaf = f"{branch}_{loan_type.lower()}"
    return branch, leaf, f"stg_{leaf}"


def drop_staging(conn: psycopg.Connection, tenant: str, loan_type: str) -> None:
    for dataset in DATASETS:
        staging = _names(dataset, tenant, loan_type)[2]
        conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(_table(staging)))


def load_staging(conn: psycopg.Connection, snapshot: Snapshot, workdir: Path) -> dict[str, list[dict]]:
    """Fills, indexes and profiles the staging tables. Readers are not affected. Returns the profiles."""
    drop_staging(conn, snapshot.tenant, snapshot.loan_type)
    profiles = {}
    for dataset in DATASETS:
        staging = _table(_names(dataset, snapshot.tenant, snapshot.loan_type)[2])
        contract = load_contract(snapshot.loan_type, dataset)
        conn.execute(sql.SQL("CREATE TABLE {} (LIKE {} INCLUDING DEFAULTS)").format(staging, _table(dataset)))
        columns = ["tenant_id", "loan_type", "snapshot_version", *(c.name for c in contract.columns)]
        copy_sql = sql.SQL("COPY {} ({}) FROM STDIN").format(staging, sql.SQL(", ").join(map(sql.Identifier, columns)))
        with conn.cursor() as cursor:
            with (workdir / f"{dataset}.copy").open("rb") as file, cursor.copy(copy_sql) as copy:
                while chunk := file.read(CHUNK):
                    copy.write(chunk)
            if cursor.rowcount != snapshot.rows[dataset]:
                raise LoadError(f"{dataset}: loaded {cursor.rowcount} of {snapshot.rows[dataset]} rows")
        keys = ["tenant_id", "loan_type", "loan_account_number"]
        keys += ["installment_number"] if dataset == "payments" else []
        # The CHECK lets ATTACH skip its table scan, which would run under an exclusive lock.
        conn.execute(
            sql.SQL(
                "ALTER TABLE {} ADD PRIMARY KEY ({}), ADD CONSTRAINT leaf CHECK (tenant_id = {} AND loan_type = {})"
            ).format(
                staging,
                sql.SQL(", ").join(map(sql.Identifier, keys)),
                sql.Literal(snapshot.tenant),
                sql.Literal(snapshot.loan_type),
            )
        )
        conn.execute(sql.SQL("ANALYZE {}").format(staging))
        profiles[dataset] = profile_table(conn, staging, contract)
        # Last, because from here on even the owner sees no rows except through the parent table.
        conn.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY, FORCE ROW LEVEL SECURITY").format(staging))
    return profiles


def publish(conn: psycopg.Connection, snapshot: Snapshot, profiles: dict[str, list[dict]]) -> None:
    """Replaces the old version. Data, profile, active version and run status change together or not at all."""
    for attempt in range(1, SWAP_ATTEMPTS + 1):
        try:
            with tenant_transaction(conn, snapshot.tenant):
                conn.execute("SET LOCAL lock_timeout = '5s'")
                for dataset in DATASETS:  # always credits first: a fixed order prevents deadlocks
                    _swap(conn, dataset, snapshot)
                _write_snapshot(conn, snapshot)
                _write_profiles(conn, snapshot, profiles)
                _finish_run(conn, snapshot)
            return
        except psycopg.errors.LockNotAvailable, psycopg.errors.DeadlockDetected:
            log.warning("swap lock timeout sync_id=%s attempt=%s", snapshot.sync_id, attempt)
            if attempt == SWAP_ATTEMPTS:
                raise LoadError("readers kept the table locked, the swap was not possible") from None


def _swap(conn: psycopg.Connection, dataset: str, snapshot: Snapshot) -> None:
    branch, leaf, staging = _names(dataset, snapshot.tenant, snapshot.loan_type)
    names = {"branch": _table(branch), "leaf": _table(leaf), "staging": _table(staging)}
    for statement in (
        sql.SQL("ALTER TABLE {branch} DETACH PARTITION {leaf}").format(**names),
        sql.SQL("DROP TABLE {leaf}").format(**names),
        sql.SQL("ALTER TABLE {staging} RENAME TO {name}").format(name=sql.Identifier(leaf), **names),
        sql.SQL("ALTER TABLE {branch} ATTACH PARTITION {leaf} FOR VALUES IN ({kind})").format(
            kind=sql.Literal(snapshot.loan_type), **names
        ),
    ):
        conn.execute(statement)


def _write_snapshot(conn: psycopg.Connection, snapshot: Snapshot) -> None:
    conn.execute(
        """INSERT INTO warehouse.snapshots
               (tenant_id, loan_type, version, checksum, sync_id, credit_rows, payment_rows)
           VALUES (%s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (tenant_id, loan_type) DO UPDATE SET
               version = excluded.version, checksum = excluded.checksum, sync_id = excluded.sync_id,
               credit_rows = excluded.credit_rows, payment_rows = excluded.payment_rows, loaded_at = now()""",
        [
            snapshot.tenant,
            snapshot.loan_type,
            snapshot.version,
            snapshot.checksum,
            snapshot.sync_id,
            snapshot.rows["credits"],
            snapshot.rows["payments"],
        ],
    )


def _write_profiles(conn: psycopg.Connection, snapshot: Snapshot, profiles: dict[str, list[dict]]) -> None:
    key = {"tenant_id": snapshot.tenant, "loan_type": snapshot.loan_type}
    conn.execute("DELETE FROM warehouse.profiles WHERE tenant_id = %(tenant_id)s AND loan_type = %(loan_type)s", key)
    rows = [key | {"dataset": dataset} | profile for dataset, items in profiles.items() for profile in items]
    columns = list(rows[0])
    insert = sql.SQL("INSERT INTO warehouse.profiles ({}) VALUES ({})").format(
        sql.SQL(", ").join(map(sql.Identifier, columns)), sql.SQL(", ").join(map(sql.Placeholder, columns))
    )
    with conn.cursor() as cursor:
        cursor.executemany(insert, rows)


def _finish_run(conn: psycopg.Connection, snapshot: Snapshot) -> None:
    conn.execute(
        """UPDATE ops.sync_runs SET status = 'succeeded', finished_at = now()
           WHERE id = %s AND tenant_id = %s""",
        [snapshot.sync_id, snapshot.tenant],
    )
