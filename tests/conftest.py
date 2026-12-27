"""Tests run against a real Postgres, in a throwaway database next to the demo one."""

import os
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

ROOT = Path(__file__).resolve().parent.parent
TEST_DB = "credit_test"
SERVER = {"host": os.environ.get("DB_HOST", "127.0.0.1"), "port": os.environ.get("DB_PORT", "55432")}
PASSWORDS = {
    "postgres": os.environ.get("POSTGRES_PASSWORD", "demo-postgres"),
    "loader": os.environ.get("LOADER_PASSWORD", "demo-loader"),
    "api_user": os.environ.get("API_DB_PASSWORD", "demo-api"),
}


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
    }
    subprocess.run(
        [sys.executable, "-m", "api.manage", "migrate", "--noinput"], check=True, env=env, cwd=ROOT
    )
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
