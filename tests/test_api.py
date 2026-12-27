import re

import pytest

from scripts.synthetic import portfolio

SCOPE = {"tenant_id": "BANK001", "loan_type": "RETAIL"}


@pytest.fixture
def loaded(stack):
    stack.upload("BANK001", "RETAIL", *portfolio("RETAIL", 25))
    assert stack.sync()["status"] == "succeeded"
    return stack


def test_every_route_except_healthz_needs_a_key(stack):
    from api.config.urls import urlpatterns

    paths = ["/" + re.sub(r"<uuid:\w+>", "00000000-0000-0000-0000-000000000000", str(p.pattern)) for p in urlpatterns]
    assert "/healthz" in paths and len(paths) >= 8
    for path in paths:
        for method in ("GET", "POST"):
            status = stack.request(method, path, tenant=None, params=SCOPE).status_code
            assert status == 401 or path == "/healthz", (method, path)
    assert stack.request("GET", "/healthz", tenant=None).status_code == 200
    assert stack.request("GET", "/api/unknown", tenant=None).status_code == 401


def test_key_decides_the_tenant(stack):
    assert stack.request("GET", "/api/me", "BANK003").json() == {"tenant_id": "BANK003"}


def test_wrong_key_is_rejected(stack):
    import httpx

    response = httpx.get(f"{stack.api_url}/api/data", params=SCOPE, headers={"X-API-Key": "test-api-BANK00"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


@pytest.mark.parametrize("path", ["/api/data", "/api/sync", "/api/profiling", "/api/validation", "/api/portfolio"])
def test_scope_is_checked(stack, path):
    def status(**params):
        return stack.request("GET", path, params=params).status_code

    assert status() == 400
    assert status(tenant_id="BANK001") == 400
    assert status(tenant_id="BANK001", loan_type="MORTGAGE") == 400
    other = stack.request("GET", path, params=SCOPE | {"tenant_id": "BANK002"})
    unknown = stack.request("GET", path, params=SCOPE | {"tenant_id": "BANK999"})
    assert other.status_code == unknown.status_code == 403
    assert other.json() == unknown.json()


def test_sync_of_another_tenant_is_403_and_its_id_is_404(loaded):
    response = loaded.request("POST", "/api/sync", "BANK002", json=SCOPE)
    assert response.status_code == 403
    sync_id = loaded.get("/api/sync")["syncs"][0]["sync_id"]
    assert loaded.request("GET", f"/api/sync/{sync_id}", "BANK001").status_code == 200
    assert loaded.request("GET", f"/api/sync/{sync_id}", "BANK002").status_code == 404


@pytest.mark.parametrize("body", [b"", b"[]", b"{", b"\xff"])
def test_unreadable_body(stack, body):
    response = stack.request("POST", "/api/sync", content=body)
    assert (response.status_code, response.json()["error"]["code"]) == (400, "INVALID_BODY")


def test_no_data_is_an_empty_list(stack):
    body = stack.get("/api/data")
    assert (body["rows"], body["snapshot_version"], body["total_rows"]) == ([], None, 0)


def test_pagination_returns_every_row_once(loaded):
    rows = loaded.rows(limit=7)
    assert len({row["loan_account_number"] for row in rows}) == 25
    payments = loaded.rows(dataset="payments", limit=7)
    keys = [(row["loan_account_number"], row["installment_number"]) for row in payments]
    assert len(set(keys)) == len(keys) and keys == sorted(keys)


def test_money_and_rates_are_strings(loaded):
    row = loaded.get("/api/data", limit=1)["rows"][0]
    assert isinstance(row["original_loan_amount"], str) and isinstance(row["nominal_interest_rate"], str)
    assert "sector_code" not in row  # COMMERCIAL only


def test_cursor_of_an_old_version_is_a_conflict(loaded):
    cursor = loaded.get("/api/data", limit=5)["next_cursor"]
    loaded.upload("BANK001", "RETAIL", *portfolio("RETAIL", 30, seed=2))
    assert loaded.sync()["status"] == "succeeded"
    response = loaded.request("GET", "/api/data", params=SCOPE | {"cursor": cursor})
    assert (response.status_code, response.json()["error"]["code"]) == (409, "DATA_CHANGED")


def test_bad_parameters(loaded):
    cursor = loaded.get("/api/data", limit=5)["next_cursor"]
    for params in (
        {"limit": "0"},
        {"limit": "1001"},
        {"limit": "-1"},
        {"limit": "abc"},
        {"limit": "²"},
        {"dataset": "tenants"},
        {"cursor": "garbage"},
        {"cursor": "W10="},
        {"cursor": "bnVsbA=="},
        {"cursor": "ş"},
        {"cursor": cursor, "dataset": "payments"},
    ):
        response = loaded.request("GET", "/api/data", params=SCOPE | params)
        assert response.status_code == 400, params
        assert set(response.json()["error"]) == {"code", "message"}


def test_wrong_method_and_unknown_path_use_the_error_format(stack):
    assert stack.request("DELETE", "/api/data").json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert stack.request("GET", "/api/nope").json()["error"]["code"] == "NOT_FOUND"


def test_queries_never_use_server_side_prepared_statements(stack):
    """A generic plan locks the partitions of all banks, see Architecture.md."""
    from django.db import connection

    with connection.cursor() as cursor:
        for _ in range(10):
            cursor.execute("SELECT count(*) FROM warehouse.credits WHERE tenant_id = %s", ["BANK001"])
        cursor.execute("SELECT count(*) FROM pg_prepared_statements")
        assert cursor.fetchone()[0] == 0
