"""Filters on a date part (start of month, day of week, hour of day, ...).

The clause is DuckDB text that sqlglot transpiles, plus the placeholders
``dialects.py`` splices. Spelling a part in a warehouse's own SQL here is the
failure this file guards: sqlglot reads it as DuckDB and emits something else
without a warning (``DATE_TRUNC(col, MONTH)`` came out of BigQuery as
``TIMESTAMP_TRUNC(MONTH, col)`` and out of Snowflake as
``DATE_TRUNC('COL', MONTH)``).

Mutations that must fail: put ``_part_date`` back to
``DATE_TRUNC(<col>, <UNIT>)`` (swapped arguments on both kinds), and make
``_part_week_start`` ignore the form's week start.
"""

from __future__ import annotations

import re
from typing import Any

import duckdb
import pytest

from factcat import SUPPORTED
from factcat._emit import transpile
from factcat.dialects import iso_week, splice_placeholders
from factcat.warehouses import ADAPTERS
from factcat_app.filters import filter_ui
from factcat_app.query import _filters_from_form, events_sql_from_form
from tests.test_cross_adapter import _form
from tests.test_dialects import ZONED_DIALECTS

PARTS = [p["id"] for p in filter_ui()["date_parts"] if p["id"]]

# One value per part the form would send. Shared with the live tier.
DATE_PART_VALUES: dict[str, dict[str, Any]] = {
    "hour": {"op": "is", "value": "2026-05-18", "value_time": "14:30"},
    "day": {"op": "is", "value": "2026-05-18"},
    "week": {"op": "is", "value": "2026-05-20"},
    "month": {"op": "is", "value": "2026-05-18"},
    "quarter": {"op": "is", "value": "2026-05-18"},
    "hour_of_day": {"op": "is", "value": "9"},
    "day_of_week": {"op": "is", "value": "Monday"},
    "day_of_month": {"op": "is", "value": "18"},
    "day_of_year": {"op": "is", "value": "138"},
    "week_of_year": {"op": "is", "value": "21"},
    "month_of_year": {"op": "is", "value": "May"},
    "year": {"op": "is", "value": "2026"},
}

HOUR_PARTS = {p["id"] for p in filter_ui()["date_parts"] if p.get("hour")}

# (row columns, form keys): every column family a part can apply to.
FAMILIES: dict[str, tuple[dict[str, str], dict[str, str]]] = {
    "date": ({"column": "signup_date", "type": "DATE"}, {}),
    "datetime": ({"column": "renewed_at", "type": "DATETIME"}, {}),
    "timestamp": ({"column": "renewed_at", "type": "TIMESTAMP"}, {}),
    "event_time_utc": ({"column": "occurred_at", "type": "TIMESTAMP"}, {}),
    "event_time_reporting": (
        {"column": "occurred_at", "type": "DATETIME"},
        {"event_time_tz": "reporting"},
    ),
    "event_time_epoch": (
        {"column": "occurred_at", "type": "INT64"},
        {"event_time_epoch": "milliseconds"},
    ),
    "event_time_named_zone": (
        {"column": "occurred_at", "type": "DATETIME"},
        {"event_time_tz": "America/New_York"},
    ),
    "event_time_instant": (
        {"column": "occurred_at", "type": "TIMESTAMP"},
        {"event_time_tz": "instant"},
    ),
}


def _row(part: str, family: str) -> dict[str, Any]:
    return {**FAMILIES[family][0], "date_part": part, **DATE_PART_VALUES[part]}


def _flat(sql: str) -> str:
    out = re.sub(r"\s+", " ", sql)
    out = re.sub(r"\(\s+", "(", out)
    return re.sub(r"\s+\)", ")", out).upper()


def test_every_offered_part_has_a_value():
    assert set(PARTS) == set(DATE_PART_VALUES)


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("family", list(FAMILIES))
@pytest.mark.parametrize("part", PARTS)
def test_date_part_filter_compiles_on_every_adapter(kind, family, part, sqlglot_warnings):
    form = _form(kind, filters=[_row(part, family)], **FAMILIES[family][1])
    if part in HOUR_PARTS and family == "date":
        with pytest.raises(ValueError, match="hour is not a date part"):
            events_sql_from_form(form)
        return
    sql = _flat(events_sql_from_form(form))
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    assert "FACTCAT_" not in sql
    assert "FORMAT_DATE" not in sql
    if kind == "snowflake":
        for wrong in ("DATETIME(", "DATETIME_TRUNC", "WEEK(MONDAY", "WEEK(SUNDAY", "EXTRACT(ISOWEEK"):
            assert wrong not in sql, wrong
    if kind == "bigquery":
        assert not re.search(r"TRUNC\((YEAR|QUARTER|MONTH|WEEK|DAY|HOUR)\b", sql), sql


# Families whose period start needs a zone conversion in any report zone, and
# the one that needs it only when the report is not in UTC.
MUST_CONVERT = {"timestamp", "event_time_epoch", "event_time_named_zone", "event_time_instant"}
CONVERTS_OFF_UTC = {"event_time_utc"}


@pytest.mark.parametrize("zone", ["Europe/Berlin", "UTC"])
@pytest.mark.parametrize("dialect", SUPPORTED)
@pytest.mark.parametrize("family", list(FAMILIES))
@pytest.mark.parametrize("part", PARTS)
def test_date_part_clause_transpiles_without_warning(dialect, family, part, zone, sqlglot_warnings):
    """Mutation that must fail: refuse a UTC wall clock in a UTC report."""
    if part in HOUR_PARTS and family == "date":
        return
    form = {**_form("bigquery"), "reporting_timezone": zone, **FAMILIES[family][1],
            "filters": [_row(part, family)]}
    where = _filters_from_form(form)
    emitted = transpile(f"SELECT 1 FROM t WHERE {where}", dialect)
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    try:
        sql = splice_placeholders(emitted, dialect)
    except ValueError as exc:
        # A dialect without its own branch refuses a period start it cannot convert.
        may_refuse = family in MUST_CONVERT or (family in CONVERTS_OFF_UTC and zone != "UTC")
        assert dialect not in ZONED_DIALECTS and may_refuse, exc
        assert "cannot yet bucket by period" in str(exc), exc
        return
    assert "FACTCAT_" not in sql.upper()


# The event time is a TIMESTAMP read in Europe/Berlin; the "start of" parts
# other than the hour filter a DATE column, the rest the event time.
BQ_TIME = "DATETIME(CAST(OCCURRED_AT AS TIMESTAMP), 'EUROPE/BERLIN')"
BQ_DAY = "DATE(CAST(OCCURRED_AT AS TIMESTAMP), 'EUROPE/BERLIN')"
SF_TIME = "CONVERT_TIMEZONE('UTC', 'EUROPE/BERLIN', OCCURRED_AT)"
SF_DAY = f"CAST({SF_TIME} AS DATE)"
SIGNUP = "CAST(SIGNUP_DATE AS DATE)"

EXPECTED: dict[str, dict[str, str]] = {
    "bigquery": {
        "hour": (
            f"CAST(DATETIME_TRUNC({BQ_TIME}, HOUR) AS DATETIME) "
            "= CAST('2026-05-18 14:00:00' AS DATETIME)"
        ),
        "day": f"{SIGNUP} = CAST('2026-05-18' AS DATE)",
        "week": f"DATE_TRUNC({SIGNUP}, WEEK(MONDAY)) = CAST('2026-05-18' AS DATE)",
        "month": f"DATE_TRUNC({SIGNUP}, MONTH) = CAST('2026-05-01' AS DATE)",
        "quarter": f"DATE_TRUNC({SIGNUP}, QUARTER) = CAST('2026-04-01' AS DATE)",
        "hour_of_day": f"EXTRACT(HOUR FROM {BQ_TIME}) = 9",
        "day_of_week": f"MOD(EXTRACT(DAYOFWEEK FROM {BQ_TIME}) + 5, 7) = 0",
        "day_of_month": f"EXTRACT(DAY FROM {BQ_DAY}) = 18",
        "day_of_year": f"EXTRACT(DAYOFYEAR FROM {BQ_DAY}) = 138",
        "week_of_year": f"EXTRACT(ISOWEEK FROM {BQ_DAY}) = 21",
        "month_of_year": f"EXTRACT(MONTH FROM {BQ_DAY}) = 5",
        "year": f"EXTRACT(YEAR FROM {BQ_DAY}) = 2026",
    },
    "snowflake": {
        "hour": (
            f"CAST(DATE_TRUNC('HOUR', {SF_TIME}) AS TIMESTAMPNTZ) "
            "= CAST('2026-05-18 14:00:00' AS TIMESTAMPNTZ)"
        ),
        "day": f"{SIGNUP} = CAST('2026-05-18' AS DATE)",
        "week": (
            f"DATEADD('DAY', 1 - DAYOFWEEKISO({SIGNUP}), {SIGNUP}) "
            "= CAST('2026-05-18' AS DATE)"
        ),
        "month": f"CAST(DATE_TRUNC('MONTH', {SIGNUP}) AS DATE) = CAST('2026-05-01' AS DATE)",
        "quarter": (
            f"CAST(DATE_TRUNC('QUARTER', {SIGNUP}) AS DATE) = CAST('2026-04-01' AS DATE)"
        ),
        "hour_of_day": f"HOUR({SF_TIME}) = 9",
        "day_of_week": f"(DAYOFWEEKISO({SF_DAY}) - 1) = 0",
        "day_of_month": f"DATE_PART(DAY, {SF_DAY}) = 18",
        "day_of_year": f"DATE_PART(DAYOFYEAR, {SF_DAY}) = 138",
        "week_of_year": f"WEEKISO({SF_DAY}) = 21",
        "month_of_year": f"DATE_PART(MONTH, {SF_DAY}) = 5",
        "year": f"DATE_PART(YEAR, {SF_DAY}) = 2026",
    },
}


def _spelling_row(part: str) -> dict[str, Any]:
    family = "date" if part in {"day", "week", "month", "quarter"} else "event_time_utc"
    return _row(part, family)


@pytest.mark.parametrize("kind", list(EXPECTED))
@pytest.mark.parametrize("part", PARTS)
def test_date_part_filter_target_spelling(kind, part, sqlglot_warnings):
    sql = _flat(events_sql_from_form(_form(kind, filters=[_spelling_row(part)])))
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    assert EXPECTED[kind][part] in sql, sql


@pytest.mark.parametrize(
    ("kind", "needle"),
    [
        ("bigquery", f"DATE_TRUNC({SIGNUP}, WEEK(SUNDAY)) = CAST('2026-05-17' AS DATE)"),
        (
            "snowflake",
            f"DATEADD('DAY', -MOD(DAYOFWEEKISO({SIGNUP}), 7), {SIGNUP}) "
            "= CAST('2026-05-17' AS DATE)",
        ),
    ],
)
def test_week_part_follows_the_week_start(kind, needle, sqlglot_warnings):
    form = _form(kind, week_start="sunday", filters=[_row("week", "date")])
    sql = _flat(events_sql_from_form(form))
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    assert needle in sql, sql


SF_INSTANT = "CAST(CONVERT_TIMEZONE('EUROPE/BERLIN', OCCURRED_AT) AS TIMESTAMP_NTZ)"


@pytest.mark.parametrize(
    ("part", "needle"),
    [
        (
            "hour",
            f"CAST(DATE_TRUNC('HOUR', {SF_INSTANT}) AS TIMESTAMPNTZ) "
            "= CAST('2026-05-18 14:00:00' AS TIMESTAMPNTZ)",
        ),
        ("day_of_week", f"(DAYOFWEEKISO(CAST({SF_INSTANT} AS DATE)) - 1) = 0"),
    ],
)
def test_snowflake_instant_event_time_spelling(part, needle, sqlglot_warnings):
    """A TIMESTAMP_TZ / TIMESTAMP_LTZ event time already carries its zone:
    two-argument CONVERT_TIMEZONE, never a UTC source."""
    form = _form(
        "snowflake", event_time_tz="instant", filters=[_row(part, "event_time_instant")]
    )
    sql = _flat(events_sql_from_form(form))
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    assert needle in sql, sql


# A time of day on the event time is read in the reporting zone, against the
# column as stored (the chart range's pair), never a converted copy of it.
SF_EPOCH_BOUND = (
    "TO_TIMESTAMP_TZ(DATE_PART(EPOCH_NANOSECOND, CONVERT_TIMEZONE('EUROPE/BERLIN', 'UTC', "
    "CAST(CAST('2026-05-18 14:00:00' AS TIMESTAMPNTZ) AS TIMESTAMP_NTZ))), 9)"
)
TIME_OF_DAY: dict[tuple[str, str], str] = {
    ("snowflake", "instant"): f"OCCURRED_AT > {SF_EPOCH_BOUND}",
    ("snowflake", "utc"): (
        "OCCURRED_AT > CONVERT_TIMEZONE('EUROPE/BERLIN', 'UTC', "
        "CAST(CAST('2026-05-18 14:00:00' AS TIMESTAMPNTZ) AS TIMESTAMP_NTZ))"
    ),
    ("bigquery", "instant"): (
        "OCCURRED_AT > TIMESTAMP(CAST('2026-05-18 14:00:00' AS DATETIME), 'EUROPE/BERLIN')"
    ),
    ("bigquery", "utc"): (
        "OCCURRED_AT > DATETIME(TIMESTAMP(CAST('2026-05-18 14:00:00' AS DATETIME), "
        "'EUROPE/BERLIN'))"
    ),
    ("bigquery", "America/New_York"): (
        "OCCURRED_AT > DATETIME(TIMESTAMP(CAST('2026-05-18 14:00:00' AS DATETIME), "
        "'EUROPE/BERLIN'), 'AMERICA/NEW_YORK')"
    ),
    ("bigquery", "reporting"): (
        "OCCURRED_AT > CAST(CAST('2026-05-18 14:00:00' AS DATETIME) AS DATETIME)"
    ),
}


@pytest.mark.parametrize(("kind", "tz"), list(TIME_OF_DAY))
def test_a_time_of_day_on_the_event_time_is_read_in_the_reporting_zone(kind, tz, sqlglot_warnings):
    """Snowflake once got BigQuery's TIMESTAMP(stamp, zone), which it reads as
    a conversion into the zone from the session's zone: the bound moved by
    the gap between the two (proven on a live account).

    Mutation: give the time-of-day bound its own spelling again -> red.
    """
    row = {"column": "occurred_at", "type": "TIMESTAMP", "op": "after",
           "value": "2026-05-18", "value_time": "14:00"}
    sql = _flat(events_sql_from_form(_form(kind, event_time_tz=tz, filters=[row])))
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    assert TIME_OF_DAY[(kind, tz)] in sql, sql


def test_a_snowflake_instant_bound_does_not_read_the_session_zone(sqlglot_warnings):
    """A cast of a wall clock to TIMESTAMP_TZ takes the session's zone, so
    the chart's own range moved with the account's TIMEZONE.

    Mutation: restore CONVERT_TIMEZONE(zone, CAST(day AS TIMESTAMP_TZ)) -> red.
    """
    sql = _flat(events_sql_from_form(_form("snowflake", event_time_tz="instant")))
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    assert "AS TIMESTAMP_TZ)" not in sql, sql
    assert "OCCURRED_AT >= TO_TIMESTAMP_TZ(DATE_PART(EPOCH_NANOSECOND, " in sql, sql


def test_every_adapter_has_expected_spellings():
    assert set(ADAPTERS) <= set(EXPECTED)


@pytest.mark.parametrize(
    ("source", "dialect", "wrong"),
    [
        # DuckDB's ISO week reaches BigQuery as the Sunday-based WEEK.
        ("EXTRACT(WEEK FROM d)", "bigquery", "EXTRACT(WEEK FROM d)"),
        # WEEK(d) is not a BigQuery function.
        ("WEEK(d)", "bigquery", "WEEK(d)"),
        # %V is right on BigQuery, but Snowflake's TO_CHAR has no such format.
        ("STRFTIME(d, '%V')", "snowflake", "TO_CHAR(d, '%V')"),
    ],
)
def test_sqlglot_cannot_emit_an_iso_week(source, dialect, wrong):
    """Why ``iso_week`` is written per dialect. DuckDB has no ``ISOWEEK``
    specifier, and each DuckDB spelling it does have comes out of sqlglot wrong
    for at least one shipped warehouse. ``WEEKOFYEAR`` is left out: newer sqlglot
    spells it right for BigQuery, older releases the package still accepts do
    not. If a case goes red, sqlglot has learned that spelling: check every
    dialect, and the oldest accepted sqlglot, before moving onto ``transpile``."""
    import sqlglot

    with pytest.raises(duckdb.Error):
        duckdb.sql("SELECT EXTRACT(ISOWEEK FROM DATE '2026-05-18')").fetchall()
    out = sqlglot.transpile(f"SELECT {source} FROM t", read="duckdb", write=dialect)[0]
    assert wrong in out, out


ISO_WEEK = {
    "duckdb": "EXTRACT(WEEK FROM d)",
    "postgres": "EXTRACT(WEEK FROM d)",
    "bigquery": "EXTRACT(ISOWEEK FROM d)",
    "snowflake": "WEEKISO(d)",
    "databricks": "EXTRACT(WEEK FROM d)",
    "spark": "EXTRACT(WEEK FROM d)",
    "trino": "EXTRACT(WEEK FROM d)",
    "presto": "EXTRACT(WEEK FROM d)",
    "clickhouse": "toISOWeek(d)",
    "redshift": "EXTRACT(WEEK FROM d)",
}


def test_iso_week_covers_every_supported_dialect():
    assert set(ISO_WEEK) == set(SUPPORTED)


@pytest.mark.parametrize("dialect", SUPPORTED)
def test_iso_week_is_spelled_for_every_dialect(dialect):
    assert iso_week("d", dialect) == ISO_WEEK[dialect]


def test_iso_week_on_duckdb_is_the_iso_week():
    # 29 December 2025 is a Monday and opens ISO week 1 of 2026.
    sql = iso_week("DATE '2025-12-29'", "duckdb")
    assert duckdb.sql(f"SELECT {sql}").fetchall() == [(1,)]


# ---------------------------------------------------------------- DuckDB rows

# id, occurred_at (the event time, UTC), signup_date. Weekdays, ISO weeks and
# days of year worked out by hand: 1 January 2026 is a Thursday.
ROWS = [
    (1, "2026-05-17 23:30:00", "2026-05-17"),  # Sun; ISO week 20; signup Sun
    (2, "2026-05-18 09:15:00", "2026-05-18"),  # Mon; ISO week 21; day 138
    (3, "2026-05-18 14:45:00", "2026-05-31"),  # Mon; ISO week 21; signup Sun
    (4, "2026-06-01 09:00:00", "2026-06-01"),  # Mon; day of month 1
    (5, "2025-12-29 10:00:00", "2025-12-29"),  # Mon; ISO week 1 of 2026; day 363
    (6, "2026-04-01 00:00:00", "2026-03-31"),  # Wed; day 91; signup Tue in Q1
]


@pytest.fixture()
def con():
    c = duckdb.connect()
    c.execute(
        "CREATE TABLE t (id INTEGER, occurred_at TIMESTAMP, signup_date DATE)"
    )
    c.executemany("INSERT INTO t VALUES (?, ?, ?)", ROWS)
    yield c
    c.close()


SIGNUP_COL = {"column": "signup_date", "type": "DATE"}
EVENT_COL = {"column": "occurred_at", "type": "TIMESTAMP"}

CASES = {
    "month": (SIGNUP_COL, {"date_part": "month", "op": "is", "value": "2026-05-20"}, {}, {1, 2, 3}),
    "week_monday": (SIGNUP_COL, {"date_part": "week", "op": "is", "value": "2026-05-20"}, {}, {2}),
    "week_sunday": (
        SIGNUP_COL,
        {"date_part": "week", "op": "is", "value": "2026-05-20"},
        {"week_start": "sunday"},
        {1, 2},
    ),
    "quarter": (SIGNUP_COL, {"date_part": "quarter", "op": "is", "value": "2026-05-18"}, {}, {1, 2, 3, 4}),
    "month_before": (SIGNUP_COL, {"date_part": "month", "op": "before", "value": "2026-05-18"}, {}, {5, 6}),
    "day": (EVENT_COL, {"date_part": "day", "op": "is", "value": "2026-05-18"}, {}, {2, 3}),
    "hour": (
        EVENT_COL,
        {"date_part": "hour", "op": "is", "value": "2026-05-18", "value_time": "14:30"},
        {},
        {3},
    ),
    "hour_of_day": (EVENT_COL, {"date_part": "hour_of_day", "op": "is", "value": "9"}, {}, {2, 4}),
    "day_of_week": (
        EVENT_COL,
        {"date_part": "day_of_week", "op": "is_any_of", "values": ["Sunday", "Wed"]},
        {},
        {1, 6},
    ),
    "not_monday": (
        EVENT_COL, {"date_part": "day_of_week", "op": "is_not", "value": "Monday"}, {}, {1, 6}
    ),
    "day_of_month": (EVENT_COL, {"date_part": "day_of_month", "op": "is", "value": "1"}, {}, {4, 6}),
    "day_of_year": (EVENT_COL, {"date_part": "day_of_year", "op": "gte", "value": "300"}, {}, {5}),
    "week_of_year_1": (EVENT_COL, {"date_part": "week_of_year", "op": "is", "value": "1"}, {}, {5}),
    "week_of_year_21": (EVENT_COL, {"date_part": "week_of_year", "op": "is", "value": "21"}, {}, {2, 3}),
    "month_of_year": (EVENT_COL, {"date_part": "month_of_year", "op": "is", "value": "May"}, {}, {1, 2, 3}),
    "year": (EVENT_COL, {"date_part": "year", "op": "is", "value": "2025"}, {}, {5}),
}


@pytest.mark.parametrize("case", list(CASES))
def test_date_part_filter_selects_the_right_rows_on_duckdb(case, con, sqlglot_warnings):
    col, part, extra, expected = CASES[case]
    form = {**_form("bigquery"), "reporting_timezone": "UTC", **extra, "filters": [{**col, **part}]}
    where = _filters_from_form(form)
    sql = splice_placeholders(
        transpile(f"SELECT id FROM t WHERE {where}", "duckdb"), "duckdb"
    )
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    assert {r[0] for r in con.execute(sql).fetchall()} == expected, sql


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_every_column_type_the_catalog_offers_has_a_filter_family(kind):
    """Snowflake's VARCHAR, NUMBER and TIMESTAMP_* fell into "other", which
    offers only is-null: no value, no date input, no date part.
    Mutation: drop the Snowflake names from FILTER_TYPE_FAMILY -> red."""
    from factcat_app.catalog import type_sets
    from factcat_app.filters import FILTER_TYPE_FAMILY

    sets = type_sets(kind)
    offered = frozenset().union(*sets.values()) - (sets["json"] if kind == "snowflake" else frozenset())
    assert sorted(offered - set(FILTER_TYPE_FAMILY)) == []


SF_TYPES = {
    "VARCHAR": "string", "NUMBER": "numeric", "FLOAT": "numeric", "BOOLEAN": "boolean",
    "DATE": "date", "TIME": "time", "TIMESTAMP_NTZ": "timestamp",
    "TIMESTAMP_TZ": "timestamp", "TIMESTAMP_LTZ": "timestamp",
}


@pytest.mark.parametrize(("typ", "family"), list(SF_TYPES.items()))
def test_snowflake_type_names_reach_their_family(typ, family):
    assert filter_ui()["type_family"].get(typ) == family


# A column other than the event time: an instant type takes a UTC instant
# with its offset written in; a wall-clock type takes a wall clock.
OTHER_TIME: dict[tuple[str, str], str] = {
    ("snowflake", "TIMESTAMP_TZ"): "RENEWED_AT > CAST('2026-05-18 14:00:00+00' AS TIMESTAMPTZ)",
    ("snowflake", "TIMESTAMP_LTZ"): "RENEWED_AT > CAST('2026-05-18 14:00:00+00' AS TIMESTAMPTZ)",
    ("snowflake", "TIMESTAMP_NTZ"): "RENEWED_AT > CAST('2026-05-18 14:00:00' AS TIMESTAMPNTZ)",
    ("bigquery", "TIMESTAMP"): "RENEWED_AT > CAST('2026-05-18 14:00:00+00' AS TIMESTAMP)",
    ("bigquery", "DATETIME"): "RENEWED_AT > CAST('2026-05-18 14:00:00' AS DATETIME)",
}


@pytest.mark.parametrize(("kind", "typ"), list(OTHER_TIME))
def test_a_timestamp_column_bound_matches_its_type(kind, typ, sqlglot_warnings):
    """BigQuery refuses TIMESTAMP > DATETIME (dry run), and Snowflake reads a
    wall-clock literal against an instant in the session's zone.
    Mutation: give an instant column the wall-clock literal again -> red."""
    row = {"column": "renewed_at", "type": typ, "op": "after",
           "value": "2026-05-18", "value_time": "14:00"}
    sql = _flat(events_sql_from_form(_form(kind, filters=[row])))
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    assert OTHER_TIME[(kind, typ)] in sql, sql


def test_a_snowflake_instant_column_takes_its_date_parts_in_utc(sqlglot_warnings):
    """Same zone as its plain bound: UTC, read from the instant itself."""
    row = {"column": "renewed_at", "type": "TIMESTAMP_TZ", "date_part": "day_of_week",
           "op": "is", "value": "Monday"}
    sql = _flat(events_sql_from_form(_form("snowflake", filters=[row])))
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    assert (
        "(DAYOFWEEKISO(CAST(CAST(CONVERT_TIMEZONE('UTC', RENEWED_AT) AS TIMESTAMP_NTZ) AS DATE)) - 1) = 0"
        in sql
    ), sql
