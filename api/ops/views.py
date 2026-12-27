import base64
import binascii
import json
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from django.db import connection
from django.http import HttpResponse, JsonResponse
from psycopg import sql

from adapter.contracts import load_contract
from api.ops import http
from api.ops.http import ApiError
from api.ops.tenancy import fetch_dicts, tenant_cursor

RUN_COLUMNS = """id AS sync_id, tenant_id, loan_type, trigger, status, attempt, bank_version, credit_rows,
    payment_rows, error_count, warning_count, failure_code, failure_message, queued_at, started_at, finished_at"""
KEYS = {"credits": ["loan_account_number"], "payments": ["loan_account_number", "installment_number"]}


def healthz(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return JsonResponse({"status": "ok"})


def reply(body: dict, status: int = 200) -> HttpResponse:
    content = json.dumps(body, default=_plain, ensure_ascii=False, separators=(",", ":"))
    return HttpResponse(content, status=status, content_type="application/json")


def _plain(value):
    if isinstance(value, Decimal):
        return format(value, "f")  # a string: JSON numbers would become floats in the browser
    if isinstance(value, date | datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError(type(value).__name__)


def start_sync(request):
    scope = http.scope(request, http.json_body(request))
    params = [scope.tenant, scope.loan_type]
    with tenant_cursor(scope.tenant) as cursor:
        for _ in range(3):  # the active job can finish between the two statements
            cursor.execute(
                f"""INSERT INTO ops.sync_runs (tenant_id, loan_type, trigger) VALUES (%s, %s, 'manual')
                    ON CONFLICT DO NOTHING RETURNING {RUN_COLUMNS}""",  # noqa: S608 (constant)
                params,
            )
            if created := fetch_dicts(cursor):
                return reply(created[0] | {"created": True}, status=202)
            cursor.execute(
                f"""SELECT {RUN_COLUMNS} FROM ops.sync_runs WHERE tenant_id = %s AND loan_type = %s
                    AND status IN ('queued', 'fetching', 'validating', 'loading')""",  # noqa: S608 (constant)
                params,
            )
            if existing := fetch_dicts(cursor):
                return reply(existing[0] | {"created": False}, status=202)
    raise ApiError(409, "TRY_AGAIN", "the running sync has just finished, please try again")


def list_syncs(request):
    scope = http.scope(request, request.GET)
    with tenant_cursor(scope.tenant) as cursor:
        cursor.execute(
            f"""SELECT {RUN_COLUMNS} FROM ops.sync_runs WHERE tenant_id = %s AND loan_type = %s
                ORDER BY queued_at DESC, id LIMIT %s""",  # noqa: S608 (constant)
            [scope.tenant, scope.loan_type, http.limit(request.GET, default=20, maximum=100)],
        )
        syncs = fetch_dicts(cursor)
        return reply({"active": active_snapshot(cursor, scope), "syncs": syncs})


def get_sync(request, sync_id):
    with tenant_cursor(request.tenant) as cursor:
        cursor.execute(
            f"SELECT {RUN_COLUMNS} FROM ops.sync_runs WHERE tenant_id = %s AND id = %s",  # noqa: S608 (constant)
            [request.tenant, sync_id],
        )
        runs = fetch_dicts(cursor)
    if not runs:
        raise ApiError(404, "NOT_FOUND", "not found")
    return reply(runs[0])


def active_snapshot(cursor, scope: http.Scope) -> dict | None:
    cursor.execute(
        """SELECT version, sync_id, credit_rows, payment_rows, loaded_at FROM warehouse.snapshots
           WHERE tenant_id = %s AND loan_type = %s""",
        [scope.tenant, scope.loan_type],
    )
    rows = fetch_dicts(cursor)
    return rows[0] if rows else None


def get_data(request):
    scope = http.scope(request, request.GET)
    dataset = http.dataset(request.GET)
    limit = http.limit(request.GET, default=100, maximum=1000)
    keys = KEYS[dataset]
    expected_version, after = _read_cursor(request.GET.get("cursor"), dataset, scope.loan_type)

    columns = [column.name for column in load_contract(scope.loan_type, dataset).columns]
    query = sql.SQL("SELECT {columns} FROM {table} WHERE tenant_id = %s AND loan_type = %s").format(
        columns=sql.SQL(", ").join(map(sql.Identifier, columns)), table=sql.Identifier("warehouse", dataset)
    )
    key_list = sql.SQL(", ").join(map(sql.Identifier, keys))
    if after:
        placeholders = sql.SQL(", ").join([sql.Placeholder()] * len(keys))
        query += sql.SQL(" AND ({}) > ({})").format(key_list, placeholders)
    query += sql.SQL(" ORDER BY {} LIMIT %s").format(key_list)

    with tenant_cursor(scope.tenant) as cursor:
        # Rows first: this read locks the partition, so the version read next must belong to these rows.
        cursor.execute(query, [scope.tenant, scope.loan_type, *after, limit + 1])
        rows = fetch_dicts(cursor)
        active = active_snapshot(cursor, scope)
    version = active["version"] if active else None
    if after and version != expected_version:
        raise ApiError(409, "DATA_CHANGED", "a new version was loaded, start again from the first page")

    page, more = rows[:limit], len(rows) > limit
    return reply(
        {
            "tenant_id": scope.tenant,
            "loan_type": scope.loan_type,
            "dataset": dataset,
            "snapshot_version": version,
            "total_rows": active[f"{dataset[:-1]}_rows"] if active else 0,
            "columns": columns,
            "rows": page,
            "next_cursor": _write_cursor(version, dataset, scope.loan_type, page[-1], keys) if more else None,
        }
    )


def _write_cursor(version: int, dataset: str, loan_type: str, row: dict, keys: list[str]) -> str:
    return base64.urlsafe_b64encode(
        json.dumps([version, dataset, loan_type, *(row[key] for key in keys)]).encode()
    ).decode()


def _read_cursor(value: str | None, dataset: str, loan_type: str) -> tuple[int | None, list]:
    if not value:
        return None, []
    types = {"credits": [str], "payments": [str, int]}[dataset]
    try:
        version, *target = json.loads(base64.urlsafe_b64decode(value.encode()))
        after = target[2:]
        valid = target[:2] == [dataset, loan_type] and list(map(type, after)) == types and type(version) is int
        valid = valid and not any("\0" in part for part in after if isinstance(part, str))
    except binascii.Error, ValueError, TypeError:
        valid = False
    if not valid:
        raise ApiError(400, "INVALID_CURSOR", "the cursor does not belong to this request")
    return version, after
