"""ClickHouse behaviours DuckDB can show, so a test needs no ClickHouse."""

from __future__ import annotations

import sqlglot
from sqlglot import exp


def fill_unmatched(sql: str) -> str:
    """DuckDB ``sql`` as ClickHouse reads it by default: in a select list or a
    WHERE, a column of an unmatched LEFT JOIN row is 0 or empty text, not NULL.
    Breakdown values must be text."""
    tree = sqlglot.parse_one(sql, dialect="duckdb")
    filled = 0
    for select in list(tree.find_all(exp.Select)):
        joined = {
            j.alias_or_name for j in select.args.get("joins") or [] if j.side == "LEFT"
        }
        for bare in [p for p in select.expressions if isinstance(p, exp.Column) and p.table in joined]:
            bare.replace(exp.alias_(bare.copy(), bare.name))
        read = [*select.expressions, select.args.get("where")]
        for part in filter(None, read):
            for column in list(part.find_all(exp.Column)):
                if column.table in joined:
                    text = column.name == "fc_entity" or column.name.startswith("fc_bd_")
                    default = "''" if text else "0"
                    column.replace(
                        sqlglot.parse_one(f"COALESCE({column.sql()}, {default})", dialect="duckdb")
                    )
                    filled += 1
    assert filled, "nothing reads a column from the joined side of a LEFT JOIN"
    return tree.sql(dialect="duckdb")


def aliases_read_in_where(sql: str) -> list[str]:
    """Aggregates in ClickHouse ``sql`` named like a column their own WHERE
    reads. ClickHouse takes the alias there and refuses the query."""
    clashes = []
    for select in sqlglot.parse_one(sql, dialect="clickhouse").find_all(exp.Select):
        where = select.args.get("where")
        if where is None:
            continue
        read = {c.name for c in where.find_all(exp.Column) if not c.table}
        clashes += [
            p.alias
            for p in select.expressions
            if isinstance(p, exp.Alias) and p.find(exp.AggFunc) and p.alias in read
        ]
    return clashes


def unprefixed_beside_caller_sql(sql: str) -> list[str]:
    """Aliases without ``fc_`` in a SELECT whose WHERE reads a caller's column."""
    names = []
    for select in sqlglot.parse_one(sql, dialect="clickhouse").find_all(exp.Select):
        where = select.args.get("where")
        read = where.find_all(exp.Column) if where is not None else ()
        # step_index is Funnel's own column, filtered in its last step.
        ours = ("fc_", "step_index")
        if any(not c.table and not c.name.startswith(ours) for c in read):
            aliases = [p.alias for p in select.expressions if isinstance(p, exp.Alias)]
            names += [a for a in aliases if not a.startswith("fc_")]
    return names
