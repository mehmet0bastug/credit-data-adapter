"""Column statistics, computed in SQL on the staging table before it becomes visible."""

import psycopg
from psycopg import sql

from adapter.contracts import Contract

SCALE = 12  # digits kept after the decimal point for avg and stddev


def profile_table(conn: psycopg.Connection, table: sql.Composable, contract: Contract) -> list[dict]:
    """One dict per column, with the column names of warehouse.profiles."""
    aggregates = [sql.SQL("count(*)")]
    for column in contract.columns:
        name = sql.Identifier(column.name)
        aggregates.append(sql.SQL("count({})").format(name))
        if column.role in ("numeric", "date"):
            aggregates += [sql.SQL("min({})::text").format(name), sql.SQL("max({})::text").format(name)]
        if column.role == "numeric":
            aggregates += [
                sql.SQL("round(avg({}), {})").format(name, SCALE),
                sql.SQL("round(stddev_samp({}), {})").format(name, SCALE),
            ]
    query = sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(aggregates), table)
    values = iter(conn.execute(query).fetchone())
    row_count = next(values)

    profiles = []
    for position, column in enumerate(contract.columns):
        profile = dict.fromkeys(
            (
                "distinct_count",
                "min_value",
                "max_value",
                "avg_value",
                "stddev_value",
                "top_value",
                "top_count",
            )
        )
        profile |= {
            "position": position,
            "column_name": column.name,
            "role": column.role,
            "row_count": row_count,
        }
        profile["null_count"] = row_count - next(values)
        if column.role in ("numeric", "date"):
            profile["min_value"], profile["max_value"] = next(values), next(values)
        if column.role == "numeric":
            profile["avg_value"], profile["stddev_value"] = next(values), next(values)
        if column.role in ("categorical", "identifier"):
            distinct, top_value, top_count = _frequencies(conn, table, column.name)
            profile["distinct_count"] = distinct
            if column.role == "categorical":
                profile["top_value"], profile["top_count"] = top_value, top_count
        profiles.append(profile)
    return profiles


def _frequencies(conn: psycopg.Connection, table: sql.Composable, column: str) -> tuple[int, str | None, int | None]:
    query = sql.SQL(
        """SELECT count(*) OVER (), value, total
           FROM (SELECT {column}::text AS value, count(*) AS total
                 FROM {table} WHERE {column} IS NOT NULL GROUP BY 1) AS counted
           ORDER BY total DESC, value LIMIT 1"""
    ).format(column=sql.Identifier(column), table=table)
    return conn.execute(query).fetchone() or (0, None, None)
