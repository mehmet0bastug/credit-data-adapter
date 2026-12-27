from collections.abc import Iterator
from contextlib import contextmanager

from django.db import connection, transaction


@contextmanager
def tenant_cursor(tenant: str) -> Iterator:
    """The only way views reach tenant data.

    RLS sees `app.tenant_id` until the transaction ends, so results must be fetched inside the block.
    Every query must still filter on tenant_id and loan_type: with RLS alone Postgres locks all
    partitions, and one bank's reads would block another bank's sync. Django does not use server-side
    prepared statements by default; keep it that way, a generic plan has the same locking problem.
    """
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.tenant_id', %s, true)", [tenant])
        yield cursor


def fetch_dicts(cursor) -> list[dict]:
    names = [column.name for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
