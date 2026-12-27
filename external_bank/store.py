"""Versioned file storage: CSV files plus one JSON manifest per dataset.

Layout: {root}/{tenant}/{loan_type}/manifest.json and v{N}/credits.csv, v{N}/payments.csv.
A version is written to a temporary directory and becomes visible with one rename of the manifest.
"""

import codecs
import csv
import hashlib
import json
import os
import shutil
import threading
from collections import defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

DATASETS = ("credits", "payments")
KEYS = {"credits": ("loan_account_number",), "payments": ("loan_account_number", "installment_number")}
KEEP_VERSIONS = 2
CHUNK = 1 << 20


class BankError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class Store:
    def __init__(self, root: Path):
        self.root = root
        self._locks: dict[tuple[str, str], threading.Lock] = defaultdict(threading.Lock)

    def manifest(self, tenant: str, loan_type: str) -> dict:
        try:
            return json.loads((self._dir(tenant, loan_type) / "manifest.json").read_text())
        except FileNotFoundError:
            raise BankError(404, "no data has been uploaded for this dataset") from None

    def current(self, tenant: str, loan_type: str) -> dict:
        return self.manifest(tenant, loan_type)["versions"][-1]

    def replace(self, tenant: str, loan_type: str, files: dict[str, BinaryIO]) -> dict:
        """Full upload: both files together form the new version."""
        with self._locks[tenant, loan_type]:
            staging = self._staging(tenant, loan_type)
            for name in DATASETS:
                _store_as_utf8(files[name], staging / f"{name}.csv")
            return self._publish(tenant, loan_type, staging)

    def update(self, tenant: str, loan_type: str, files: dict[str, BinaryIO]) -> dict:
        """Upsert by key. The old file is streamed; only the uploaded part is held in memory."""
        with self._locks[tenant, loan_type]:
            version = self.current(tenant, loan_type)["version"]
            current = self._dir(tenant, loan_type) / f"v{version}"
            staging = self._staging(tenant, loan_type)
            for name in DATASETS:
                if name in files:
                    patch = staging / f"{name}.patch"
                    _store_as_utf8(files[name], patch)
                    _merge(current / f"{name}.csv", patch, staging / f"{name}.csv", KEYS[name])
                    patch.unlink()
                else:
                    shutil.copyfile(current / f"{name}.csv", staging / f"{name}.csv")
            return self._publish(tenant, loan_type, staging)

    def open_rows(self, tenant: str, loan_type: str, dataset: str, version: int | None):
        """Returns (version, header, row iterator). An open file stays readable even if the version is pruned."""
        manifest = self.manifest(tenant, loan_type)
        wanted = manifest["versions"][-1]["version"] if version is None else version
        if wanted not in [v["version"] for v in manifest["versions"]]:
            raise BankError(410, "this version is no longer available")
        try:
            header, rows = _read(self._dir(tenant, loan_type) / f"v{wanted}" / f"{dataset}.csv")
        except FileNotFoundError:
            raise BankError(410, "this version is no longer available") from None
        return wanted, header, rows

    def _dir(self, tenant: str, loan_type: str) -> Path:
        return self.root / tenant / loan_type

    def _staging(self, tenant: str, loan_type: str) -> Path:
        staging = self._dir(tenant, loan_type) / "incoming"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        return staging

    def _publish(self, tenant: str, loan_type: str, staging: Path) -> dict:
        base = self._dir(tenant, loan_type)
        try:
            versions = self.manifest(tenant, loan_type)["versions"]
        except BankError:
            versions = []
        entry = {
            "version": versions[-1]["version"] + 1 if versions else 1,
            "checksum": _checksum(staging),
            "rows": {name: sum(1 for _ in _read(staging / f"{name}.csv")[1]) for name in DATASETS},
            "created_at": datetime.now(UTC).isoformat(),
        }
        target = base / f"v{entry['version']}"
        shutil.rmtree(target, ignore_errors=True)  # left over from a crash before the manifest rename
        os.rename(staging, target)
        kept, dropped = [*versions, entry][-KEEP_VERSIONS:], [*versions, entry][:-KEEP_VERSIONS]
        temporary = base / "manifest.tmp"
        temporary.write_text(json.dumps({"versions": kept}))
        os.replace(temporary, base / "manifest.json")
        for old in dropped:
            shutil.rmtree(base / f"v{old['version']}", ignore_errors=True)
        return entry


def _store_as_utf8(source: BinaryIO, target: Path) -> None:
    """Banks send UTF-8 (with or without BOM) or cp1254. Nothing but the encoding is changed."""
    encoding = "utf-8-sig" if _is_utf8(source) else "cp1254"
    source.seek(0)
    decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
    with target.open("w", encoding="utf-8", newline="") as out:
        while chunk := source.read(CHUNK):
            out.write(decoder.decode(chunk))
        out.write(decoder.decode(b"", final=True))


def _is_utf8(source: BinaryIO) -> bool:
    source.seek(0)
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        while chunk := source.read(CHUNK):
            decoder.decode(chunk)
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    return True


def _read(path: Path) -> tuple[list[str], Iterator[list[str]]]:
    file = path.open(encoding="utf-8", newline="")
    first = file.readline()
    file.seek(0)
    reader = csv.reader(file, delimiter=_delimiter(first))
    header = next(reader, [])

    def rows():
        with file:
            yield from (row for row in reader if row)  # blank lines are not rows

    return header, rows()


def _delimiter(header: str) -> str:
    return ";" if header.count(";") >= header.count(",") else ","


def _merge(old: Path, patch: Path, target: Path, key_columns: tuple[str, ...]) -> None:
    old_header, old_rows = _read(old)
    new_header, new_rows = _read(patch)
    if sorted(old_header) != sorted(new_header) or not set(key_columns) <= set(old_header):
        raise BankError(422, "the update must have the same columns as the current file")
    order = [new_header.index(name) for name in old_header]
    key_positions = [old_header.index(name) for name in key_columns]

    def key(row):
        return tuple(row[i] if i < len(row) else "" for i in key_positions)

    changes = {}
    for row in new_rows:
        if len(row) != len(new_header):
            raise BankError(422, "an update row does not have the same number of fields as its header")
        row = [row[i] for i in order]
        changes[key(row)] = row
    with target.open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out, delimiter=";")
        writer.writerow(old_header)
        writer.writerows(changes.pop(key(row), row) for row in old_rows)
        writer.writerows(changes.values())


def _checksum(directory: Path) -> str:
    digest = hashlib.sha256()
    for name in DATASETS:
        with (directory / f"{name}.csv").open("rb") as file:
            digest.update(hashlib.file_digest(file, "sha256").digest())
    return digest.hexdigest()
