"""HTTP client for the bank. Downloads go straight to disk and must prove they are complete."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import httpx

TIMEOUT = httpx.Timeout(30, read=120)


class BankError(Exception):
    """`retryable` is True when trying again could help: network, 5xx, cut transfer, pruned version."""

    def __init__(self, code: str, message: str, retryable: bool):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class UploadRejected(Exception):
    """The bank understood the upload and refused the file."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Metadata:
    version: int
    checksum: str


class BankClient:
    def __init__(self, base_url: str, keys: dict[str, str]):
        self._http = httpx.Client(base_url=base_url, timeout=TIMEOUT)
        self._keys = keys

    def metadata(self, tenant: str, loan_type: str) -> Metadata | None:
        """None when the bank has no data for this dataset yet."""
        try:
            response = self._http.get(f"/v1/{tenant}/{loan_type}/metadata", headers=self._headers(tenant))
            if response.status_code == 404:
                return None
            _check(response)
            body = response.json()
            return Metadata(int(body["version"]), str(body["checksum"]))
        except httpx.HTTPError as error:
            raise _network(error) from error
        except (ValueError, KeyError) as error:
            raise BankError("BANK_PROTOCOL", "the bank sent unreadable metadata", retryable=True) from error

    def download(self, tenant: str, loan_type: str, dataset: str, version: int, target: Path) -> int:
        """Streams one dataset to `target` as NDJSON and returns its row count."""
        lines = 0
        try:
            with (
                self._http.stream(
                    "GET",
                    f"/v1/{tenant}/{loan_type}/{dataset}",
                    params={"version": version},
                    headers=self._headers(tenant) | {"Accept": "application/x-ndjson"},
                ) as response,
                target.open("wb") as file,
            ):
                _check(response)
                for chunk in response.iter_bytes():
                    file.write(chunk)
                    lines += chunk.count(b"\n")
        except httpx.HTTPError as error:
            raise _network(error) from error
        return _verify(target, version, lines)

    def upload(self, tenant: str, loan_type: str, mode: str, files: dict[str, IO[bytes]]) -> dict:
        """mode "full" replaces both files, "update" upserts. File objects are streamed."""
        path = f"/v1/{tenant}/{loan_type}/{'upload' if mode == 'full' else 'update'}"
        try:
            response = self._http.post(
                path, files={name: (f"{name}.csv", file) for name, file in files.items()}, headers=self._headers(tenant)
            )
        except httpx.HTTPError as error:
            raise _network(error) from error
        if response.status_code in (404, 413, 422):
            detail = response.json().get("error")
            raise UploadRejected(detail if isinstance(detail, str) else "the bank could not read the files")
        if response.status_code != 201:
            _check(response)
        return response.json()

    def _headers(self, tenant: str) -> dict[str, str]:
        return {"X-Bank-Key": self._keys.get(tenant, "")}


def _verify(path: Path, version: int, lines: int) -> int:
    """First line: version and columns. Last line: end marker with the row count."""
    with path.open("rb") as file:
        first = file.readline()
        file.seek(max(0, path.stat().st_size - 200))
        last = file.read().rstrip(b"\n").rsplit(b"\n", 1)[-1]
    try:
        header, trailer = json.loads(first), json.loads(last)
        complete = (
            header["version"] == version
            and isinstance(header["columns"], list)
            and trailer["end"] is True
            and trailer["rows"] == lines - 2
        )
    except ValueError, KeyError, TypeError:
        complete = False
    if not complete:
        raise BankError("INCOMPLETE_TRANSFER", "the bank's data ended before it was complete", retryable=True)
    return lines - 2


def _check(response: httpx.Response) -> None:
    status = response.status_code
    if status == 410:
        raise BankError("VERSION_GONE", "the bank replaced this version during the transfer", retryable=True)
    if status in (401, 403):
        raise BankError("BANK_AUTH", "the bank rejected our key", retryable=False)
    if status != 200:
        raise BankError("BANK_ERROR", f"the bank answered with status {status}", retryable=status >= 500)


def _network(error: httpx.HTTPError) -> BankError:
    return BankError("BANK_UNREACHABLE", f"connection to the bank failed ({type(error).__name__})", retryable=True)


def with_retries[T](action: Callable[[], T], sleep: Callable[[float], None], attempts: int = 3) -> T:
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except BankError as error:
            if not error.retryable or attempt == attempts:
                raise
            sleep(2 ** (attempt - 1))
    raise AssertionError("unreachable")
