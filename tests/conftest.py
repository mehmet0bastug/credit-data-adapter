"""Tests run against a real Postgres, in a throwaway database next to the demo one."""

import os
import socketserver
import subprocess
import sys
import threading
import wsgiref.simple_server
from dataclasses import dataclass
from pathlib import Path

import httpx
import psycopg
import pytest
import uvicorn
from psycopg import sql
from psycopg.conninfo import make_conninfo

from adapter.client import BankClient
from adapter.worker import Worker
from external_bank.main import create_app
from scripts.synthetic import to_csv

ROOT = Path(__file__).resolve().parent.parent
# pytest-xdist runs the tests in parallel processes; each gets its own database.
TEST_DB = f"credit_test_{os.environ.get('PYTEST_XDIST_WORKER', 'main')}"
SERVER = {"host": os.environ.get("DB_HOST", "127.0.0.1"), "port": os.environ.get("DB_PORT", "55432")}
PASSWORDS = {
    "postgres": os.environ.get("POSTGRES_PASSWORD", "demo-postgres"),
    "loader": os.environ.get("LOADER_PASSWORD", "demo-loader"),
    "api_user": os.environ.get("API_DB_PASSWORD", "demo-api"),
}
TENANTS = ("BANK001", "BANK002", "BANK003")
BANK_KEYS = {tenant: f"test-bank-{tenant}" for tenant in TENANTS}
API_KEYS = {tenant: f"test-api-{tenant}" for tenant in TENANTS}


def conninfo(user: str) -> str:
    return make_conninfo(**SERVER, user=user, password=PASSWORDS[user], dbname=TEST_DB)


def connect(user: str, dbname: str = TEST_DB, **kwargs) -> psycopg.Connection:
    return psycopg.connect(**SERVER, user=user, password=PASSWORDS[user], dbname=dbname, **kwargs)


@pytest.fixture(scope="session")
def database():
    name = sql.Identifier(TEST_DB)
    with connect("postgres", "postgres", autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(name))
    with connect("postgres") as conn:
        conn.execute((ROOT / "docker/db/schemas.sql").read_text())
    env = os.environ | {
        "DB_HOST": SERVER["host"],
        "DB_PORT": SERVER["port"],
        "DB_NAME": TEST_DB,
        "DB_USER": "loader",
        "DB_PASSWORD": PASSWORDS["loader"],
        "DJANGO_SECRET_KEY": "test-only",
        "API_KEYS": ",".join(f"{tenant}:{key}" for tenant, key in API_KEYS.items()),
    }
    for command in (["migrate", "--noinput", "-v0"], ["seed_api_keys"]):
        subprocess.run([sys.executable, "-m", "api.manage", *command], check=True, env=env, cwd=ROOT)
    return TEST_DB


@pytest.fixture
def loader(database):
    with connect("loader") as conn:
        yield conn
        conn.rollback()


@pytest.fixture
def api_user(database):
    with connect("api_user") as conn:
        yield conn
        conn.rollback()


class _Quiet(wsgiref.simple_server.WSGIRequestHandler):
    def log_message(self, *args):
        pass


class _ThreadingServer(socketserver.ThreadingMixIn, wsgiref.simple_server.WSGIServer):
    daemon_threads = True
    request_queue_size = 64  # the default of 5 resets connections in the concurrency test


@pytest.fixture(scope="session")
def api_url(database):
    """The real Django app behind a real HTTP server, connected as api_user."""
    os.environ |= {
        "DJANGO_SETTINGS_MODULE": "api.config.settings",
        "DJANGO_SECRET_KEY": "test-only",
        "DB_HOST": SERVER["host"],
        "DB_PORT": SERVER["port"],
        "DB_NAME": TEST_DB,
        "DB_USER": "api_user",
        "DB_PASSWORD": PASSWORDS["api_user"],
    }
    from api.config.wsgi import application

    server = wsgiref.simple_server.make_server(
        "127.0.0.1", 0, application, server_class=_ThreadingServer, handler_class=_Quiet
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def bank_url(tmp_path):
    config = uvicorn.Config(create_app(tmp_path / "bank", BANK_KEYS), port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive(), "the bank did not start"
        thread.join(0.005)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join()


@dataclass
class Stack:
    """Bank, worker and API, driven the way real clients do it: over HTTP."""

    bank_url: str
    api_url: str
    worker: Worker
    conn: psycopg.Connection

    def upload(self, tenant, loan_type, credits=None, payments=None, mode="upload"):
        files = {"credits": credits, "payments": payments}
        files = {k: to_csv(v) if isinstance(v, list) else v for k, v in files.items() if v is not None}
        response = httpx.post(
            f"{self.bank_url}/v1/{tenant}/{loan_type}/{mode}",
            files={name: (f"{name}.csv", content) for name, content in files.items()},
            headers={"X-Bank-Key": BANK_KEYS[tenant]},
        )
        response.raise_for_status()
        return response.json()

    def request(self, method, path, tenant="BANK001", **kwargs):
        headers = {"X-API-Key": API_KEYS[tenant]} if tenant else {}
        return httpx.request(method, f"{self.api_url}{path}", headers=headers, **kwargs)

    def get(self, path, tenant="BANK001", loan_type="RETAIL", **params):
        response = self.request("GET", path, tenant, params={"tenant_id": tenant, "loan_type": loan_type} | params)
        assert response.status_code == 200, response.text
        return response.json()

    def sync(self, tenant="BANK001", loan_type="RETAIL"):
        """POST /api/sync, let the worker finish the queue, return the final run."""
        body = {"tenant_id": tenant, "loan_type": loan_type}
        response = self.request("POST", "/api/sync", tenant, json=body)
        assert response.status_code == 202, response.text
        self.drain()
        return self.request("GET", f"/api/sync/{response.json()['sync_id']}", tenant).json()

    def drain(self):
        while self.worker.work(self.conn):
            pass

    def rows(self, tenant="BANK001", loan_type="RETAIL", dataset="credits", limit=1000):
        """All rows through the paginated API."""
        rows, cursor = [], None
        while True:
            params = {"dataset": dataset, "limit": limit} | ({"cursor": cursor} if cursor else {})
            page = self.get("/api/data", tenant, loan_type, **params)
            rows += page["rows"]
            cursor = page["next_cursor"]
            if cursor is None:
                assert len(rows) == page["total_rows"]
                return rows


@pytest.fixture
def stack(api_url, bank_url, tmp_path):
    from django.conf import settings

    settings.BANK_URL, settings.BANK_KEYS = bank_url, BANK_KEYS
    worker = Worker(conninfo("loader"), BankClient(bank_url, BANK_KEYS), tmp_path / "work")
    with worker.connect() as conn:
        conn.execute(
            """TRUNCATE ops.sync_runs, ops.sync_issues, ops.sync_issue_counts, ops.category_mappings, warehouse.credits,
                        warehouse.payments, warehouse.snapshots, warehouse.profiles"""
        )
        yield Stack(bank_url, api_url, worker, conn)
