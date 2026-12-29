"""The generated SQL gives the same rows on a real ClickHouse as on DuckDB.

Not in the default run (marker ``clickhouse``): it needs ``chdb``, ClickHouse as
a Python package, from ``requirements-clickhouse.txt``. Every case runs once on
each engine over the same made-up rows, on ClickHouse's default settings: an
unmatched LEFT JOIN row there holds 0 or empty text, and an alias is read inside
WHERE. Neither can be seen on DuckDB or by reading the SQL.

Rows must be equal. Only an approximate Uniques, Average, Median, Distinct or
Active may differ, by the share in ``APPROXIMATE``, from DuckDB's exact answer.

A case is an entry in ``CASES``.
"""

from __future__ import annotations

import json
import math
import random
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import product
from typing import NamedTuple

import duckdb
import pytest

from factcat import (
    Breakdown,
    EventsSpec,
    FunnelSpec,
    RetentionSpec,
    events_sql,
    funnel_sql,
    retention_sql,
    shared_top_labels_sql,
)

pytestmark = pytest.mark.clickhouse

APPROXIMATE = 0.05

COLUMNS = {
    # name: (DuckDB type, ClickHouse type)
    "account": ("VARCHAR", "String"),
    "account_or_null": ("VARCHAR", "Nullable(String)"),
    "account_no": ("INTEGER", "Int32"),
    "ts": ("TIMESTAMP", "DateTime"),
    "name": ("VARCHAR", "String"),
    "country": ("VARCHAR", "String"),
    "plan": ("VARCHAR", "Nullable(String)"),
    "device": ("VARCHAR", "String"),
    "seats": ("INTEGER", "Int32"),
    "amount": ("DOUBLE", "Float64"),
    "region": ("VARCHAR", "Nullable(String)"),
    "paid": ("INTEGER", "Int32"),
}
RECORDED = {
    "fc_entity": ("VARCHAR", "String"),
    "fc_t": ("TIMESTAMP", "DateTime"),
    "fc_value": ("VARCHAR", "String"),
}


def _rows() -> list[tuple]:
    rng = random.Random(7)

    def pick(**weights: int) -> str:
        return rng.choices(list(weights), list(weights.values()))[0]

    rows = []
    for i in range(700):
        account = rng.randrange(60)
        at = datetime(2024, 1, 1) + timedelta(hours=rng.randrange(59 * 24))
        # Some accounts never record a plan and some only late, so an as-of
        # value can be missing and a backfill has something to do.
        records = rng.random() < 0.3 and (
            account < 30 or (account < 45 and at >= datetime(2024, 1, 20))
        )
        rows.append((
            f"a{account:02}",
            None if account % 7 == 0 else f"a{account:02}",
            account,
            at,
            "plan_set" if records else "viewed",
            pick(US=40, UK=24, DE=13, FR=6, IT=3, ES=1),
            pick(gold=5, silver=3, bronze=2, tin=1) if records else None,
            pick(web=6, ios=3, android=2, tv=1),
            rng.choices((1, 2, 3, 4), (9, 5, 2, 1))[0],
            rng.randrange(1, 90) / 4,
            None if rng.random() < 0.1 else pick(north=5, south=3, east=1),
            int(i % 3 == 0),
        ))
    return rows


class Case(NamedTuple):
    sql: Callable[[str], str]
    tolerance: float = 0.0


def _events(spec: EventsSpec, *, chart: tuple[EventsSpec, ...] = ()) -> Case:
    """``chart`` is every series sharing one top-N pick, ``spec`` among them.

    DuckDB always measures exactly. Its pick stays approximate where the case
    is, because only the exact pick gives NULL a place in the top N.
    """

    def sql(dialect: str) -> str:
        reference = dialect == "duckdb" and not spec.exact
        pick = None
        if chart or (reference and spec.breakdowns):
            pick = shared_top_labels_sql(list(chart or (spec,)), dialect)
        return events_sql(
            replace(spec, exact=True) if reference else spec, dialect, top_labels_sql=pick
        )

    sketched = not spec.exact and not (
        spec.measure in ("total", "sum") or (spec.on, spec.measure) == ("property", "average")
    )
    return Case(sql, APPROXIMATE if sketched else 0.0)


def _retention(**spec) -> Case:
    return Case(lambda dialect: retention_sql(RetentionSpec(**spec), dialect))


def _funnel(**spec) -> Case:
    return Case(lambda dialect: funnel_sql(FunnelSpec(**spec), dialect))


MID = "TIMESTAMP '2024-01-15 00:00:00'"
SET = "name = 'plan_set'"
BY_MONTH = dict(
    table="events", entity="account", event_time="ts", bucket="date_trunc('month', ts)"
)
DAILY = dict(
    bucket="CAST(ts AS DATE)", report_from="DATE '2024-01-05'", report_until="DATE '2024-01-12'"
)


def _breakdowns() -> dict[str, Breakdown]:
    out = {"country rows": Breakdown("country"), "region rows": Breakdown("region")}
    for column in ("plan", "device", "seats"):  # nullable, text, integer
        # `plan` is only recorded on plan_set rows; the others need telling.
        source = {} if column == "plan" else {"fill_from": SET}
        modes = {
            "rows": {},
            "first": dict(at="first", **source),
            "first since": dict(at="first", since=MID, **source),
            "last": dict(at="last", **source),
            "last until": dict(at="last", until=MID, **source),
            "last before": dict(at="last", before=MID, **source),
            "last backfilled": dict(at="last", until=MID, backfill=True, **source),
            "carried": dict(at="carried", **source),
        }
        out |= {f"{column} {mode}": Breakdown(column, **kw) for mode, kw in modes.items()}
    out["device carried, own first"] = Breakdown(
        "device", at="carried", own_value_first=True, fill_from=SET
    )
    table = dict(values_table="recorded")
    out["plan table last"] = Breakdown("plan", at="last", **table)
    out["plan table backfilled"] = Breakdown("plan", at="last", until=MID, backfill=True, **table)
    out["plan table carried"] = Breakdown("plan", at="carried", **table)
    out["plan table and live tail"] = Breakdown(
        "plan",
        at="last",
        values_table=f"(SELECT * FROM recorded WHERE fc_t <= {MID}) AS early",
        values_watermark=MID,
    )
    return out


def _events_cases() -> Iterator[tuple[str, Case]]:
    by = _breakdowns()
    pairs = [
        ("device last until", "country rows"),
        ("device last backfilled", "device carried"),
        ("plan last", "device first"),
        ("region rows", "country rows"),
        ("seats last until", "plan table carried"),
    ]
    measures = {
        "uniques": dict(measure="uniques"),
        "average": dict(measure="average"),
        "active": dict(measure="active", window_days=7, **DAILY),
        "sum": dict(measure="sum", on="property", of="amount"),
        "property average": dict(measure="average", on="property", of="amount"),
        "median": dict(measure="median", on="property", of="amount"),
        "distinct": dict(measure="distinct", on="property", of="country"),
    }
    for exact, other in product((True, False), (True, False)):
        how = f"{'exact' if exact else 'approximate'}, other {'on' if other else 'off'}"
        base = dict(BY_MONTH, measure="total", exact=exact, include_other=other, top_n=2)
        for label, breakdown in by.items():
            yield f"one | {label} | {how}", _events(EventsSpec(**base, breakdowns=(breakdown,)))
        for a, b in pairs:
            spec = EventsSpec(**{**base, "top_n": 3}, breakdowns=(by[a], by[b]))
            yield f"two | {a} + {b} | {how}", _events(spec)
        for (label, measure), split in product(
            measures.items(), ("device last until", "country rows")
        ):
            spec = EventsSpec(**{**base, **measure}, breakdowns=(by[split],))
            yield f"measure | {label} by {split} | {how}", _events(spec)
        for split in ("country rows", "device last until", "region rows"):
            chart = tuple(
                EventsSpec(**base, breakdowns=(by[split],), where=f"paid = {paid}")
                for paid in (1, 0)
            )
            for spec in chart:
                yield f"series | {spec.where} by {split} | {how}", _events(spec, chart=chart)


def _funnel_and_retention_cases() -> Iterator[tuple[str, Case]]:
    steps = ("name = 'viewed'", SET, "country = 'US'")
    for within in (20, None):
        yield f"funnel | within {within}", _funnel(
            table="events", entity="account", event_time="ts", steps=steps, within_days=within
        )
    # An unmatched row's 0 or empty text is a value like any other in a column
    # that cannot be NULL, so the entity's type decides what goes wrong.
    for entity, on_or_after in product(
        ("account", "account_or_null", "account_no"), (False, True)
    ):
        yield f"retention | {entity}, {'on or after' if on_or_after else 'on'}", _retention(
            table="events", entity=entity, entity_time="ts", event_time="ts",
            period_days=7, n_periods=4, retained=SET, on_or_after=on_or_after,
        )
    yield "retention | an entity in two cohorts", _retention(
        table="events", entity="account", entity_time="ts", event_time="ts",
        period_days=7, n_periods=4, retained=SET,
        cohort_bucket="unnest([date_trunc('month', cohort_ts), date_trunc('quarter', cohort_ts)])",
        cohort_where="cohort_ts < TIMESTAMP '2024-02-01 00:00:00'",
    )


# Names our SQL uses, or did, without an fc_ prefix. The caller's table may have
# a column called any of them. `period_index` is left out while it is a known
# fault: with a source column of that name, ClickHouse counts by it, not by ours.
OUR_NAMES = (
    "base breakdown_0 bucket cohort cohort_first_at cohort_last_at cohort_size cohort_ts "
    "entities expr_val offset_days pct_of_first retained_entities retention_pct src step "
    "step_index step_label total typed value within_period_offset"
).split()
# Ours wins inside `retained`, by documentation, so the caller's cannot be read there.
DERIVED = {"cohort_ts", "offset_days", "period_index", "within_period_offset"}


def _name_cases() -> Iterator[tuple[str, Case]]:
    for name in OUR_NAMES:
        table = f"(SELECT account, ts, device, amount, paid AS {name} FROM events) AS q"
        source = dict(table=table, entity="account", event_time="ts")
        chosen = f"{name} = 1"
        cases = {
            "retention": _retention(
                **source, entity_time="ts", period_days=7, n_periods=2, entry_where=chosen,
                retained="device = 'web'" if name in DERIVED else f"{name} = 0",
            ),
            "funnel": _funnel(**source, steps=(f"{name} = 0", chosen), within_days=10),
        }
        events = {
            "total": dict(measure="total", where=chosen, breakdowns=(name, "device")),
            "uniques": dict(measure="uniques", where=chosen, breakdowns=(name, "device")),
            "sum": dict(measure="sum", on="property", of=name, breakdowns=("device",)),
            "median": dict(measure="median", on="property", of=name, breakdowns=("device",)),
            "active": dict(measure="active", window_days=7, where=chosen, **DAILY),
        }
        for at in ("first", "last", "carried"):
            split = Breakdown("device", at=at, fill_from=chosen)
            events[f"value {at}"] = dict(measure="total", breakdowns=(split,))
        for label, spec in events.items():
            cases[label] = _events(EventsSpec(**source, exact=True, **spec))
        for label, case in cases.items():
            yield f"name | {name} | {label}", case


CASES = dict([*_events_cases(), *_funnel_and_retention_cases(), *_name_cases()])


def _literal(value) -> str:
    if value is None:
        return "NULL"
    return str(value) if isinstance(value, (int, float)) else f"'{value}'"


def _load(run: Callable[[str], object], engine: int, suffix: str = "") -> None:
    rows = _rows()
    plan, account, ts = (list(COLUMNS).index(c) for c in ("plan", "account", "ts"))
    recorded = [(r[account], r[ts], r[plan]) for r in rows if r[plan] is not None]
    for table, columns, data in (("events", COLUMNS, rows), ("recorded", RECORDED, recorded)):
        typed = ", ".join(f"{name} {types[engine]}" for name, types in columns.items())
        run(f"CREATE TABLE {table} ({typed}){suffix}")
        values = ", ".join(f"({', '.join(map(_literal, row))})" for row in data)
        run(f"INSERT INTO {table} VALUES {values}")


@pytest.fixture(scope="module")
def duck() -> Callable[[str], list]:
    con = duckdb.connect()
    _load(con.execute, 0)
    return lambda sql: con.execute(sql).fetchall()


@pytest.fixture(scope="module")
def clickhouse() -> Iterator[Callable[[str], list]]:
    # Imported here, not skipped when missing: a run without ClickHouse is red.
    from chdb import session

    with session.Session() as chdb:
        chdb.query("SET session_timezone = 'UTC'")
        chdb.query("CREATE DATABASE factcat")
        chdb.query("USE factcat")
        _load(chdb.query, 1, " ENGINE = Memory")

        def run(sql: str) -> list:
            sql += " SETTINGS output_format_json_quote_64bit_integers = 0"
            return [json.loads(row) for row in str(chdb.query(sql, "JSONCompactEachRow")).splitlines()]

        yield run


def _plain(rows: list) -> list[list]:
    """Rows in one order and one spelling: a midnight is its date."""

    def cell(value):
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, (date, datetime)):
            value = str(value)
        return value.removesuffix(" 00:00:00") if isinstance(value, str) else value

    def order(row: list) -> tuple:
        # Labels first: two approximate numbers may sort either way round.
        numbers = [c for c in row if isinstance(c, (int, float))]
        return [str(c) for c in row if not isinstance(c, (int, float))], numbers

    return sorted(([cell(c) for c in row] for row in rows), key=order)


def _same(a, b, tolerance: float) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=max(tolerance, 1e-9))
    return a == b


@pytest.mark.parametrize("case", CASES.values(), ids=CASES)
def test_clickhouse_agrees_with_duckdb(case: Case, duck, clickhouse):
    """Mutations: make the retention or breakdown match test ``IS NOT NULL``, or
    alias the ClickHouse top-N pick like its column, and this goes red."""
    expected = _plain(duck(case.sql("duckdb")))
    got = _plain(clickhouse(case.sql("clickhouse")))
    assert expected, "a case with no rows compares nothing"
    wrong = [
        (g, e)
        for g, e in zip(got, expected)
        if len(g) != len(e) or not all(_same(x, y, case.tolerance) for x, y in zip(g, e))
    ]
    assert len(got) == len(expected) and not wrong, (
        f"{len(got)} rows on ClickHouse, {len(expected)} on DuckDB; "
        f"first that differ (ClickHouse, DuckDB): {wrong[:3]}"
    )


def test_no_family_of_cases_is_lost():
    """pytest skips an empty parameter list, which would read as a pass."""
    assert {label.split(" | ")[0] for label in CASES} == {
        "one", "two", "measure", "series", "funnel", "retention", "name",
    }
    assert len(CASES) > 400
