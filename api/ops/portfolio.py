"""Ready-made totals for the dashboard. The bank's data has no currency column, so amounts carry no unit."""

# ruff: noqa: S608 (the only interpolated part is the constant SCOPED; values are bound parameters)

from api.ops.http import Scope
from api.ops.tenancy import fetch_dicts

DELINQUENCY = ("0", "1-30", "31-60", "61-90", "90+")
SCOPED = "tenant_id = %(tenant)s AND loan_type = %(loan_type)s"

# "Today" is the latest date in the data. With the real clock an older portfolio would be past its maturity.
# Credits are read first: the shared lock on their partition keeps the sync from swapping until we are done.
SUMMARY = f"""
WITH last_start AS (SELECT max(loan_start_date) AS day FROM warehouse.credits WHERE {SCOPED}),
     last_payment AS (SELECT max(actual_payment_date) AS day FROM warehouse.payments WHERE {SCOPED}),
     reference AS (SELECT greatest(last_start.day, last_payment.day) AS day FROM last_start, last_payment)
SELECT count(*) AS credit_count,
       coalesce(sum(outstanding_principal_balance), 0) AS total_balance,
       round(sum(outstanding_principal_balance * nominal_interest_rate)
             / nullif(sum(outstanding_principal_balance), 0), 8) AS wac,
       round(sum(outstanding_principal_balance * (final_maturity_date - reference.day))
             / nullif(sum(outstanding_principal_balance), 0), 3) AS wam_days,
       (SELECT day FROM reference) AS reference_date
FROM warehouse.credits, reference WHERE {SCOPED}"""

BY_DELINQUENCY = f"""
SELECT CASE WHEN days_past_due = 0 THEN '0' WHEN days_past_due <= 30 THEN '1-30' WHEN days_past_due <= 60 THEN '31-60'
            WHEN days_past_due <= 90 THEN '61-90' ELSE '90+' END AS bucket,
       count(*) AS credits, sum(outstanding_principal_balance) AS balance
FROM warehouse.credits WHERE {SCOPED} GROUP BY 1"""

BY_RATING = f"""
SELECT internal_rating AS rating, count(*) AS credits, sum(outstanding_principal_balance) AS balance
FROM warehouse.credits WHERE {SCOPED} GROUP BY 1
ORDER BY CASE WHEN internal_rating ~ '^[0-9]{{1,9}}$' THEN internal_rating::integer END NULLS LAST, internal_rating"""

BY_MONTH = f"""
SELECT to_char(scheduled_payment_date, 'YYYY-MM') AS month, sum(remaining_principal) AS principal,
       count(*) AS installments
FROM warehouse.payments WHERE {SCOPED} AND installment_status = 'ACTIVE' GROUP BY 1 ORDER BY 1"""


def portfolio(cursor, scope: Scope) -> dict:
    params = {"tenant": scope.tenant, "loan_type": scope.loan_type}

    def query(statement: str) -> list[dict]:
        cursor.execute(statement, params)
        return fetch_dicts(cursor)

    summary = query(SUMMARY)[0]
    buckets = {row["bucket"]: row for row in query(BY_DELINQUENCY)}
    return summary | {
        "delinquency": [buckets.get(name, {"bucket": name, "credits": 0, "balance": 0}) for name in DELINQUENCY],
        "ratings": query(BY_RATING),
        "principal_by_month": query(BY_MONTH),
    }
