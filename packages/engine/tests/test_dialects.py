"""Cross-dialect emission.

The prototype these tests came from failed exactly one dialect - Redshift, with
``Unsupported EXPLODE() function`` - because the period grid used DuckDB's
``GENERATE_SERIES``. sqlglot logs that as a warning rather than raising, so the
broken SQL was emitted silently. These tests turn that warning into a failure.
"""

from __future__ import annotations

import dataclasses
import json

import re

import pytest

from factcat import (
    SUPPORTED,
    Breakdown,
    EventsSpec,
    FunnelSpec,
    RetentionSpec,
    events_sql,
    funnel_sql,
    retention_sql,
)
from factcat._emit import GRID_RELATION, transpile_with_grid
from factcat.events import shared_top_labels_sql
from factcat.retention import DERIVED_NAMES
from factcat.dialects import (
    as_instant,
    instant_revision,
    create_or_replace_relation,
    set_relation_comment,
    hour_trunc,
    period_start_shifted,
    splice_placeholders,
    timestamp_at_date,
)

from ._clickhouse import aliases_read_in_where, unprefixed_beside_caller_sql

RETENTION = RetentionSpec(
    table="payments",
    entity="subscription_id",
    entity_time="sub_start",
    event_time="paid_at",
    period_days=35,
    n_periods=2,
    retained="status = 'collected' AND within_period_offset <= 5",
)

RETENTION_ENTRY = dataclasses.replace(
    RETENTION,
    entry_where="status = 'collected'",
    cohort_where="cohort_ts >= DATE '2026-01-01'",
    on_or_after=True,
)

FUNNEL = FunnelSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    steps=("event_name = 'view'", "event_name = 'cart'"),
    within_days=7,
    entry_where="occurred_at >= TIMESTAMP '2026-03-01'",
)

EVENTS = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="uniques",
    where="event_name = 'view'",
)

EVENTS_AVG = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    on="property",
    measure="average",
    of="amount",
)

EVENTS_MEDIAN = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    on="property",
    measure="median",
    of="amount",
)

EVENTS_MEDIAN_EXACT = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    on="property",
    measure="median",
    of="amount",
    exact=True,
)

EVENTS_UNIQUES_EXACT = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="uniques",
    exact=True,
)

EVENTS_DISTINCT = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    on="property",
    measure="distinct",
    of="country",
)

EVENTS_BREAKDOWN = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=("country",),
    breakdown_labels=("country",),
    top_n=8,
)

EVENTS_BREAKDOWN_APPROX = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=False,
    breakdowns=("country",),
    top_n=8,
)

EVENTS_BREAKDOWN_SUM_APPROX = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    on="property",
    measure="sum",
    of="amount",
    exact=False,
    breakdowns=("country",),
    top_n=8,
)

EVENTS_BREAKDOWN_PAIR = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=False,
    breakdowns=("country", "browser"),
    top_n=8,
)

EVENTS_BREAKDOWN_TRIPLE = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=("country", "browser", "plan"),
    breakdown_labels=("country", "browser", "plan"),
    top_n=8,
)

# Value-semantics specs. FIRST closes an old gap: the attr CTE was never
# in the walk. CARRIED and friends walk the counting-trick stream (there
# is no portable IGNORE NULLS; sqlglot silently strips it for Postgres).
EVENTS_BREAKDOWN_FIRST = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=("country",),
    breakdown_at="first",
    top_n=8,
)

EVENTS_BREAKDOWN_CARRIED = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=(
        # own_value_first walks the COALESCE(fc_self, ...) shape too;
        # CARRIED_PAIR below keeps the plain shape in the walk.
        Breakdown(
            "plan",
            at="carried",
            fill_from="event_name = 'plan_set'",
            own_value_first=True,
        ),
    ),
    top_n=8,
)

EVENTS_BREAKDOWN_CARRIED_PAIR = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=(
        Breakdown("plan", at="carried"),
        Breakdown("country", at="carried"),
    ),
    top_n=8,
)

EVENTS_BREAKDOWN_ASOF = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=(
        Breakdown("plan", at="last", until="TIMESTAMP '2026-01-01'"),
    ),
    top_n=8,
)

EVENTS_BREAKDOWN_ASOF_BACKFILL = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=(
        # before (strict) + backfill: the range-end shape the app emits.
        Breakdown(
            "plan", at="last", before="TIMESTAMP '2026-02-01'", backfill=True
        ),
    ),
    top_n=8,
)

EVENTS_BREAKDOWN_WINDOWED_FIRST = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=(
        Breakdown(
            "plan",
            at="first",
            since="TIMESTAMP '2026-01-01'",
            until="TIMESTAMP '2026-02-01'",
        ),
    ),
    top_n=8,
)

EVENTS_BREAKDOWN_MIXED = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=(
        Breakdown("plan", at="carried"),
        "country",
        Breakdown("browser", at="last"),
    ),
    top_n=8,
)

# The two property-measure composition specs below are compile-only in
# this walk; distinct+carried also executes on DuckDB in
# test_events_breakdowns, median+carried is transpile-covered only (the
# median splice is dialect-specific and has no portable execute fixture).
EVENTS_BREAKDOWN_CARRIED_MEDIAN = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    on="property",
    measure="median",
    of="amount",
    breakdowns=(Breakdown("plan", at="carried"),),
    top_n=8,
)

EVENTS_BREAKDOWN_CARRIED_DISTINCT = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    on="property",
    measure="distinct",
    of="country",
    breakdowns=(Breakdown("plan", at="carried"),),
    top_n=8,
)

# values_table specs: a column's recorded values read from a
# relation plus the live tail after the watermark; a complete relation
# (no watermark) skips the table for that column; event_time_column keeps
# the tail bound on the stored column so partitions prune.
EVENTS_BREAKDOWN_VALUES = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=(
        Breakdown(
            "plan",
            at="carried",
            fill_from="event_name = 'plan_set'",
            own_value_first=True,
            values_table="plan_values",
            values_watermark="TIMESTAMP '2026-01-09'",
        ),
    ),
    top_n=8,
)

EVENTS_BREAKDOWN_VALUES_COMPLETE_PAIR = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=(
        Breakdown("plan", at="carried", values_table="plan_values"),
        Breakdown("country", at="carried"),
    ),
    top_n=8,
)

EVENTS_BREAKDOWN_VALUES_ASOF = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    exact=True,
    breakdowns=(
        Breakdown(
            "plan",
            at="last",
            before="TIMESTAMP '2026-02-01'",
            backfill=True,
            values_table="plan_values",
            values_watermark="TIMESTAMP '2026-01-09'",
        ),
    ),
    top_n=8,
)

EVENTS_BREAKDOWN_VALUES_RAW_COLUMN = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="CAST(occurred_at AS TIMESTAMP)",
    event_time_column="occurred_at",
    measure="total",
    exact=True,
    breakdowns=(
        Breakdown(
            "plan",
            at="carried",
            values_table="plan_values",
            values_watermark="TIMESTAMP '2026-01-09'",
        ),
    ),
    top_n=8,
)

# Regression: rows-mode distinct + breakdown emitted a missing comma
# before per_entity; nothing walked the combination.
EVENTS_BREAKDOWN_DISTINCT = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    on="property",
    measure="distinct",
    of="country",
    breakdowns=("plan",),
    top_n=8,
)

EVENTS_WEEK = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="uniques",
    bucket=(
        "CAST(factcat_period_start_shifted("
        "occurred_at, 'week', 'monday', 0) AS DATE)"
    ),
    where=(
        "occurred_at >= factcat_period_start_shifted("
        "current_date, 'week', 'monday', 0)"
    ),
)

EVENTS_HOUR = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="uniques",
    bucket="factcat_hour_trunc(fc_event_ts, 'UTC', 'utc')",
)

EVENTS_DOW = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    bucket="factcat_dow(fc_event_ts, 'UTC', 'utc')",
)

EVENTS_HOD = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="total",
    bucket="factcat_hour_of_day(fc_event_ts, 'UTC', 'utc')",
)

# Dialects that keep their own period-start branch; the rest refuse a zone.
# DuckDB's branch ignores the zone too (tracked separately).
ZONED_DIALECTS = ("bigquery", "snowflake", "duckdb")
FALLBACK_DIALECTS = tuple(d for d in SUPPORTED if d not in ZONED_DIALECTS)

EVENTS_TZ = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="uniques",
    bucket=(
        "CAST(factcat_period_start_shifted("
        "occurred_at, 'week', 'monday', 0, 'Europe/Berlin', 'utc') AS DATE)"
    ),
    where=(
        "occurred_at >= factcat_period_start_shifted("
        "current_date, 'week', 'monday', 0, 'Europe/Berlin', 'utc')"
    ),
)


@pytest.mark.parametrize("dialect", SUPPORTED)
def test_retention_emits_without_warnings(dialect, sqlglot_warnings):
    sql = retention_sql(RETENTION, dialect=dialect)

    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned while emitting for {dialect}: {sqlglot_warnings.messages}"
    )
    assert GRID_RELATION in sql, "the period grid CTE was not attached"
    assert "GENERATE_SERIES" not in sql.upper() or dialect in ("duckdb", "postgres")


@pytest.mark.parametrize("dialect", SUPPORTED)
def test_retention_entry_and_on_or_after_emit_without_warnings(dialect, sqlglot_warnings):
    sql = retention_sql(RETENTION_ENTRY, dialect=dialect)
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned while emitting for {dialect}: {sqlglot_warnings.messages}"
    )
    assert "factcat_elapsed_operand" not in sql.lower(), "an elapsed operand was not spliced"
    assert "fc_last_period" in sql


@pytest.mark.parametrize("dialect", SUPPORTED)
@pytest.mark.parametrize("spec", [RETENTION, RETENTION_ENTRY], ids=["on", "on_or_after"])
def test_retained_entities_never_rest_on_an_unmatched_null(dialect, spec):
    """ClickHouse fills an unmatched LEFT JOIN row with 0 or empty text, so a
    count of the joined entity counts entities that did not return."""
    sql = " ".join(retention_sql(spec, dialect=dialect).split())
    ctes, final = sql.rsplit(" SELECT g.fc_cohort AS cohort,", 1)
    select, _ = final.split(" LEFT JOIN retained_periods ", 1)

    retained = "COUNT(CASE WHEN r.fc_hit = 1 THEN g.fc_entity END)"
    assert f"{retained} AS retained_entities" in select
    assert select.count(retained) == 2, "the percentage must use the same count"
    assert re.findall(r"\br\.\w+", select) == ["r.fc_hit"] * 2
    assert "1 AS fc_hit" in ctes.split("retained_periods AS (", 1)[1]
    assert "cohorts AS ( SELECT DISTINCT fc_entity" in ctes


def test_bigquery_elapsed_days_take_timestamp_operands():
    """BigQuery refuses a sub-day DATE_DIFF on DATE, so both operands are cast.
    Mutation: drop the BigQuery branch of ``elapsed_operand`` -> red."""
    sql = " ".join(retention_sql(RETENTION, dialect="bigquery").split())
    assert "CAST(b.fc_event_ts AS TIMESTAMP)" in sql
    assert "CAST(c.cohort_ts AS TIMESTAMP)" in sql
    assert "MILLISECOND" in sql


@pytest.mark.parametrize("dialect", SUPPORTED)
def test_retention_elapsed_clock_uses_a_unit_every_dialect_accepts(dialect):
    """Trino and Presto's date_diff stops at milliseconds; sqlglot passes a finer
    unit through without a warning. Mutation: count in microseconds -> red."""
    for spec in (RETENTION, RETENTION_ENTRY):
        sql = retention_sql(spec, dialect=dialect).upper()
        assert "MICROSECOND" not in sql and "NANOSECOND" not in sql


@pytest.mark.parametrize("on_or_after", [False, True])
@pytest.mark.parametrize("dialect", SUPPORTED)
def test_a_public_name_is_added_only_when_retained_uses_it(dialect, on_or_after, sqlglot_warnings):
    """The step beside the caller's columns holds a derived name only if
    ``retained`` asks for it, or a source column of that name is there twice.
    Mutation: always add all three -> red."""
    for used in ((), *((n,) for n in DERIVED_NAMES), DERIVED_NAMES):
        retained = " AND ".join(["status = 'collected'", *(f"{n} >= 0" for n in used)])
        spec = dataclasses.replace(RETENTION, retained=retained, on_or_after=on_or_after)
        sql = " ".join(retention_sql(spec, dialect=dialect).split())
        observed = sql.split("observations AS (", 1)[1].split("retained_periods AS (", 1)[0]
        for name in DERIVED_NAMES:
            assert bool(re.search(rf"\b{name}\b", observed, re.I)) == (name in used)
        # Nothing of ours reads the public name from that step.
        returns = sql.split("retained_periods AS (", 1)[1].split("grid AS (", 1)[0]
        assert returns.count("period_index") == ("period_index" in used)
        # Only these two read one of the two columns instead of refusing.
        assert ("fc_names" in observed) == (bool(used) and dialect in ("duckdb", "clickhouse"))
    assert sqlglot_warnings.messages == []


def test_clickhouse_throws_on_a_name_the_table_already_has():
    """ClickHouse picks one of the two columns and says nothing, so the query
    tests each name it uses for a type no table can store."""
    sql = "".join(retention_sql(RETENTION, dialect="clickhouse").split())
    assert (
        "FROMbaseASfc_relCROSSJOIN(SELECTtoIntervalQuarter(1)ASwithin_period_offset)"
        "ASfc_namesWHEREthrowIf(toTypeName(within_period_offset)<>'IntervalQuarter',"
    ) in sql


def test_snowflake_elapsed_days_read_each_operand_through_an_epoch():
    """DATEDIFF meets a DATE and a zoned timestamp at the session zone's
    midnight (seen on a live account), so each operand goes through an epoch
    and a DATE is midnight UTC, as on BigQuery.
    Mutation: drop the Snowflake branch of ``elapsed_operand`` -> red."""
    sql = "".join(retention_sql(RETENTION, dialect="snowflake").split()).upper()
    operand = "TO_TIMESTAMP_NTZ(DATE_PART(EPOCH_MILLISECOND,DATEADD(MILLISECOND,0,{})),3)"
    assert (
        f"DATEDIFF(MILLISECOND,{operand.format('C.COHORT_TS')},"
        f"{operand.format('B.FC_EVENT_TS')})"
    ) in sql


def test_postgres_elapsed_days_subtract_epochs_with_no_naive_cast():
    """A naive TIMESTAMP cast reads a TIMESTAMPTZ in the session zone, so a
    daylight-saving change moves a row by an hour.
    Mutation: drop the Postgres branch of ``elapsed_millis`` -> red."""
    for spec in (RETENTION, RETENTION_ENTRY):
        sql = " ".join(retention_sql(spec, dialect="postgres").split())
        assert (
            "CAST(( EXTRACT(EPOCH FROM b.fc_event_ts) - EXTRACT(EPOCH FROM c.cohort_ts) )"
            " * 1000 AS BIGINT)"
        ) in sql
        assert "AS TIMESTAMP)" not in sql.upper()
        assert "factcat_elapsed_operand" not in sql.lower()


def test_redshift_elapsed_days_keep_the_operands():
    """Redshift has a native DATEDIFF, so sqlglot adds no cast there and it
    stays on the transpiled path."""
    sql = "".join(retention_sql(RETENTION, dialect="redshift").split()).upper()
    assert "DATEDIFF(MILLISECOND,C.COHORT_TS,B.FC_EVENT_TS)" in sql
    assert "ASTIMESTAMP)" not in sql


def test_postgres_funnel_window_adds_hours_to_the_bare_column():
    """The funnel's window is an interval comparison, not the elapsed clock,
    and must reach Postgres with neither side cast."""
    sql = funnel_sql(dataclasses.replace(FUNNEL, within_days=7), dialect="postgres")
    assert "b.fc_event_ts <= p.fc_first_at + INTERVAL '168 HOUR'" in " ".join(sql.split())


@pytest.mark.parametrize("dialect", SUPPORTED)
def test_funnel_emits_without_warnings(dialect, sqlglot_warnings):
    funnel_sql(FUNNEL, dialect=dialect)

    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned while emitting for {dialect}: {sqlglot_warnings.messages}"
    )


@pytest.mark.parametrize("dialect", SUPPORTED)
def test_events_emits_without_warnings(dialect, sqlglot_warnings):
    events_sql(EVENTS, dialect=dialect)
    events_sql(EVENTS_AVG, dialect=dialect)
    events_sql(EVENTS_MEDIAN, dialect=dialect)
    events_sql(EVENTS_MEDIAN_EXACT, dialect=dialect)
    events_sql(EVENTS_DISTINCT, dialect=dialect)
    events_sql(EVENTS_UNIQUES_EXACT, dialect=dialect)
    events_sql(EVENTS_WEEK, dialect=dialect)
    if dialect in ZONED_DIALECTS:
        events_sql(EVENTS_TZ, dialect=dialect)
    events_sql(EVENTS_HOUR, dialect=dialect)
    events_sql(EVENTS_DOW, dialect=dialect)
    events_sql(EVENTS_HOD, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_APPROX, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_SUM_APPROX, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_PAIR, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_TRIPLE, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_FIRST, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_CARRIED, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_CARRIED_PAIR, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_ASOF, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_ASOF_BACKFILL, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_WINDOWED_FIRST, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_MIXED, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_CARRIED_MEDIAN, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_CARRIED_DISTINCT, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_DISTINCT, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_VALUES, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_VALUES_COMPLETE_PAIR, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_VALUES_ASOF, dialect=dialect)
    events_sql(EVENTS_BREAKDOWN_VALUES_RAW_COLUMN, dialect=dialect)

    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned while emitting for {dialect}: {sqlglot_warnings.messages}"
    )


EVENTS_ACTIVE = EventsSpec(
    table="events",
    entity="entity_id",
    event_time="occurred_at",
    measure="active",
    window_days=7,
    where="event_name = 'view'",
    report_from="DATE '2026-03-01'",
    report_until="DATE '2026-04-01'",
)


@pytest.mark.parametrize("dialect", SUPPORTED)
@pytest.mark.parametrize(
    "spec",
    [
        EVENTS_ACTIVE,
        dataclasses.replace(EVENTS_ACTIVE, window_days=30, exact=True),
        dataclasses.replace(EVENTS_ACTIVE, window_days=1, report_from=None, report_until=None),
        dataclasses.replace(
            EVENTS_ACTIVE, breakdowns=("country",), breakdown_labels=("country",), top_n=8
        ),
        dataclasses.replace(
            EVENTS_ACTIVE,
            exact=True,
            breakdowns=("country", "platform"),
            breakdown_labels=("country", "platform"),
            top_n=5,
        ),
    ],
    ids=["approx-7", "exact-30", "unbounded-1", "breakdown", "breakdown-pair"],
)
def test_active_users_emits_without_warnings(dialect, spec, sqlglot_warnings):
    """The rolling window joins the period grid and splices a day shift; both
    pass through sqlglot, so a warning there is broken SQL in waiting."""
    sql = events_sql(spec, dialect=dialect)
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned while emitting for {dialect}: {sqlglot_warnings.messages}"
    )
    assert GRID_RELATION in sql


@pytest.mark.parametrize("dialect", SUPPORTED)
@pytest.mark.parametrize(
    "spec", [EVENTS_BREAKDOWN, EVENTS_BREAKDOWN_APPROX, EVENTS_BREAKDOWN_SUM_APPROX,
             EVENTS_BREAKDOWN_PAIR, EVENTS_BREAKDOWN_CARRIED],
)
def test_shared_top_labels_emit_without_warnings(dialect, spec, sqlglot_warnings):
    other = dataclasses.replace(spec, where="event_name = 'other'")
    pick = shared_top_labels_sql([spec, other], dialect)
    sql = events_sql(spec, dialect=dialect, top_labels_sql=pick)
    assert pick in sql
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned while emitting for {dialect}: {sqlglot_warnings.messages}"
    )


def test_carried_shares_one_value_scan():
    """Two carried columns must not scan the table twice for their values:
    the raw table appears exactly twice (src, fc_values)."""
    sql = events_sql(EVENTS_BREAKDOWN_CARRIED_PAIR, dialect="duckdb")
    assert sql.count("FROM events") == 2


def test_values_table_replaces_the_live_scan():
    """A complete relation (no watermark): the table is scanned once (src)
    and the column's values come from the relation. With a watermark the
    live tail is one more scan — shared with any live carried column, so a
    pair with one complete relation still scans the table twice, not three
    times."""
    complete = events_sql(
        EventsSpec(
            table="events",
            entity="entity_id",
            event_time="occurred_at",
            measure="total",
            exact=True,
            breakdowns=(Breakdown("plan", at="carried", values_table="plan_values"),),
        ),
        dialect="duckdb",
    )
    assert complete.count("FROM events") == 1
    assert "FROM plan_values" in complete
    pair = events_sql(EVENTS_BREAKDOWN_VALUES_COMPLETE_PAIR, dialect="duckdb")
    assert pair.count("FROM events") == 2
    tailed = events_sql(EVENTS_BREAKDOWN_VALUES, dialect="duckdb")
    assert tailed.count("FROM events") == 2
    asof = events_sql(EVENTS_BREAKDOWN_VALUES_ASOF, dialect="duckdb")
    # attr + its backfill twin each read the relation and the tail.
    assert asof.count("FROM plan_values") == 2
    assert asof.count("FROM events") == 3


def test_bigquery_values_tail_bound_is_on_the_stored_column():
    """event_time_column keeps the watermark comparison on the bare
    column: a function around the partition column defeats pruning, and
    the tail exists to be cheap."""
    sql = events_sql(EVENTS_BREAKDOWN_VALUES_RAW_COLUMN, dialect="bigquery")
    assert re.search(r"\boccurred_at\s*\)?\s*>\s*", sql)
    assert not re.search(r"CAST\(occurred_at AS \w+\)\s*\)?\s*>", sql)


def test_bigquery_carried_has_no_ignore_nulls_and_clean_windows():
    """The counting trick, not LAST_VALUE IGNORE NULLS (Postgres lacks it;
    sqlglot strips it silently). BigQuery forbids NULLS LAST inside
    aggregate windows; explicit NULLS FIRST in the source keeps it out."""
    sql = events_sql(EVENTS_BREAKDOWN_CARRIED, dialect="bigquery")
    assert "IGNORE NULLS" not in sql.upper()
    start = 0
    while True:
        pos = sql.find("OVER (", start)
        if pos == -1:
            break
        depth, j = 1, pos + len("OVER (")
        while depth and j < len(sql):
            depth += {"(": 1, ")": -1}.get(sql[j], 0)
            j += 1
        assert "NULLS LAST" not in sql[pos:j]
        start = j


def test_hour_trunc_rejects_non_iana_timezone():
    with pytest.raises(ValueError, match="IANA"):
        hour_trunc("occurred_at", "bigquery", "UTC'); DROP TABLE t; --", "utc")


def test_snowflake_hour_placeholders_are_spliced():
    hour = events_sql(EVENTS_HOUR, dialect="snowflake")
    assert "FACTCAT_" not in hour.upper()
    assert "DATE_TRUNC" in hour.upper()
    dow = events_sql(EVENTS_DOW, dialect="snowflake")
    assert "FACTCAT_" not in dow.upper()
    assert "DAYOFWEEKISO" in dow.upper()
    hod = events_sql(EVENTS_HOD, dialect="snowflake")
    assert "FACTCAT_" not in hod.upper()
    assert "HOUR(" in hod.upper().replace(" ", "")


def test_splice_uppercase_hour_trunc_on_snowflake():
    sql = splice_placeholders(
        "FACTCAT_HOUR_TRUNC(fc_event_ts, 'UTC', 'utc')",
        "snowflake",
    )
    assert "FACTCAT_" not in sql.upper()
    assert "DATE_TRUNC" in sql.upper()


@pytest.mark.parametrize(("kind", "wall"), [("reporting", "Europe/Berlin"),
                                            ("America/New_York", "America/New_York")])
def test_hours_ago_come_off_the_instant_for_a_wall_clock_column(kind, wall):
    """Mutation that must fail: subtract from the wall clock, which is an hour
    out for a day after a clock change."""
    call = f"factcat_hours_ago(24, 'Europe/Berlin', '{kind}')"
    assert splice_placeholders(call, "bigquery") == (
        f"DATETIME(TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR), '{wall}')")
    assert splice_placeholders(call, "snowflake") == (
        f"CAST(CONVERT_TIMEZONE('{wall}', DATEADD('hour', -24, CURRENT_TIMESTAMP())) "
        "AS TIMESTAMP_NTZ)")


def test_an_hour_start_defaults_to_the_current_hour():
    bound = splice_placeholders(
        "factcat_current_hour_start('Europe/Berlin', 'utc')",
        "bigquery",
    )
    assert bound == "TIMESTAMP_TRUNC(CURRENT_TIMESTAMP(), HOUR, 'Europe/Berlin')"


_BQ_START = ("TIMESTAMP_TRUNC(TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR), "
             "HOUR, 'Asia/Kolkata')")
_SF_START = ("DATE_TRUNC('HOUR', CONVERT_TIMEZONE('Asia/Kolkata', "
             "DATEADD('hour', -24, CURRENT_TIMESTAMP())))")


@pytest.mark.parametrize(
    ("kind", "bigquery", "snowflake"),
    [
        ("instant", _BQ_START, _SF_START),
        ("unix_ms", _BQ_START, _SF_START),
        ("utc", _BQ_START, f"CAST(CONVERT_TIMEZONE('UTC', {_SF_START}) AS TIMESTAMP_NTZ)"),
        ("reporting", f"DATETIME({_BQ_START}, 'Asia/Kolkata')", f"CAST({_SF_START} AS TIMESTAMP_NTZ)"),
        ("America/New_York", f"DATETIME({_BQ_START}, 'America/New_York')",
         f"CAST(CONVERT_TIMEZONE('America/New_York', {_SF_START}) AS TIMESTAMP_NTZ)"),
    ],
)
def test_an_hour_start_is_cut_in_the_reporting_zone_for_every_column_kind(kind, bigquery, snowflake):
    """The reporting zone is half an hour off UTC and New York, so an hour cut in
    the column's own zone would start at half past.

    Mutations that must fail: cut before going back; cut in the column's zone."""
    call = f"factcat_current_hour_start('Asia/Kolkata', '{kind}', 24)"
    assert splice_placeholders(call, "bigquery") == bigquery
    assert splice_placeholders(call, "snowflake") == snowflake


@pytest.mark.parametrize("call", ["factcat_current_hour_start('UTC')",
                                  "factcat_current_hour_start('UTC', 'utc', x)",
                                  "factcat_current_hour_start('UTC', 'utc', -1)"])
def test_a_malformed_hour_start_is_refused(call):
    with pytest.raises(ValueError, match="current_hour_start"):
        splice_placeholders(call, "bigquery")


def test_bigquery_exact_median_uses_percentile_cont():
    sql = events_sql(EVENTS_MEDIAN_EXACT, dialect="bigquery")
    assert "PERCENTILE_CONT" in sql.upper()
    assert "OVER" in sql.upper()
    assert "APPROX_QUANTILES" not in sql.upper()


def test_bigquery_approx_median_uses_approx_quantiles():
    sql = events_sql(EVENTS_MEDIAN, dialect="bigquery")
    assert "APPROX_QUANTILES" in sql.upper()
    assert "PERCENTILE_CONT" not in sql.upper()


def test_bigquery_approx_uniques_uses_approx_count_distinct():
    sql = events_sql(EVENTS, dialect="bigquery")
    assert "APPROX_COUNT_DISTINCT" in sql.upper()
    assert "COUNT(DISTINCT" not in sql.upper().replace("APPROX_COUNT_DISTINCT", "")


def test_bigquery_week_start_monday_is_explicit():
    sql = events_sql(EVENTS_WEEK, dialect="bigquery")
    assert "WEEK(MONDAY)" in sql.upper().replace(" ", "")
    assert "factcat_period_start_shifted" not in sql
    assert "DATE(CAST(occurred_at AS TIMESTAMP), 'UTC')" in sql.replace("`", "")


def test_four_arg_placeholder_defaults_to_utc():
    sql = splice_placeholders(
        "CAST(factcat_period_start_shifted("
        "occurred_at, 'week', 'monday', 0) AS DATE)",
        "bigquery",
    )
    assert sql == (
        "CAST(DATE_TRUNC(DATE(CAST(occurred_at AS TIMESTAMP), 'UTC'), WEEK(MONDAY)) AS DATE)"
    )


def test_six_arg_placeholder_uses_reporting_zone():
    sql = splice_placeholders(
        "factcat_period_start_shifted("
        "occurred_at, 'day', 'monday', 0, 'Europe/Berlin', 'utc')",
        "bigquery",
    )
    assert sql == "DATE(CAST(occurred_at AS TIMESTAMP), 'Europe/Berlin')"


def test_as_instant_survives_transpile():
    sql = splice_placeholders(
        "factcat_as_instant(occurred_at) >= TIMESTAMP('2026-01-01')",
        "bigquery",
    )
    assert sql == "CAST(occurred_at AS TIMESTAMP) >= TIMESTAMP('2026-01-01')"


def test_utc_bound_is_datetime_so_column_stays_bare():
    sql = splice_placeholders(
        "occurred_at >= factcat_ts_at_date(DATE '2026-01-01', 'UTC', 'utc')",
        "bigquery",
    )
    assert sql == "occurred_at >= DATETIME(TIMESTAMP(DATE '2026-01-01', 'UTC'))"
    assert timestamp_at_date("DATE '2026-01-01'", "bigquery", "UTC", "utc") == (
        "DATETIME(TIMESTAMP(DATE '2026-01-01', 'UTC'))"
    )
    sf = timestamp_at_date("DATE '2026-01-01'", "snowflake", "UTC", "utc")
    assert "TIMESTAMP_NTZ" in sf
    instant = timestamp_at_date("DATE '2026-01-01'", "bigquery", "UTC", "instant")
    assert instant.startswith("TIMESTAMP(")
    sf_spliced = splice_placeholders(
        "occurred_at >= FACTCAT_TS_AT_DATE(DATE '2026-01-01', 'UTC', 'utc')",
        "snowflake",
    )
    assert "FACTCAT_" not in sf_spliced.upper()
    assert "TIMESTAMP_NTZ" in sf_spliced.upper()


def test_iana_storage_zone_bound_is_datetime_in_that_zone():
    sql = splice_placeholders(
        "occurred_at >= factcat_ts_at_date(DATE '2026-01-01', 'Europe/London', 'America/New_York')",
        "bigquery",
    )
    assert sql == (
        "occurred_at >= DATETIME(TIMESTAMP(DATE '2026-01-01', 'Europe/London'), "
        "'America/New_York')"
    )
    instant = splice_placeholders(
        "factcat_as_instant(occurred_at, 'America/New_York')",
        "bigquery",
    )
    assert instant == "TIMESTAMP(occurred_at, 'America/New_York')"
    sf = timestamp_at_date(
        "DATE '2026-01-01'", "snowflake", "Europe/London", "America/New_York"
    )
    assert "CONVERT_TIMEZONE('Europe/London', 'America/New_York'" in sf


def test_create_or_replace_relation_spelling():
    select = "SELECT event_name AS fc_value FROM t GROUP BY 1"
    mv = create_or_replace_relation("d.fc_event_names", select, "bigquery", materialized=True)
    table = create_or_replace_relation("d.fc_event_names", select, "snowflake", materialized=False)
    assert mv.startswith("CREATE OR REPLACE MATERIALIZED VIEW")
    assert table.startswith("CREATE OR REPLACE TABLE")
    assert "GROUP BY 1" in mv and "GROUP BY 1" in table
    noted = create_or_replace_relation(
        "d.fc_event_names",
        select,
        "bigquery",
        materialized=True,
        comment='{"event_column":"event_name","table":"analytics.events","v":1}',
    )
    assert "OPTIONS(description=" in noted
    sf_noted = create_or_replace_relation(
        "d.fc_event_names",
        select,
        "snowflake",
        materialized=False,
        comment='{"v":1}',
    )
    assert "COMMENT =" in sf_noted


# Worked by hand from Sunday 2026-05-17 13:45, which sits in Q2.
SHIFTED_STARTS = [
    ("month", -1, "2026-04-01"),
    ("month", 2, "2026-07-01"),
    ("month", -5, "2025-12-01"),
    ("quarter", -1, "2026-01-01"),
    ("quarter", 1, "2026-07-01"),
    ("quarter", -2, "2025-10-01"),
    ("year", -1, "2025-01-01"),
    ("year", 1, "2027-01-01"),
]


@pytest.mark.parametrize(("unit", "n", "expected"), SHIFTED_STARTS)
def test_duckdb_runs_a_shifted_month_quarter_and_year_start(unit, n, expected):
    """Executed, because a compile-only walk cannot see a parser error.
    Mutation: write the sign inside the interval (``INTERVAL -1 month``) -> red."""
    import datetime

    import duckdb

    sql = period_start_shifted("ts", unit, "monday", n, "duckdb")
    got = duckdb.connect().execute(
        f"SELECT {sql} FROM (SELECT TIMESTAMP '2026-05-17 13:45:00' AS ts)"
    ).fetchone()[0]
    assert type(got) is datetime.date
    assert got == datetime.date.fromisoformat(expected)


@pytest.mark.parametrize("dialect", SUPPORTED)
def test_a_shifted_period_start_never_signs_the_interval(dialect, sqlglot_warnings):
    """Every dialect that shifts by an interval takes the sign as the operator,
    and none is handed a QUARTER interval (Trino and Spark have none).
    Mutations: flip the operator; leave a quarter as QUARTER -> red."""
    for unit in ("day", "week", "month", "quarter", "year"):
        for n in (-2, 3):
            sql = period_start_shifted("ts", unit, "monday", n, dialect)
            assert not re.search(r"INTERVAL\s*\(?\s*'?-", sql, re.IGNORECASE), sql
            if not sql.startswith("CAST(CAST("):
                continue
            operator = re.search(r"\) ([+-]) \(?(?:\d+ \* )?INTERVAL '", sql)
            assert operator and operator.group(1) == ("-" if n < 0 else "+"), sql
            assert "QUARTER" not in sql.upper().split("INTERVAL")[1], sql
    assert sqlglot_warnings.messages == []


# Worked by hand from Sunday 2026-05-17 13:45: its Monday week opens 05-11.
FALLBACK_STARTS = [
    ("day", -2, "2026-05-15"),
    ("day", 3, "2026-05-20"),
    ("week", -2, "2026-04-27"),
    ("week", 3, "2026-06-01"),
    ("month", -2, "2026-03-01"),
    ("month", 3, "2026-08-01"),
    ("quarter", -2, "2025-10-01"),
    ("quarter", 3, "2027-01-01"),
    ("year", -2, "2024-01-01"),
    ("year", 3, "2029-01-01"),
]


@pytest.mark.parametrize(
    "dialect", [d for d in SUPPORTED if d not in ("bigquery", "snowflake")]
)
def test_every_interval_shift_lands_on_the_hand_counted_day(dialect):
    """Each dialect's own text, run on DuckDB, which parses all of them: the
    direction and size of a shift are checked by value, not by spelling."""
    import datetime

    import duckdb

    con = duckdb.connect()
    for unit, n, expected in FALLBACK_STARTS:
        sql = period_start_shifted("ts", unit, "monday", n, dialect)
        got = con.execute(
            f"SELECT {sql} FROM (SELECT TIMESTAMP '2026-05-17 13:45:00' AS ts)"
        ).fetchone()[0]
        assert got == datetime.date.fromisoformat(expected), (unit, n, sql)


# Worked by hand: Sunday 2026-05-17 opens its own Sunday week, Saturday
# 2026-05-23 closes it, and Saturday 2026-05-16 belongs to the week of 05-10.
SUNDAY_STARTS = [
    ("2026-05-17 13:45:00", 0, "2026-05-17"),
    ("2026-05-17 13:45:00", -2, "2026-05-03"),
    ("2026-05-17 13:45:00", 3, "2026-06-07"),
    ("2026-05-23 23:59:00", 0, "2026-05-17"),
    ("2026-05-16 12:00:00", 0, "2026-05-10"),
]


# DuckDB parses the day shift of postgres, databricks and spark as written;
# trino, presto and redshift are transpiled to DuckDB first. clickhouse is
# unverified: its date_trunc('week') start day is not checked here.
@pytest.mark.parametrize(
    "dialect", ("postgres", "databricks", "spark", "trino", "presto", "redshift")
)
def test_a_sunday_week_lands_on_the_hand_counted_sunday(dialect, sqlglot_warnings):
    """The fallback honours a Sunday week start, checked by value on DuckDB.
    Mutation: drop the Sunday branch (ISO Monday weeks) -> red."""
    import datetime

    import duckdb
    import sqlglot

    con = duckdb.connect()
    for ts, n, expected in SUNDAY_STARTS:
        sql = period_start_shifted("ts", "week", "sunday", n, dialect)
        if dialect in ("trino", "presto", "redshift"):
            sql = sqlglot.transpile(f"SELECT {sql}", read=dialect, write="duckdb")[0][len("SELECT "):]
        got = con.execute(
            f"SELECT {sql} FROM (SELECT TIMESTAMP '{ts}' AS ts)"
        ).fetchone()[0]
        if isinstance(got, datetime.datetime):
            got = got.date()
        assert got == datetime.date.fromisoformat(expected), (ts, n, sql)
    assert sqlglot_warnings.messages == []


@pytest.mark.parametrize("dialect", FALLBACK_DIALECTS)
@pytest.mark.parametrize(
    ("expr", "tz", "kind"),
    [
        ("ts", "Europe/Berlin", "utc"),
        ("ts", "UTC", "instant"),
        ("ts", "UTC", "unix_s"),
        ("ts", "UTC", "unix_ms"),
        ("ts", "UTC", "America/New_York"),
        ("current_date", "Europe/Berlin", "reporting"),
    ],
)
def test_the_fallback_refuses_a_zone_it_cannot_convert(dialect, expr, tz, kind):
    """No zone conversion is written for these dialects, so a value that
    needs one is refused rather than truncated on the session zone.
    Mutation: drop the refusal -> red."""
    with pytest.raises(ValueError, match="cannot yet bucket by period"):
        period_start_shifted(expr, "week", "monday", 0, dialect, tz, kind)


@pytest.mark.parametrize("dialect", FALLBACK_DIALECTS)
def test_the_fallback_keeps_a_wall_clock_it_can_truncate(dialect):
    """A reporting-zone column truncates as it is, in any zone; a UTC wall
    clock truncates when the report is in UTC."""
    assert period_start_shifted(
        "ts", "day", "monday", 0, dialect, "Europe/Berlin", "reporting"
    ) == "CAST(ts AS DATE)"
    assert period_start_shifted(
        "ts", "day", "monday", 0, dialect, "UTC", "utc"
    ) == "CAST(ts AS DATE)"


def test_a_zoned_events_spec_is_refused_where_no_zone_is_written(sqlglot_warnings):
    for dialect in FALLBACK_DIALECTS:
        with pytest.raises(ValueError, match="cannot yet bucket by period"):
            events_sql(EVENTS_TZ, dialect=dialect)
    assert sqlglot_warnings.messages == []


@pytest.mark.parametrize("n", [0, -1])
def test_period_start_refuses_an_unsupported_dialect(n):
    """Shifted or not, the refusal is ours. Mutation: drop the guard -> red."""
    with pytest.raises(ValueError, match="unsupported dialect 'oracle'"):
        period_start_shifted("ts", "month", "monday", n, "oracle")


def test_bigquery_civil_datetime_casts_to_date():
    sql = period_start_shifted(
        "occurred_at", "week", "monday", 0, "bigquery", "Europe/London", "reporting"
    )
    assert sql == "DATE_TRUNC(CAST(occurred_at AS DATE), WEEK(MONDAY))"


def test_bigquery_current_date_is_zoned():
    sql = period_start_shifted(
        "current_date", "week", "monday", -1, "bigquery", "Europe/Berlin", "utc"
    )
    assert sql == (
        "DATE_SUB(DATE_TRUNC(CURRENT_DATE('Europe/Berlin'), WEEK(MONDAY)), "
        "INTERVAL 1 WEEK)"
    )


def test_unix_seconds_is_timestamp_seconds_on_bigquery():
    sql = period_start_shifted(
        "occurred_at", "day", "monday", 0, "bigquery", "Europe/Berlin", "unix_s"
    )
    assert sql == "DATE(TIMESTAMP_SECONDS(occurred_at), 'Europe/Berlin')"
    assert as_instant("occurred_at", "bigquery", "unix_s") == "TIMESTAMP_SECONDS(occurred_at)"


def test_unix_millis_is_to_timestamp_on_snowflake():
    sql = period_start_shifted(
        "occurred_at", "day", "monday", 0, "snowflake", "UTC", "unix_ms"
    )
    assert "TO_TIMESTAMP_TZ(occurred_at, 3)" in sql
    assert "CONVERT_TIMEZONE('UTC'" in sql


def test_snowflake_ntz_utc_uses_three_arg_convert():
    sql = period_start_shifted(
        "occurred_at", "day", "monday", 0, "snowflake", "Europe/Berlin", "utc"
    )
    assert sql == "CAST(CONVERT_TIMEZONE('UTC', 'Europe/Berlin', occurred_at) AS DATE)"


def test_snowflake_instant_uses_two_arg_convert():
    sql = period_start_shifted(
        "occurred_at", "day", "monday", 0, "snowflake", "Europe/Berlin", "instant"
    )
    assert sql == "CAST(CONVERT_TIMEZONE('Europe/Berlin', occurred_at) AS DATE)"
    assert "CONVERT_TIMEZONE('UTC', 'Europe/Berlin'" not in sql


def test_snowflake_ntz_reporting_is_plain_date():
    sql = period_start_shifted(
        "occurred_at", "day", "monday", 0, "snowflake", "Europe/Berlin", "reporting"
    )
    assert sql == "CAST(occurred_at AS DATE)"


def test_snowflake_week_start_is_explicit_not_session():
    sql = events_sql(EVENTS_TZ, dialect="snowflake")
    compact = sql.upper().replace(" ", "")
    assert "CONVERT_TIMEZONE('EUROPE/BERLIN'" in compact
    assert "DAYOFWEEKISO" in compact
    assert "WEEK_START" not in compact
    assert "FACTCAT_PERIOD_START_SHIFTED" not in compact
    assert "ASDATE" in compact


def test_timezone_rejects_quotes():
    with pytest.raises(ValueError, match="IANA"):
        period_start_shifted(
            "occurred_at", "day", "monday", 0, "bigquery", "UTC' --", "utc"
        )


def test_bigquery_approx_breakdown_uses_approx_top_count():
    sql = events_sql(EVENTS_BREAKDOWN_APPROX, dialect="bigquery")
    assert "APPROX_TOP_COUNT" in sql.upper()
    assert "IS NOT NULL" in sql.upper()
    sql_exact = events_sql(EVENTS_BREAKDOWN, dialect="bigquery")
    assert "APPROX_TOP_COUNT" not in sql_exact.upper()
    assert "LIMIT" in sql_exact.upper()


def test_bigquery_approx_sum_breakdown_uses_approx_top_sum():
    sql = events_sql(EVENTS_BREAKDOWN_SUM_APPROX, dialect="bigquery")
    assert "APPROX_TOP_SUM" in sql.upper()
    assert "APPROX_TOP_COUNT" not in sql.upper()
    sql_exact = events_sql(
        EventsSpec(
            table="events",
            entity="entity_id",
            event_time="occurred_at",
            on="property",
            measure="sum",
            of="amount",
            exact=True,
            breakdowns=("country",),
            top_n=8,
        ),
        dialect="bigquery",
    )
    assert "APPROX_TOP_SUM" not in sql_exact.upper()
    assert "LIMIT" in sql_exact.upper()


def test_snowflake_approx_uniques_uses_approx_count_distinct():
    sql = events_sql(EVENTS, dialect="snowflake")
    assert "APPROX_COUNT_DISTINCT" in sql.upper()
    assert "COUNT(DISTINCT" not in sql.upper().replace("APPROX_COUNT_DISTINCT", "")


def test_snowflake_approx_median_uses_approx_percentile():
    sql = events_sql(EVENTS_MEDIAN, dialect="snowflake")
    assert "approx_percentile" in sql.lower()
    sql_exact = events_sql(EVENTS_MEDIAN_EXACT, dialect="snowflake")
    assert "approx_percentile" not in sql_exact.lower()
    assert "median(" in sql_exact.lower()


def test_snowflake_approx_breakdown_uses_approx_top_k():
    sql = events_sql(EVENTS_BREAKDOWN_APPROX, dialect="snowflake")
    assert "APPROX_TOP_K" in sql.upper()
    assert "FLATTEN" in sql.upper()
    assert "IS NOT NULL" in sql.upper()
    sql_exact = events_sql(EVENTS_BREAKDOWN, dialect="snowflake")
    assert "APPROX_TOP_K" not in sql_exact.upper()
    assert "LIMIT" in sql_exact.upper()


def test_duckdb_approx_breakdown_uses_approx_top_k():
    sql = events_sql(EVENTS_BREAKDOWN_APPROX, dialect="duckdb")
    assert "approx_top_k" in sql.lower()
    sql_exact = events_sql(EVENTS_BREAKDOWN, dialect="duckdb")
    assert "approx_top_k" not in sql_exact.lower()
    assert "LIMIT" in sql_exact.upper()


def test_databricks_approx_breakdown_nests_explode_outside_aggregate():
    for dialect in ("databricks", "spark"):
        sql = events_sql(EVENTS_BREAKDOWN_APPROX, dialect=dialect)
        compact = sql.lower().replace(" ", "")
        assert "approx_top_k" in compact
        assert "explode(fc_tops)" in compact
        assert "explode(approx_top_k" not in compact


def test_clickhouse_approx_breakdown_uses_topk():
    sql = events_sql(EVENTS_BREAKDOWN_APPROX, dialect="clickhouse")
    assert "topk(" in sql.lower().replace(" ", "")


def _clickhouse_queries() -> list[str]:
    # ``cohort_ts`` is a caller's own column here.
    retention = dataclasses.replace(RETENTION_ENTRY, entry_where="cohort_ts IS NOT NULL")
    queries = [retention_sql(retention, "clickhouse"), funnel_sql(FUNNEL, "clickhouse")]
    specs = [
        v
        for k, v in globals().items()
        # ClickHouse refuses a named zone, so EVENTS_TZ has no SQL to check.
        if k.startswith("EVENTS") and isinstance(v, EventsSpec) and k != "EVENTS_TZ"
    ]
    queries += [events_sql(spec, "clickhouse") for spec in specs]
    approx = EVENTS_BREAKDOWN_APPROX
    return [*queries, shared_top_labels_sql([approx, approx], "clickhouse")]


def test_clickhouse_never_names_an_aggregate_like_a_column_its_where_reads():
    """ClickHouse reads the alias inside WHERE too and refuses the query
    (aggregate in WHERE)."""
    assert [c for sql in _clickhouse_queries() for c in aliases_read_in_where(sql)] == []


def test_no_alias_can_replace_a_callers_column_in_a_where():
    """ClickHouse reads our alias there in place of a caller's column of the
    same name, and the answer is silently wrong."""
    assert [a for sql in _clickhouse_queries() for a in unprefixed_beside_caller_sql(sql)] == []


@pytest.mark.parametrize("dialect", SUPPORTED)
def test_a_breakdown_never_rests_on_an_unmatched_null(dialect):
    """ClickHouse fills an unmatched LEFT JOIN row with 0 or empty text, so
    every value read from the joined side is read behind ``fc_hit = 1``."""
    spec = dataclasses.replace(EVENTS_BREAKDOWN_ASOF_BACKFILL, top_n=2)
    for include_other in (True, False):
        sql = events_sql(dataclasses.replace(spec, include_other=include_other), dialect)
        sql = " ".join(sql.split())
        assert "t.fc_hit = 1" in sql
        assert not re.search(r"fc_hit IS|NOT t\.fc_hit", sql)
        for relation in ("attr_0", "attr_0_fb"):
            guarded = f"CASE WHEN {relation}.fc_hit = 1 THEN {relation}.fc_bd_0 END"
            assert guarded in sql
            assert f"{relation}.fc_bd_0" not in sql.replace(guarded, "")


def test_pair_breakdown_stays_exact_limit():
    for dialect in ("bigquery", "snowflake", "duckdb"):
        sql = events_sql(EVENTS_BREAKDOWN_PAIR, dialect=dialect).upper()
        assert "APPROX_TOP" not in sql
        assert "LIMIT" in sql


def test_snowflake_sum_breakdown_has_no_weighted_sketch():
    sql = events_sql(EVENTS_BREAKDOWN_SUM_APPROX, dialect="snowflake")
    assert "APPROX_TOP_K" not in sql.upper()
    assert "LIMIT" in sql.upper()


def test_bigquery_exact_uniques_uses_count_distinct():
    sql = events_sql(EVENTS_UNIQUES_EXACT, dialect="bigquery")
    assert "COUNT(DISTINCT" in sql.upper()
    assert "APPROX_COUNT_DISTINCT" not in sql.upper()


def test_postgres_approx_uniques_falls_back_to_count_distinct():
    sql = events_sql(EVENTS, dialect="postgres")
    assert "COUNT(DISTINCT" in sql.upper()


def test_duckdb_exact_median_uses_median():
    sql = events_sql(EVENTS_MEDIAN_EXACT, dialect="duckdb")
    assert "median(fc_of)" in sql.lower()


@pytest.mark.parametrize("dialect", SUPPORTED)
def test_grid_defines_the_relation_the_query_joins(dialect):
    """The grid CTE must be named exactly what the query references."""
    sql = retention_sql(RETENTION, dialect=dialect)
    assert sql.lstrip().upper().startswith("WITH " + GRID_RELATION.upper())


def test_period_grid_row_counts_are_correct():
    """The grid must be inclusive of both ends: 0..n is n+1 rows."""
    import duckdb

    from factcat import period_grid

    for n in (0, 1, 5, 20):
        rows = duckdb.connect().execute(period_grid(n, "duckdb")).fetchall()
        assert [r[0] for r in rows] == list(range(n + 1))


def test_redshift_falls_back_to_a_union_grid():
    """Redshift has no reachable row generator, so it gets an explicit union."""
    from factcat import period_grid

    grid = period_grid(2, "redshift")
    assert grid.count("UNION ALL") == 2
    assert "GENERATE_SERIES" not in grid.upper()


def test_missing_with_clause_is_loud_not_silent():
    """A query the grid cannot attach to must raise, never emit broken SQL."""
    with pytest.raises(RuntimeError, match="WITH clause"):
        transpile_with_grid("SELECT 1 AS x", "duckdb", 2)


def _literal_body(stmt: str) -> str:
    """The body of the first single-quoted literal, read the way a warehouse
    reads it: the literal ends at the first quote that is not backslash
    escaped. A bare quote inside the note therefore truncates the body, which
    is exactly the bug this guards - measuring from the LAST quote in the
    statement would hide it."""
    start = stmt.index("'") + 1
    i = start
    while i < len(stmt):
        c = stmt[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            return stmt[start:i]
        i += 1
    raise AssertionError("unterminated string literal: " + stmt[-60:])


def _as_the_warehouse_stores_it(body: str) -> str:
    """A single-quoted literal as BigQuery and Snowflake hand it back: both
    process backslash escapes inside the quotes."""
    unescape = {"n": "\n", "t": "\t", "\\": "\\", "'": "'", '"': '"', "`": "`"}
    out: list[str] = []
    i = 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            out.append(unescape.get(body[i + 1], "\\" + body[i + 1]))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


@pytest.mark.parametrize("dialect", sorted(SUPPORTED))
@pytest.mark.parametrize(
    "note",
    [
        json.dumps({"a": 'say "hi"'}),                       # JSON escapes an embedded quote
        json.dumps({"e": "REGEXP_EXTRACT(x, r'\\d+')"}),     # a backslash and a quote together
        json.dumps({"q": "it's"}),                           # a bare apostrophe
        json.dumps({"p": "JSON_VALUE(props, '$.plan')"}),    # the ordinary breakdown expression
    ],
)
def test_a_relation_comment_survives_the_warehouses_own_unescaping(dialect, note):
    """The registry travels as JSON inside a table comment. Two ways to get
    this wrong, both shipped once: escape only the quote and the backslashes
    JSON needs are eaten, so the document stops parsing and every run
    rebuilds an index that already exists; escape only the backslash and a
    bare quote closes the literal early, which is a syntax error.
    Mutation: drop either half of the escaping in _comment_literal."""
    stmt = set_relation_comment('"d"."s"."t"', note, dialect)
    body = _literal_body(stmt)
    # the literal must run to the end of the statement, not stop inside the note
    assert stmt[stmt.index("'") + 1 + len(body) :].lstrip("'").strip() in ("", ")")
    stored = _as_the_warehouse_stores_it(body)
    assert stored == note
    assert json.loads(stored)


def test_a_numeric_breakdown_folds_into_other_without_a_type_clash():
    """`(other)` is a text label, so the value branches of the fold CASE are
    cast to text. A CASE has one type: a numeric or date breakdown column
    against '(other)' is rejected by BigQuery outright ("all THEN/ELSE
    arguments must be coercible to a common type"), which is what an owner
    hit on a real chart. DuckDB coerces silently, so the equivalence
    fixtures cannot see this, and sqlglot does not type-check, so a
    compile-only walk cannot either - the shape is the guard.

    Mutation: drop the CAST from either value branch of the fold.
    """
    for dialect in sorted(SUPPORTED):
        spec = EventsSpec(
            table="events",
            entity="entity_id",
            event_time="occurred_at",
            measure="total",
            breakdowns=("amount_cents",),
            include_other=True,
            top_n=8,
        )
        sql = events_sql(spec, dialect=dialect)
        end = sql.index("fc_fold_0")
        fold = sql[sql.rindex("CASE", 0, end):end]
        # Both value branches must be cast, not "at least two casts nearby":
        # the IS NULL branch reads as redundant and is the only thing giving
        # that arm a type, so it is the one a later edit would drop.
        assert fold.count("THEN CAST(") == 2, (dialect, fold)
        assert "IS NULL THEN CAST(" in " ".join(fold.split()), (dialect, fold)
        assert "(other)" in fold, dialect
        assert "fc_bd_0" in fold, dialect
    # and with the fold off there is nothing to reconcile, so no cast is forced
    plain = events_sql(
        EventsSpec(
            table="events", entity="entity_id", event_time="occurred_at",
            measure="total", breakdowns=("amount_cents",), include_other=False, top_n=8,
        )
    )
    assert "(other)" not in plain


def test_shared_pick_refuses_specs_that_disagree_on_the_axis():
    """Mutation: drop the top_n/exact check and a mismatched spec is ranked silently."""
    with pytest.raises(ValueError, match="same top_n and exact"):
        shared_top_labels_sql(
            [EVENTS_BREAKDOWN, dataclasses.replace(EVENTS_BREAKDOWN, top_n=3)], "bigquery"
        )
    with pytest.raises(ValueError, match="same breakdown count"):
        shared_top_labels_sql([EVENTS_BREAKDOWN, EVENTS_BREAKDOWN_PAIR], "bigquery")


@pytest.mark.parametrize("dialect", SUPPORTED)
def test_generated_sql_carries_no_maintainer_comments(dialect):
    """The SQL tab shows the generated query; reasons for its shape live in the
    Python source. Mutation: put a ``--`` comment back in retention.py -> red."""
    for sql in (
        retention_sql(RETENTION, dialect=dialect),
        retention_sql(RETENTION_ENTRY, dialect=dialect),
        funnel_sql(FUNNEL, dialect=dialect),
    ):
        assert "--" not in sql and "/*" not in sql


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("instant", "CONVERT_TIMEZONE('UTC', occurred_at)"),
        ("utc", "CONVERT_TIMEZONE('UTC', TO_TIMESTAMP_TZ(DATE_PART(EPOCH_NANOSECOND, "
                "CAST(occurred_at AS TIMESTAMP_NTZ)), 9))"),
        ("", "CONVERT_TIMEZONE('UTC', TO_TIMESTAMP_TZ(DATE_PART(EPOCH_NANOSECOND, "
             "CAST(occurred_at AS TIMESTAMP_NTZ)), 9))"),
        ("America/New_York", "CONVERT_TIMEZONE('UTC', TO_TIMESTAMP_TZ(DATE_PART("
                             "EPOCH_NANOSECOND, CONVERT_TIMEZONE('America/New_York', 'UTC', "
                             "occurred_at)), 9))"),
        ("unix_ms", "CONVERT_TIMEZONE('UTC', TO_TIMESTAMP_TZ(occurred_at, 3))"),
    ],
)
def test_snowflake_as_instant_is_a_timestamp_tz_at_utc(kind, expected):
    """A cast to Snowflake's TIMESTAMP is NTZ and drops a TIMESTAMP_TZ's
    offset; every later conversion then reads the wall clock in the session's
    zone. Each kind stays an instant, and a wall clock gets there through an
    epoch, so no step reads the session's TIMEZONE. Proven live in two session
    zones (tests/live/test_live_snowflake.py, every reader of the event time).

    Mutation: return CAST(expr AS TIMESTAMP) for the instant kind -> red."""
    assert as_instant("occurred_at", "snowflake", kind) == expected


def test_snowflake_hour_bounds_on_a_utc_wall_clock_are_wall_clocks():
    """Snowflake compares TIMESTAMP_NTZ with TIMESTAMP_TZ by reading the NTZ in
    the session's zone, so a bound on a UTC wall-clock column must be NTZ too;
    and the three-argument CONVERT_TIMEZONE refuses a TIMESTAMP_TZ outright."""
    ago = splice_placeholders("factcat_hours_ago(24, 'Europe/Berlin', 'utc')", "snowflake")
    assert ago == (
        "DATEADD('hour', -24, CAST(CONVERT_TIMEZONE('UTC', CURRENT_TIMESTAMP()) "
        "AS TIMESTAMP_NTZ))"
    )
    start = splice_placeholders("factcat_current_hour_start('Europe/Berlin', 'utc')", "snowflake")
    assert start == (
        "CAST(CONVERT_TIMEZONE('UTC', DATE_TRUNC('HOUR', "
        "CONVERT_TIMEZONE('Europe/Berlin', CURRENT_TIMESTAMP()))) AS TIMESTAMP_NTZ)"
    )


def test_only_snowflake_names_a_new_instant():
    """A managed table recorded the old instant type; the fingerprint names
    the new one so that table is rebuilt, and only on the warehouse whose
    type changed."""
    assert instant_revision("snowflake") == "timestamp_tz"
    assert instant_revision("bigquery") is None
