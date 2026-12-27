import base64
import binascii
import json
import re
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from django.conf import settings
from django.db import connection
from django.http import HttpResponse, JsonResponse
from psycopg import sql

from adapter.client import BankClient, BankError, UploadRejected
from adapter.contracts import load_contract
from api.ops import http
from api.ops.http import ApiError
from api.ops.portfolio import portfolio
from api.ops.tenancy import fetch_dicts, tenant_cursor

RUN_COLUMNS = """id AS sync_id, tenant_id, loan_type, trigger, status, attempt, bank_version, credit_rows,
    payment_rows, error_count, warning_count, failure_code, failure_message, queued_at, started_at, finished_at"""
MAX_FILE_BYTES = 250 * 1024 * 1024  # per file, as in the bank service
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


def me(request):
    """Lets the web app show which bank a key belongs to."""
    return reply({"tenant_id": request.tenant})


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


def get_profiling(request):
    scope = http.scope(request, request.GET)
    dataset = http.dataset(request.GET)
    with tenant_cursor(scope.tenant) as cursor:
        # One statement, so the version and its profile always belong together.
        cursor.execute(
            """SELECT s.version, p.column_name, p.role, p.row_count, p.null_count, p.distinct_count, p.min_value,
                      p.max_value, p.avg_value, p.stddev_value, p.top_value, p.top_count
               FROM warehouse.snapshots s JOIN warehouse.profiles p USING (tenant_id, loan_type)
               WHERE s.tenant_id = %s AND s.loan_type = %s AND p.dataset = %s ORDER BY p.position""",
            [scope.tenant, scope.loan_type, dataset],
        )
        columns = fetch_dicts(cursor)
    versions = [column.pop("version") for column in columns]
    for column in columns:
        column["null_ratio"] = column["null_count"] / column["row_count"] if column["row_count"] else 0
    return reply(
        {
            "tenant_id": scope.tenant,
            "loan_type": scope.loan_type,
            "dataset": dataset,
            "snapshot_version": versions[0] if versions else None,
            "row_count": columns[0]["row_count"] if columns else 0,
            "columns": columns,
        }
    )


def get_validation(request):
    """The report of one run: by default the latest one that reached validation, accepted or not."""
    scope = http.scope(request, request.GET)
    sync_id = http.optional_uuid(request.GET, "sync_id")
    severity = http.choice(request.GET, "severity", ("ERROR", "WARNING"))
    dataset = http.choice(request.GET, "dataset", ("credits", "payments"))
    code = request.GET.get("code") or None
    if code and not re.fullmatch(r"[A-Z_]{1,50}", code):
        raise ApiError(400, "INVALID_PARAMETER", "code must be an issue code such as INVALID_DATE")
    limit = http.limit(request.GET, default=200, maximum=1000)

    with tenant_cursor(scope.tenant) as cursor:
        cursor.execute(
            f"""SELECT {RUN_COLUMNS} FROM ops.sync_runs
                WHERE tenant_id = %(tenant)s AND loan_type = %(loan_type)s
                  AND CASE WHEN %(sync_id)s::uuid IS NULL THEN status IN ('succeeded', 'rejected')
                           ELSE id = %(sync_id)s::uuid END
                ORDER BY queued_at DESC LIMIT 1""",  # noqa: S608 (constant)
            {"tenant": scope.tenant, "loan_type": scope.loan_type, "sync_id": sync_id},
        )
        runs = fetch_dicts(cursor)
        active = active_snapshot(cursor, scope)
        if not runs:
            if sync_id:
                raise ApiError(404, "NOT_FOUND", "not found")
            return reply({"sync": None, "active": active, "counts": [], "issues": []})
        key = {"tenant": scope.tenant, "sync_id": runs[0]["sync_id"]}
        cursor.execute(
            """SELECT dataset, severity, code, total FROM ops.sync_issue_counts
               WHERE tenant_id = %(tenant)s AND sync_id = %(sync_id)s ORDER BY severity, total DESC, dataset, code""",
            key,
        )
        counts = fetch_dicts(cursor)
        cursor.execute(
            """SELECT dataset, severity, code, line, column_name, raw_value, message FROM ops.sync_issues
               WHERE tenant_id = %(tenant)s AND sync_id = %(sync_id)s
                 AND (%(severity)s::text IS NULL OR severity = %(severity)s)
                 AND (%(dataset)s::text IS NULL OR dataset = %(dataset)s)
                 AND (%(code)s::text IS NULL OR code = %(code)s)
               ORDER BY id LIMIT %(limit)s""",
            key | {"severity": severity, "dataset": dataset, "code": code, "limit": limit},
        )
        return reply({"sync": runs[0], "active": active, "counts": counts, "issues": fetch_dicts(cursor)})


def get_portfolio(request):
    scope = http.scope(request, request.GET)
    with tenant_cursor(scope.tenant) as cursor:
        body = portfolio(cursor, scope)
        active = active_snapshot(cursor, scope)
    header = {"tenant_id": scope.tenant, "loan_type": scope.loan_type}
    return reply(header | {"snapshot_version": active["version"] if active else None} | body)


def get_mappings(request):
    """What the LLM decided for this tenant. Not per loan type: both share the status columns."""
    http.check_tenant(request, request.GET)
    with tenant_cursor(request.tenant) as cursor:
        cursor.execute(
            """SELECT field, raw_value, code, model, prompt_version, created_at FROM ops.category_mappings
               WHERE tenant_id = %s ORDER BY id DESC LIMIT %s""",
            [request.tenant, http.limit(request.GET, default=200, maximum=1000)],
        )
        return reply({"tenant_id": request.tenant, "mappings": fetch_dicts(cursor)})


def upload(request):
    """Passes the files on to the bank. They go through a temporary file, never through memory."""
    if int(request.headers.get("Content-Length") or 0) > 2 * MAX_FILE_BYTES + (1 << 20):
        raise ApiError(413, "FILE_TOO_LARGE", "a file may have at most 250 MB")
    scope = http.scope(request, request.POST)
    mode = http.choice(request.POST, "mode", ("full", "update"), default="full")
    files = {name: request.FILES[name] for name in ("credits", "payments") if name in request.FILES}
    if not files or (mode == "full" and len(files) < 2):
        raise ApiError(400, "MISSING_FILE", "a full upload needs credits and payments, an update at least one of them")
    if any(file.size > MAX_FILE_BYTES for file in files.values()):
        raise ApiError(413, "FILE_TOO_LARGE", "a file may have at most 250 MB")
    bank = BankClient(settings.BANK_URL, settings.BANK_KEYS)
    try:
        return reply(bank.upload(scope.tenant, scope.loan_type, mode, files), status=201)
    except UploadRejected as error:
        raise ApiError(422, "BANK_REJECTED_FILE", error.message) from error
    except BankError as error:
        raise ApiError(502, error.code, error.message) from error
