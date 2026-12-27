import pytest

from adapter.contracts import DATASETS, LOAN_TYPES, PG_TYPES, load_contract

SYSTEM_COLUMNS = {"tenant_id", "loan_type", "snapshot_version"}


def db_columns(conn, table):
    rows = conn.execute(
        "SELECT column_name, data_type, is_nullable = 'NO' FROM information_schema.columns "
        "WHERE table_schema = 'warehouse' AND table_name = %s",
        [table],
    ).fetchall()
    return {name: (data_type, not_null) for name, data_type, not_null in rows if name not in SYSTEM_COLUMNS}


@pytest.mark.parametrize("dataset", DATASETS)
def test_contract_columns_match_the_table(loader, dataset):
    contracts = [load_contract(loan_type, dataset) for loan_type in LOAN_TYPES]
    seen = [{c.name: c for c in contract.columns} for contract in contracts]
    expected = {}
    for name in seen[0].keys() | seen[1].keys():
        columns = [by_name[name] for by_name in seen if name in by_name]
        types = {PG_TYPES[c.type] for c in columns}
        assert len(types) == 1, name
        expected[name] = (types.pop(), len(columns) == 2 and all(c.required for c in columns))
    assert db_columns(loader, dataset) == expected


@pytest.mark.parametrize("loan_type", LOAN_TYPES)
@pytest.mark.parametrize("dataset", DATASETS)
def test_contract_is_well_formed(loan_type, dataset):
    contract = load_contract(loan_type, dataset)
    assert (contract.loan_type, contract.dataset) == (loan_type, dataset)
    assert len({c.name for c in contract.columns}) == len(contract.columns)
    mapped = {c.name for c in contract.columns if c.type in ("category", "boolean")}
    assert mapped == contract.categories.keys()


def test_payment_contracts_are_identical():
    retail, commercial = (load_contract(t, "payments") for t in LOAN_TYPES)
    assert (retail.columns, retail.categories) == (commercial.columns, commercial.categories)


def test_llm_examples_stay_out_of_the_rules():
    for loan_type in LOAN_TYPES:
        for dataset in DATASETS:
            for codes in load_contract(loan_type, dataset).categories.values():
                aliases = {alias.lower() for values in codes.values() for alias in values}
                assert not aliases & {"kapandı", "closed", "kpl"}
