"""Simulated bank. A separate system: it must not import anything from adapter or api."""

import csv
import hmac
import json
import os
from collections.abc import Iterator
from enum import StrEnum
from itertools import batched
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse

from external_bank.store import BankError, Store

MAX_FILE_BYTES = 250 * 1024 * 1024
ROWS_PER_CHUNK = 1000


class LoanType(StrEnum):
    RETAIL = "RETAIL"
    COMMERCIAL = "COMMERCIAL"


class Dataset(StrEnum):
    credits = "credits"
    payments = "payments"


def create_app(root: Path, keys: dict[str, str]) -> FastAPI:
    app = FastAPI(title="External bank (simulation)")
    store = Store(root)

    def bank(tenant: str, x_bank_key: Annotated[str, Header()] = "") -> str:
        expected = keys.get(tenant, "")
        if not expected or not hmac.compare_digest(expected.encode(), x_bank_key.encode()):
            raise BankError(401, "invalid bank key")
        return tenant

    Bank = Annotated[str, Depends(bank)]

    @app.exception_handler(BankError)
    def bank_error(request: Request, error: BankError):
        return JSONResponse({"error": error.message}, status_code=error.status)

    @app.exception_handler(csv.Error)
    def csv_error(request: Request, error: csv.Error):
        return JSONResponse({"error": "the file is not a readable CSV"}, status_code=422)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.post("/v1/{tenant}/{loan_type}/upload", status_code=201)
    def upload(tenant: Bank, loan_type: LoanType, credits: UploadFile, payments: UploadFile):
        return store.replace(tenant, loan_type, _files(credits=credits, payments=payments))

    @app.post("/v1/{tenant}/{loan_type}/update", status_code=201)
    def update(
        tenant: Bank,
        loan_type: LoanType,
        credits: UploadFile | None = None,
        payments: UploadFile | None = None,
    ):
        return store.update(tenant, loan_type, _files(credits=credits, payments=payments))

    @app.get("/v1/{tenant}/{loan_type}/metadata")
    def metadata(tenant: Bank, loan_type: LoanType):
        return store.current(tenant, loan_type)

    @app.get("/v1/{tenant}/{loan_type}/{dataset}")
    def rows(tenant: Bank, loan_type: LoanType, dataset: Dataset, request: Request, version: int | None = None):
        found, header, rows = store.open_rows(tenant, loan_type, dataset, version)
        if "application/x-ndjson" in request.headers.get("accept", ""):
            return StreamingResponse(_ndjson(found, header, rows), media_type="application/x-ndjson")
        return StreamingResponse(_json(found, header, rows), media_type="application/json")

    return app


def _files(**uploads: UploadFile | None) -> dict:
    files = {name: upload.file for name, upload in uploads.items() if upload is not None}
    if not files:
        raise BankError(422, "send at least one file")
    if any((upload.size or 0) > MAX_FILE_BYTES for upload in uploads.values() if upload is not None):
        raise BankError(413, "a file is larger than 250 MB")
    return files


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _ndjson(version: int, header: list[str], rows: Iterator[list[str]]) -> Iterator[str]:
    """The last line is the proof of completeness: a cut connection can never look finished."""
    yield _dump({"version": version, "columns": header}) + "\n"
    count = 0
    for chunk in batched(rows, ROWS_PER_CHUNK, strict=False):
        count += len(chunk)
        yield "".join(_dump(row) + "\n" for row in chunk)
    yield _dump({"end": True, "rows": count}) + "\n"


def _json(version: int, header: list[str], rows: Iterator[list[str]]) -> Iterator[str]:
    yield f'{{"version":{version},"columns":{_dump(header)},"rows":['
    separator = ""
    for chunk in batched(rows, ROWS_PER_CHUNK, strict=False):
        yield separator + ",".join(map(_dump, chunk))
        separator = ","
    yield "]}"


def parse_keys(value: str) -> dict[str, str]:
    """BANK001:key,BANK002:key"""
    return dict(item.split(":", 1) for item in value.split(",") if item)


def app_from_env() -> FastAPI:
    return create_app(Path(os.environ["BANK_DATA_DIR"]), parse_keys(os.environ["BANK_KEYS"]))
