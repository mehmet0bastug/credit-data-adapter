import json

import httpx
import pytest

from adapter.client import BankClient, BankError
from scripts.synthetic import portfolio, to_csv
from tests.conftest import BANK_KEYS

BASE = "/v1/BANK001/RETAIL"
HEADERS = {"X-Bank-Key": BANK_KEYS["BANK001"]}


@pytest.fixture
def bank(bank_url):
    with httpx.Client(base_url=bank_url, headers=HEADERS) as client:
        yield client


def upload(bank, credits, payments, mode="upload"):
    files = {"credits": credits, "payments": payments}
    return bank.post(f"{BASE}/{mode}", files={k: (f"{k}.csv", v) for k, v in files.items() if v is not None})


def rows(bank, dataset, **params):
    return bank.get(f"{BASE}/{dataset}", params=params).json()


def test_both_files_are_required_for_a_full_upload(bank):
    assert upload(bank, b"a;b\r\n1;2\r\n", None).status_code == 422
    assert bank.get(f"{BASE}/metadata").status_code == 404


def test_values_are_returned_exactly_as_uploaded(bank):
    assert upload(bank, b"a;b\r\n 01 ;1850 bps\r\n;x\r\n", b"a;b\r\n1;2\r\n").status_code == 201
    body = rows(bank, "credits")
    assert body == {"version": 1, "columns": ["a", "b"], "rows": [[" 01 ", "1850 bps"], ["", "x"]]}


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1254"])
def test_encodings_and_comma_separator(bank, encoding):
    content = "a,b\nKapalı,Şişli\n".encode(encoding)
    upload(bank, content, content)
    assert rows(bank, "credits")["columns"] == ["a", "b"]
    assert rows(bank, "credits")["rows"] == [["Kapalı", "Şişli"]]


def test_ndjson_ends_with_a_row_count(bank):
    upload(bank, *map(to_csv, portfolio("RETAIL", 5)))
    response = bank.get(f"{BASE}/credits", headers={"Accept": "application/x-ndjson"})
    lines = [json.loads(line) for line in response.text.splitlines()]
    assert lines[0]["version"] == 1
    assert lines[-1] == {"end": True, "rows": 5}
    assert len(lines) == 7


def test_update_upserts_by_key_and_keeps_the_other_file(bank):
    credits, payments = portfolio("RETAIL", 5)
    upload(bank, to_csv(credits), to_csv(payments))
    changed = credits[2] | {"days_past_due": "9"}
    added = credits[0] | {"loan_account_number": "NEW-1"}
    # Another column order must not matter.
    patch = to_csv([changed, added], columns=sorted(changed))
    assert upload(bank, patch, None, mode="update").json()["version"] == 2

    body = rows(bank, "credits")
    by_loan = {
        row["loan_account_number"]: row for row in (dict(zip(body["columns"], r, strict=True)) for r in body["rows"])
    }
    assert len(by_loan) == len(body["rows"]) == 6
    assert by_loan[changed["loan_account_number"]] == changed
    assert by_loan["NEW-1"] == added
    assert len(rows(bank, "payments")["rows"]) == len(payments)


def test_update_needs_existing_data_and_the_same_columns(bank):
    assert upload(bank, b"a;b\r\n1;2\r\n", None, mode="update").status_code == 404
    upload(bank, *map(to_csv, portfolio("RETAIL", 2)))
    assert upload(bank, b"a;b\r\n1;2\r\n", None, mode="update").status_code == 422


def test_only_two_versions_are_kept(bank):
    for seed in (1, 2, 3):
        upload(bank, *map(to_csv, portfolio("RETAIL", 2, seed=seed)))
    assert bank.get(f"{BASE}/credits", params={"version": 1}).status_code == 410
    assert rows(bank, "credits", version=2)["version"] == 2
    assert bank.get(f"{BASE}/metadata").json()["version"] == 3


def test_each_bank_has_its_own_key(bank_url, bank):
    assert httpx.get(f"{bank_url}{BASE}/metadata").status_code == 401
    assert bank.get("/v1/BANK002/RETAIL/metadata").status_code == 401
    assert bank.get("/v1/BANK999/RETAIL/metadata", headers={"X-Bank-Key": ""}).status_code == 401


COMPLETE = b'{"version":1,"columns":["a"]}\n["1"]\n["2"]\n{"end":true,"rows":2}\n'


@pytest.mark.parametrize(
    "body",
    [
        b"",
        COMPLETE[:-1].rsplit(b"\n", 1)[0] + b"\n",  # no trailer
        COMPLETE[:-10],  # trailer cut in the middle
        COMPLETE.replace(b'["2"]\n', b""),  # a row is missing
        COMPLETE.replace(b'"version":1', b'"version":2'),
        b"<html>proxy error</html>",
    ],
)
def test_an_incomplete_transfer_is_an_error(tmp_path, body):
    client = BankClient("http://bank", {})
    client._http = httpx.Client(
        base_url="http://bank", transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body))
    )
    with pytest.raises(BankError) as error:
        client.download("BANK001", "RETAIL", "credits", 1, tmp_path / "x")
    assert (error.value.code, error.value.retryable) == ("INCOMPLETE_TRANSFER", True)
    client._http = httpx.Client(
        base_url="http://bank", transport=httpx.MockTransport(lambda request: httpx.Response(200, content=COMPLETE))
    )
    assert client.download("BANK001", "RETAIL", "credits", 1, tmp_path / "x") == 2
