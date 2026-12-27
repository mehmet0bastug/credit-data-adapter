from collections.abc import Iterator
from contextlib import contextmanager

import psycopg


@contextmanager
def tenant_transaction(conn: psycopg.Connection, tenant: str) -> Iterator[psycopg.Connection]:
    """The only way the worker reads or writes tenant data: RLS sees `app.tenant_id` until commit."""
    with conn.transaction():
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", [tenant])
        yield conn
