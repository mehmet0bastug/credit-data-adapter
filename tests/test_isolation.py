import hashlib

import psycopg
import pytest

# No RLS by design: tenants is a public list for loader, api_keys is read before the tenant is known.
# api_user has no grant on either (checked below).
EXEMPT = {"ops.tenants", "ops.api_keys"}


def set_tenant(conn, tenant):
    conn.execute("SELECT set_config('app.tenant_id', %s, true)", [tenant])


def queue(conn, tenant):
    conn.execute("INSERT INTO ops.sync_runs (tenant_id, loan_type, trigger) VALUES (%s, 'RETAIL', 'manual')", [tenant])


def test_every_tenant_table_forces_rls(loader):
    rows = loader.execute(
        """SELECT c.relnamespace::regnamespace || '.' || c.relname, c.relrowsecurity AND c.relforcerowsecurity
           FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id'
           WHERE c.relkind IN ('r', 'p') AND c.relnamespace::regnamespace::text IN ('ops', 'warehouse')"""
    ).fetchall()
    assert len(rows) >= 2 * (1 + 3 + 6)
    assert {name for name, forced in rows if not forced} == EXEMPT


def test_api_user_has_no_special_rights(loader):
    flags = loader.execute(
        "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = 'api_user'"
    ).fetchone()
    assert flags == (False, False, False, False)
    readable = loader.execute(
        """SELECT c.relnamespace::regnamespace || '.' || c.relname FROM pg_class c
           WHERE c.relkind IN ('r', 'p') AND c.relnamespace::regnamespace::text IN ('ops', 'warehouse')
             AND has_table_privilege('api_user', c.oid, 'SELECT')"""
    ).fetchall()
    assert {name for (name,) in readable} == {
        "ops.sync_runs",
        "ops.sync_issue_counts",
        "ops.sync_issues",
        "ops.category_mappings",
        "warehouse.credits",
        "warehouse.payments",
        "warehouse.snapshots",
        "warehouse.profiles",
    }


@pytest.mark.parametrize("role", ["loader", "api_user"])
def test_rows_are_invisible_without_or_with_another_tenant(request, role):
    conn = request.getfixturevalue(role)
    set_tenant(conn, "BANK001")
    queue(conn, "BANK001")
    count = "SELECT count(*) FROM ops.sync_runs"  # deliberately no tenant filter
    assert conn.execute(count).fetchone() == (1,)
    set_tenant(conn, "BANK002")
    assert conn.execute(count).fetchone() == (0,)
    set_tenant(conn, "")
    assert conn.execute(count).fetchone() == (0,)


def test_cannot_write_for_another_tenant(api_user):
    set_tenant(api_user, "BANK001")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        queue(api_user, "BANK002")


def test_only_one_active_job_per_dataset(api_user):
    set_tenant(api_user, "BANK001")
    queue(api_user, "BANK001")
    with pytest.raises(psycopg.errors.UniqueViolation):
        queue(api_user, "BANK001")


def test_api_key_resolution(loader):
    digest = hashlib.sha256(b"demo-unit").hexdigest()
    loader.execute("INSERT INTO ops.api_keys VALUES (%s, 'BANK002', 'unit')", [digest])
    resolve = "SELECT ops.resolve_api_key(%s)"
    assert loader.execute(resolve, [digest]).fetchone() == ("BANK002",)
    assert loader.execute(resolve, ["0" * 64]).fetchone() == (None,)
    loader.execute("UPDATE ops.api_keys SET revoked_at = now()")
    assert loader.execute(resolve, [digest]).fetchone() == (None,)


def test_api_user_cannot_read_keys_directly(api_user):
    assert api_user.execute("SELECT ops.resolve_api_key('x')").fetchone() == (None,)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        api_user.execute("SELECT * FROM ops.api_keys")
