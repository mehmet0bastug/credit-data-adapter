"""The four scenarios from the task, end to end over HTTP: bank -> worker -> warehouse -> API."""

from scripts.synthetic import portfolio

TENANTS = ("BANK001", "BANK002", "BANK003")


def loans(rows):
    return {row["loan_account_number"] for row in rows}


def test_scenario_1_a_tenant_never_sees_another_tenants_data(stack):
    expected = {}
    for seed, tenant in enumerate(TENANTS, start=1):
        credits, payments = portfolio("RETAIL", 50, seed=seed)
        stack.upload(tenant, "RETAIL", credits, payments)
        assert stack.sync(tenant)["status"] == "succeeded"
        expected[tenant] = loans(credits)

    for tenant in TENANTS:
        assert loans(stack.rows(tenant)) == expected[tenant]
        assert loans(stack.rows(tenant, dataset="payments")) == expected[tenant]
    assert not expected["BANK001"] & expected["BANK002"]

    response = stack.request("GET", "/api/data", "BANK001", params={"tenant_id": "BANK002", "loan_type": "RETAIL"})
    assert response.status_code == 403
    assert "rows" not in response.json()


def test_scenario_2_loan_types_are_separate(stack):
    retail, commercial = portfolio("RETAIL", 40), portfolio("COMMERCIAL", 30)
    stack.upload("BANK001", "RETAIL", *retail)
    stack.upload("BANK001", "COMMERCIAL", *commercial)
    for loan_type in ("RETAIL", "COMMERCIAL"):
        assert stack.sync(loan_type=loan_type)["status"] == "succeeded"
    assert loans(stack.rows(loan_type="RETAIL")) == loans(retail[0])
    before = stack.rows(loan_type="COMMERCIAL")
    assert loans(before) == loans(commercial[0])

    stack.upload("BANK001", "RETAIL", *portfolio("RETAIL", 10, seed=2))
    assert stack.sync(loan_type="RETAIL")["status"] == "succeeded"
    assert len(stack.rows(loan_type="RETAIL")) == 10
    assert stack.rows(loan_type="COMMERCIAL") == before


def test_scenario_3_new_data_replaces_old_data(stack):
    stack.upload("BANK001", "RETAIL", *portfolio("RETAIL", 1000, seed=1))
    assert stack.sync()["status"] == "succeeded"
    assert len(stack.rows()) == 1000

    credits, payments = portfolio("RETAIL", 2000, seed=2)
    stack.upload("BANK001", "RETAIL", credits, payments)
    assert stack.sync()["status"] == "succeeded"
    assert loans(stack.rows()) == loans(credits)
    assert len(stack.rows()) == 2000
    assert len(stack.rows(dataset="payments")) == len(payments)


def test_scenario_4_invalid_data_leaves_the_old_data_untouched(stack):
    stack.upload("BANK001", "RETAIL", *portfolio("RETAIL", 100, seed=1))
    assert stack.sync()["status"] == "succeeded"
    before = {dataset: stack.get("/api/data", dataset=dataset, limit=1000) for dataset in ("credits", "payments")}
    profile = stored_profile(stack)

    credits, payments = portfolio("RETAIL", 200, seed=2)
    credits[150]["loan_start_date"] = "20250230"
    stack.upload("BANK001", "RETAIL", credits, payments)
    run = stack.sync()
    assert (run["status"], run["error_count"], run["bank_version"]) == ("rejected", 1, 2)

    after = {dataset: stack.get("/api/data", dataset=dataset, limit=1000) for dataset in ("credits", "payments")}
    assert after == before
    assert after["credits"]["snapshot_version"] == 1
    assert stored_profile(stack) == profile != []


def stored_profile(stack):
    with stack.conn.transaction():
        stack.conn.execute("SELECT set_config('app.tenant_id', 'BANK001', true)")
        return stack.conn.execute("SELECT * FROM warehouse.profiles ORDER BY dataset, position").fetchall()
