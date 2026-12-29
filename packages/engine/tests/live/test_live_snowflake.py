"""Live Snowflake: the one job the mocked suite cannot do.

Skipped unless ``FACTCAT_SF_LIVE_CONFIG`` names a Factcat config file
whose mapping points at an EMPTY events table in a throwaway schema. The
file must not be a working ``.factcat.json``: a real mapping would run the
seven chart shapes against real data and bill a real warehouse for it.

Run with ``-s`` to see the driver's raw column casing on the console.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import pytest

from factcat import RetentionSpec, retention_sql
from factcat._emit import elapsed_days, transpile
from factcat.dialects import splice_elapsed_operands, splice_placeholders
from factcat.warehouses import AdapterError, is_missing_relation
from factcat.warehouses.snowflake import SnowflakeAdapter, _open_connection, list_columns, table_stats
from factcat_app.layout import job_access_from_form, write_access_from_form
from factcat_app.query import (
    _filters_from_form,
    connection_from_form,
    events_sql_from_form,
    funnel_sql_from_form,
    retention_sql_from_form,
    volume_sql_from_form,
)

CONFIG_ENV = "FACTCAT_SF_LIVE_CONFIG"

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        not os.environ.get(CONFIG_ENV), reason=f"{CONFIG_ENV} not set"
    ),
]


@pytest.fixture(scope="module")
def live_config() -> dict:
    path = Path(os.environ[CONFIG_ENV]).expanduser()
    if path.name == ".factcat.json":
        pytest.fail(
            f"{CONFIG_ENV} must not be a working .factcat.json: point it at a "
            "copy whose table is empty"
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    if str(data.get("kind") or "").lower() != "snowflake":
        pytest.fail(f"{CONFIG_ENV} must have kind = snowflake")
    for key in ("table", "entity", "event_time", "event_column"):
        if not str(data.get(key) or "").strip():
            pytest.fail(f"{CONFIG_ENV} has no {key} mapped")
    return data


@pytest.fixture(scope="module")
def adapter(live_config) -> SnowflakeAdapter:
    return SnowflakeAdapter(**connection_from_form(live_config))


def test_select_one_lowers_the_column(adapter):
    """The adapter lowers result columns so every consumer reads the key it
    generated. This is the first place a real driver, not a mock, reports
    what it actually hands back."""
    result = adapter.run("SELECT 1 AS fc_rows")
    assert result.rows == [{"fc_rows": 1}]
    assert result.job_id


def test_record_raw_description_casing(adapter):
    """Print what the driver reports for an unquoted alias, before the
    adapter lowers it. Paste the observed value into the casing docstring
    on ``test_run_returns_dicts`` in ``tests/test_snowflake.py`` so the
    mocked suite states a fact rather than a reading of the docs."""
    ctx = _open_connection(**adapter._connect_kwargs())
    try:
        cur = ctx.cursor()
        try:
            cur.execute("SELECT 1 AS fc_rows")
            raw = [col[0] for col in (cur.description or [])]
        finally:
            cur.close()
    finally:
        ctx.close()
    print(f"\nraw cursor.description names for 'SELECT 1 AS fc_rows': {raw!r}")
    assert len(raw) == 1
    assert raw[0].lower() == "fc_rows"


def test_session_statement_timeout_is_in_force(adapter):
    """The adapter sends STATEMENT_TIMEOUT_IN_SECONDS as a session parameter;
    the warehouse must report it in force, or a stuck statement keeps billing
    after the client has given up waiting. Read back from the session, never
    from our own connect kwargs."""
    result = adapter.run("SHOW PARAMETERS LIKE 'STATEMENT_TIMEOUT_IN_SECONDS' IN SESSION")
    assert result.rows, "the session reports no STATEMENT_TIMEOUT_IN_SECONDS"
    assert int(result.rows[0]["value"]) == int(adapter.timeout)


def _shapes(cfg: dict) -> list[dict]:
    """The seven shapes ``tests.test_cross_adapter`` compiles, on the
    file's own mapping. Breakdown columns are the mapped event and entity
    columns, the only two the file promises exist."""
    base = {
        "kind": "snowflake",
        "table": cfg["table"],
        "entity": cfg["entity"],
        "event_time": cfg["event_time"],
        "measure": "uniques",
        "grain": "day",
        "lookback_days": 30,
        "exact": False,
        "event_column": cfg["event_column"],
        "event_value": str(cfg.get("event_value") or "paid"),
        "reporting_timezone": "Europe/Berlin",
    }
    extras = [
        {},
        {"grain": "week", "range_mode": "last", "range_n": 8, "range_unit": "week"},
        {"grain": "hour", "range_mode": "last", "range_n": 24, "range_unit": "hour"},
        {"grain": "day_of_week"},
        {"grain": "hour_of_day"},
        {"breakdown_column": cfg["event_column"]},
        {
            "breakdowns": [
                {"breakdown_column": cfg["event_column"]},
                {"breakdown_column": cfg["entity"]},
            ]
        },
        {
            "breakdown_column": cfg["event_column"],
            "series": [{"event": "fc_probe_a"}, {"event": "fc_probe_b"}],
        },
        {
            "breakdown_by_series": True,
            "series": [
                {"event": "fc_probe_a", "breakdown_column": cfg["event_column"]},
                {"event": "fc_probe_b"},
            ],
        },
    ]
    return [{**base, **extra} for extra in extras]


@pytest.mark.parametrize("index", range(9))
def test_cross_adapter_shapes_run_on_an_empty_table(adapter, live_config, index):
    """Snowflake has no dry run, so the shapes execute for real. The table is
    empty and the events SQL has no period grid, so every shape must come
    back with no rows; anything else is a real read of someone's data."""
    form = _shapes(live_config)[index]
    result = adapter.run(events_sql_from_form(form))
    assert result.rows == []


def test_table_stats_reads_a_table_and_names_a_missing_one(live_config):
    """Setup's managed-tables list sizes each table with SHOW TABLES; a table
    that is not there must read as missing, not as a failed read."""
    conn = {**connection_from_form(live_config)}
    database, schema, table = str(live_config["table"]).split(".")
    conn.update(database=database, schema=schema)
    got = table_stats(**conn, table=table)
    assert got["name"] == table and got["kind"] == "table"
    assert got["rows"] == 0
    with pytest.raises(Exception) as missing:
        table_stats(**conn, table="FC_NO_SUCH_TABLE")
    assert is_missing_relation(missing.value), str(missing.value)


def test_a_name_with_underscores_is_found_by_its_like_pattern(adapter, live_config):
    """Factcat's own tables (fc_event_names, fc_column_index) have underscores,
    which the LIKE pattern escapes; the escape must still match the name on
    Snowflake. Reads a scratch table in the write destination, then drops it."""
    database = str(live_config.get("write_database") or "").strip()
    schema = str(live_config.get("write_schema") or "").strip()
    if not (database and schema):
        pytest.skip(f"{CONFIG_ENV} has no write destination")
    name = f"FC_TS_PROBE_{uuid.uuid4().hex[:8].upper()}"
    fq = f'"{database}"."{schema}"."{name}"'
    conn = {**connection_from_form(live_config), "database": database, "schema": schema}
    adapter.run(f"CREATE TABLE {fq} (event_name STRING)")
    try:
        stats = table_stats(**conn, table=name.lower())
        relation = list_columns(**conn, table=name)["relation"]
    finally:
        adapter.run(f"DROP TABLE IF EXISTS {fq}")
    assert stats["kind"] == "table" and stats["rows"] == 0
    assert relation["name"] == name and relation["kind"] == "table"


# (time kind, column type, filter, stored values, the kept rows in UTC). The
# reporting zone is Europe/Berlin (UTC+2 in May); the session is put in
# another zone so a bound that reads the session's zone keeps the wrong rows.
EVENT_TIME_CASES = {
    "instant-after-time": (
        {"event_time_tz": "instant"}, "TIMESTAMP_TZ",
        {"op": "after", "value": "2026-05-18", "value_time": "14:00"},
        ["2026-05-18 11:30:00 +0000", "2026-05-18 12:30:00 +0000",
         "2026-05-18 13:30:00 +0200", "2026-05-18 14:30:00 +0200"],
        ["2026-05-18 12:30", "2026-05-18 12:30"],
    ),
    "instant-is-day": (
        {"event_time_tz": "instant"}, "TIMESTAMP_TZ",
        {"op": "is", "value": "2026-05-18"},
        ["2026-05-17 21:30:00 +0000", "2026-05-17 22:30:00 +0000",
         "2026-05-18 21:30:00 +0000", "2026-05-18 22:30:00 +0000"],
        ["2026-05-17 22:30", "2026-05-18 21:30"],
    ),
    "ltz-after-time": (
        {"event_time_tz": "instant"}, "TIMESTAMP_LTZ",
        {"op": "after", "value": "2026-05-18", "value_time": "14:00"},
        ["2026-05-18 11:30:00 +0000", "2026-05-18 12:30:00 +0000",
         "2026-05-18 20:30:00 +0000"],
        ["2026-05-18 12:30", "2026-05-18 20:30"],
    ),
    "epoch-is-day": (
        {"event_time_epoch": "milliseconds"}, "NUMBER",
        {"op": "is", "value": "2026-05-18"},
        ["2026-05-17 21:30:00", "2026-05-17 22:30:00",
         "2026-05-18 21:30:00", "2026-05-18 22:30:00"],
        ["2026-05-17 22:30", "2026-05-18 21:30"],
    ),
    "utc-after-time": (
        {"event_time_tz": "utc"}, "TIMESTAMP_NTZ",
        {"op": "after", "value": "2026-05-18", "value_time": "14:00"},
        ["2026-05-18 11:30:00", "2026-05-18 12:30:00", "2026-05-18 20:30:00"],
        ["2026-05-18 12:30", "2026-05-18 20:30"],
    ),
    # Wall clock in New York (UTC-4 in May): 14:00 in Berlin is 08:00 there.
    "new-york-after-time": (
        {"event_time_tz": "America/New_York"}, "TIMESTAMP_NTZ",
        {"op": "after", "value": "2026-05-18", "value_time": "14:00"},
        ["2026-05-18 07:30:00", "2026-05-18 08:30:00", "2026-05-18 13:00:00"],
        ["2026-05-18 08:30", "2026-05-18 13:00"],
    ),
}

# Each stored value shown as written: an instant in UTC, an epoch as its UTC time.
SHOW_AS_WRITTEN = {
    "TIMESTAMP_TZ": "CONVERT_TIMEZONE('UTC', occurred_at)",
    "TIMESTAMP_LTZ": "CONVERT_TIMEZONE('UTC', occurred_at)",
    "TIMESTAMP_NTZ": "occurred_at",
    "NUMBER": "TO_TIMESTAMP_NTZ(occurred_at, 3)",
}


def _literal(typ: str, value: str) -> str:
    if typ == "NUMBER":
        from datetime import datetime, timezone

        at = datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
        return str(int(at.timestamp() * 1000))
    return f"'{value}'"


@pytest.mark.parametrize("session_zone", ["America/Los_Angeles", "Asia/Tokyo"])
@pytest.mark.parametrize("case", list(EVENT_TIME_CASES))
def test_an_event_time_filter_keeps_the_rows_of_the_reporting_zone(adapter, case, session_zone):
    """Runs the generated filter over literal rows, so no table is read or
    written. The kept rows must not depend on the session's TIMEZONE."""
    mapping, typ, row, stored, kept = EVENT_TIME_CASES[case]
    form = {"kind": "snowflake", "event_time": "occurred_at", **mapping,
            "reporting_timezone": "Europe/Berlin",
            "filters": [{"column": "occurred_at", "type": typ, **row}]}
    where = _filters_from_form(form)
    select = splice_placeholders(
        transpile(f"SELECT occurred_at FROM t WHERE {where}", "snowflake"), "snowflake"
    )
    values = ", ".join(f"({_literal(typ, v)})" for v in stored)
    sql = (
        f"WITH t AS (SELECT column1::{typ} AS occurred_at FROM VALUES {values}) "
        f"SELECT TO_VARCHAR({SHOW_AS_WRITTEN[typ]}, 'YYYY-MM-DD HH24:MI') AS v "
        f"FROM ({select}) ORDER BY 1"
    )
    ctx = _open_connection(**adapter._connect_kwargs())
    try:
        cur = ctx.cursor()
        try:
            cur.execute(f"ALTER SESSION SET TIMEZONE = '{session_zone}'")
            cur.execute(sql)
            got = [r[0] for r in cur.fetchall()]
        finally:
            cur.close()
    finally:
        ctx.close()
    assert got == kept, sql


def _upper_ident(name: str) -> str:
    return name.strip().strip('"').upper()


def test_job_access_passes_on_the_sandbox_role_and_warehouse(live_config):
    """Setup's job check on a login that can run queries: the session comes
    up on the mapped role and warehouse, and the probe says so."""
    out = job_access_from_form(live_config)
    assert out["status"] == "ok", {k: v for k, v in out.items() if k != "error"}
    assert out["warehouse"] == _upper_ident(live_config["warehouse"])
    if str(live_config.get("role") or "").strip():
        assert out["role"] == _upper_ident(live_config["role"])


def test_job_access_takes_a_quoted_role_and_warehouse(live_config):
    """The driver puts both names verbatim into the login; a quoted spelling
    of the stored upper-case names must still bind them."""
    role = str(live_config.get("role") or "").strip()
    if not role:
        pytest.skip(f"{CONFIG_ENV} maps no role")
    warehouse = _upper_ident(live_config["warehouse"])
    out = job_access_from_form(
        {**live_config, "warehouse": f'"{warehouse}"', "role": f'"{_upper_ident(role)}"'}
    )
    assert out["status"] == "ok", {k: v for k, v in out.items() if k != "error"}
    assert out["warehouse"] == warehouse
    assert out["role"] == _upper_ident(role)


@pytest.mark.parametrize("pick", ["FC_NO_SUCH_WAREHOUSE", "quoted lower-case twin"])
def test_job_access_denies_a_warehouse_the_role_cannot_use(live_config, pick):
    """A role without USAGE still connects, with no warehouse bound; the probe
    must read that back as a denial, not a pass. A warehouse the role cannot
    see answers the same as one that does not exist. The quoted lower-case
    twin of the mapped name is another warehouse."""
    warehouse = (
        f'"{_upper_ident(live_config["warehouse"]).lower()}"'
        if pick.startswith("quoted") else pick
    )
    out = job_access_from_form({**live_config, "warehouse": warehouse})
    assert out["status"] == "denied", {k: v for k, v in out.items() if k != "error"}
    assert out["reason"] == "no_usage"
    assert "no current warehouse" in out["error"]


def test_write_access_reads_the_grants_on_the_write_destination(live_config):
    """SHOW GRANTS reports grantee_name as the stored role name, which the
    grant check compares exactly; a quoted or lower-cased mismatch would read
    as no privileges."""
    if not str(live_config.get("write_schema") or "").strip():
        pytest.skip(f"{CONFIG_ENV} has no write destination")
    out = write_access_from_form(live_config)
    assert out["status"] == "ok", {k: v for k, v in out.items() if k != "error"}
    assert out["create_table"] is True


def test_automatic_clustering_is_read_as_on_then_off(adapter, live_config):
    """Setup's "automatic clustering is off" note needs the value read, not
    guessed: a clustered table reads ON, and OFF once reclustering is
    suspended. The probe table lives in the write destination and is dropped."""
    database = str(live_config.get("write_database") or "").strip()
    schema = str(live_config.get("write_schema") or "").strip()
    if not (database and schema):
        pytest.skip(f"{CONFIG_ENV} has no write destination")
    name = f"FC_PROBE_{uuid.uuid4().hex[:8].upper()}"
    fq = f'"{database}"."{schema}"."{name}"'
    conn = {**connection_from_form(live_config), "database": database, "schema": schema}
    adapter.run(f"CREATE TABLE {fq} (event_name STRING, at DATE) CLUSTER BY (event_name)")
    try:
        first = list_columns(**conn, table=name)["relation"]
        adapter.run(f"ALTER TABLE {fq} SUSPEND RECLUSTER")
        second = list_columns(**conn, table=name)["relation"]
    finally:
        adapter.run(f"DROP TABLE IF EXISTS {fq}")
    assert [c.upper() for c in first["clustering"]] == ["EVENT_NAME"]
    assert first["automatic_clustering"] is True
    assert second["automatic_clustering"] is False


@pytest.mark.parametrize("session_zone", ["America/Los_Angeles", "Asia/Tokyo"])
@pytest.mark.parametrize("typ", ["TIMESTAMP_TZ", "TIMESTAMP_LTZ"])
def test_a_filter_on_another_instant_column_is_read_in_utc(adapter, typ, session_zone):
    """A timestamp column that is not the event time is filtered in UTC, as on
    BigQuery, and the kept rows do not move with the session's TIMEZONE.
    Literal rows only: nothing is read from a table or written."""
    form = {"kind": "snowflake", "event_time": "occurred_at",
            "filters": [{"column": "renewed_at", "type": typ, "op": "after",
                         "value": "2026-05-18", "value_time": "14:00"},
                        {"column": "renewed_at", "type": typ, "date_part": "day_of_month",
                         "op": "is", "value": "18"}]}
    select = splice_placeholders(
        transpile(f"SELECT renewed_at FROM t WHERE {_filters_from_form(form)}", "snowflake"),
        "snowflake",
    )
    rows = ["2026-05-18 13:30:00 +0000", "2026-05-18 14:30:00 +0000",
            "2026-05-18 15:30:00 +0200", "2026-05-18 23:30:00 +0000",
            "2026-05-19 00:30:00 +0000"]
    values = ", ".join(f"('{v}')" for v in rows)
    sql = (
        f"WITH t AS (SELECT column1::{typ} AS renewed_at FROM VALUES {values}) "
        "SELECT TO_VARCHAR(CONVERT_TIMEZONE('UTC', renewed_at), 'YYYY-MM-DD HH24:MI') "
        f"FROM ({select}) ORDER BY 1"
    )
    ctx = _open_connection(**adapter._connect_kwargs())
    try:
        cur = ctx.cursor()
        try:
            cur.execute(f"ALTER SESSION SET TIMEZONE = '{session_zone}'")
            cur.execute(sql)
            got = [r[0] for r in cur.fetchall()]
        finally:
            cur.close()
    finally:
        ctx.close()
    assert got == ["2026-05-18 14:30", "2026-05-18 23:30"], sql


# One history, written in each event-time kind Snowflake maps. Each row is
# (entity, event, the instant in UTC, the offset a TIMESTAMP_TZ row is written
# at). The reporting zone is Europe/Berlin (UTC+2 in May); the comment is each
# row's Berlin time. Several rows sit within an hour of a Berlin midnight or of
# the funnel's 24 hours, so reading a value in the session's zone, or dropping
# a written offset, moves it.
ZONED_EVENTS = [
    ("u9", "a", "2026-05-16 21:59", "+00:00"),  # Sat 16th 23:59, before the range
    ("u1", "a", "2026-05-17 21:30", "+00:00"),  # Sun 17th 23:30
    ("u2", "a", "2026-05-17 22:30", "+02:00", "basic"),  # Mon 18th 00:30
    ("u1", "b", "2026-05-18 21:00", "+02:00"),  # Mon 18th 23:00, 23h30 after u1's a
    ("u2", "b", "2026-05-18 21:29", "-07:00"),  # Mon 18th 23:29, 22h59 after u2's a
    ("u3", "a", "2026-05-18 22:30", "+00:00"),  # Tue 19th 00:30
    ("u3", "b", "2026-05-19 23:00", "+00:00"),  # Wed 20th 01:00, 24h30 after u3's a
    ("u9", "b", "2026-05-20 22:00", "+00:00"),  # Thu 21st 00:00, after the range
    # Plan records, an hour either side of the range's start (Sun 17th 00:00)
    # and end (Thu 21st 00:00). Not charted; only "Value at" reads them.
    ("u1", "p", "2026-05-16 21:00", "+09:00", "basic"),  # Sat 16th 23:00
    ("u1", "p", "2026-05-16 23:00", "-07:00", "pro"),  # Sun 17th 01:00
    ("u2", "p", "2026-05-20 21:00", "+02:00", "pro"),  # Wed 20th 23:00
    ("u2", "p", "2026-05-20 23:00", "+09:00", "max"),  # Thu 21st 01:00
]



def _zoned_literal(kind: str, utc: str, offset: str) -> str:
    at = datetime.fromisoformat(utc).replace(tzinfo=timezone.utc)
    if kind in ("tz", "ltz"):
        sign = 1 if offset[0] == "+" else -1
        shift = sign * timedelta(hours=int(offset[1:3]), minutes=int(offset[4:6]))
        return f"'{(at + shift).strftime('%Y-%m-%d %H:%M:%S')} {offset}'"
    if kind == "ntz_utc":
        return f"'{at.strftime('%Y-%m-%d %H:%M:%S')}'"
    if kind == "ntz_new_york":
        local = at.astimezone(ZoneInfo("America/New_York"))
        return f"'{local.strftime('%Y-%m-%d %H:%M:%S')}'"
    return str(int(at.timestamp() * 1000))


ZONED_KINDS = {
    "tz": ("TIMESTAMP_TZ", {"event_time_tz": "instant"}),
    "ltz": ("TIMESTAMP_LTZ", {"event_time_tz": "instant"}),
    "ntz_utc": ("TIMESTAMP_NTZ", {"event_time_tz": "utc"}),
    "ntz_new_york": ("TIMESTAMP_NTZ", {"event_time_tz": "America/New_York"}),
    "epoch_ms": ("NUMBER(18,0)", {"event_time_tz": "utc", "event_time_epoch": "milliseconds"}),
}

RANGE = {"range_mode": "custom", "custom_kind": "absolute", "range_unit": "day",
         "start_date": "2026-05-17", "end_date": "2026-05-20"}


def _d(day: int) -> date:
    return date(2026, 5, day)


def _h(day: int, hour: int) -> datetime:
    return datetime(2026, 5, day, hour)


def _series(rows: list[dict], key: str = "bucket") -> dict:
    return {r[key]: int(r["value"]) for r in rows}


def _summed(rows: list[dict]) -> dict:
    """The volume panel's rows per (bucket, event), summed per bucket."""
    out: dict = {}
    for r in rows:
        out[r["bucket"]] = out.get(r["bucket"], 0) + int(r["value"])
    return out


def _by_plan(rows: list[dict]) -> dict:
    return {(r["bucket"], r["plan"]): int(r["value"]) for r in rows}


def _retained(rows: list[dict]) -> set:
    return {(r["cohort"], int(r["period_index"]), int(r["cohort_size"]))
            for r in rows if int(r["retained_entities"] or 0)}


# (form extras, how the rows are read, what Berlin says) - counted by hand
# from ZONED_EVENTS, never from a run.
ZONED_CONSUMERS = {
    "day": ({"grain": "day"}, _series, {_d(17): 1, _d(18): 3, _d(19): 1, _d(20): 1}),
    # A custom range widens to whole weeks, so both u9 rows are in.
    "week": ({"grain": "week"}, _series, {_d(11): 2, _d(18): 6}),
    "hour": ({"grain": "hour"}, _series, {
        _h(17, 23): 1, _h(18, 0): 1, _h(18, 23): 2, _h(19, 0): 1, _h(20, 1): 1}),
    "hour_of_day": ({"grain": "hour_of_day"}, _series, {0: 2, 1: 1, 23: 3}),
    "volume": ({"grain": "day"}, _summed, {_d(17): 1, _d(18): 3, _d(19): 1, _d(20): 1}),
    # Distinct entities with an a in the seven days to each day: the lookback
    # reaches u9's a on the 16th.
    "active": ({"grain": "day", "series": [{"event": "a", "measure": "active", "window_days": 7}]},
               _series, {_d(17): 2, _d(18): 3, _d(19): 4, _d(20): 4}),
    # The earlier window is the 13th to the 16th: u9's a only.
    "compare": ({"grain": "day", "compare": "previous"},
                lambda rows: {(int(r["fc_cmp"]), r["bucket"]): int(r["value"]) for r in rows},
                {(0, _d(17)): 1, (0, _d(18)): 3, (0, _d(19)): 1, (0, _d(20)): 1, (1, _d(16)): 1}),
    # Each entity's plan as of the range's bounds. A bound read in the
    # session's zone moves by hours and picks the record on the other side.
    "value_at_end": ({"grain": "day", "breakdowns": [
                        {"breakdown_column": "plan", "value_at": "range_end"}]},
                     _by_plan, {(_d(17), "pro"): 1, (_d(18), "pro"): 3,
                                (_d(19), None): 1, (_d(20), None): 1}),
    "value_at_start": ({"grain": "day", "breakdowns": [
                          {"breakdown_column": "plan", "value_at": "range_start"}]},
                       _by_plan, {(_d(17), "basic"): 1, (_d(18), "basic"): 1,
                                  (_d(18), None): 2, (_d(19), None): 1, (_d(20), None): 1}),
    # u1 (23h30) and u2 (22h59) finish inside one day; u3 (24h30) does not.
    # Dropping the written offsets would move u1 to 25h30 and leave one.
    "funnel": ({"funnel_steps": [{"event": "a"}, {"event": "b"}], "funnel_window_days": 1,
                "funnel_range": RANGE},
               lambda rows: [int(r["entities"]) for r in sorted(rows, key=lambda r: r["step_index"])],
               [3, 2]),
    # Cohorts are Berlin days of each entity's first a; the period clock is
    # elapsed 24-hour spans from it.
    "retention": ({"retention_start": {"mode": "event", "event": "a"},
                   "retention_return": {"mode": "event", "event": "b"},
                   "retention_period_days": 1, "retention_n_periods": 3,
                   "retention_cohort_bucket": "day", "retention_range": RANGE},
                  _retained, {(_d(17), 0, 1), (_d(18), 0, 1), (_d(19), 1, 1)}),
}


def _consumer_sql(name: str, form: dict) -> str:
    if name == "funnel":
        return funnel_sql_from_form(form)
    if name == "retention":
        return retention_sql_from_form(form)
    if name == "volume":
        return volume_sql_from_form(form)
    return events_sql_from_form(form)


@pytest.fixture(scope="module")
def zoned_tables(adapter, live_config):
    """One connection holding a temporary table per kind in the write
    destination; they go with the session, and are dropped first anyway."""
    database = str(live_config.get("write_database") or "").strip()
    schema = str(live_config.get("write_schema") or "").strip()
    if not (database and schema):
        pytest.skip(f"{CONFIG_ENV} has no write destination")
    from snowflake.connector import DictCursor

    tag = uuid.uuid4().hex[:8].upper()
    ctx = _open_connection(**adapter._connect_kwargs())
    names: dict[str, str] = {}
    cur = ctx.cursor(DictCursor)
    try:
        cur.execute("ALTER SESSION SET TIMEZONE = 'UTC'")
        for kind, (typ, _mapping) in ZONED_KINDS.items():
            name = f"{database}.{schema}.FC_ZONE_PROBE_{tag}_{kind.upper()}"
            cur.execute(
                f"CREATE TEMPORARY TABLE {name} (u STRING, ev STRING, ts {typ}, plan STRING)"
            )
            values = ", ".join(
                f"('{u}', '{ev}', {_zoned_literal(kind, at, off)}, "
                f"{repr(plan[0]) if plan else 'NULL'})"
                for u, ev, at, off, *plan in ZONED_EVENTS
            )
            cur.execute(
                f"INSERT INTO {name} SELECT column1, column2, column3::{typ}, column4 "
                f"FROM VALUES {values}"
            )
            names[kind] = name
        yield cur, names
    finally:
        for name in names.values():
            cur.execute(f"DROP TABLE IF EXISTS {name}")
        cur.close()
        ctx.close()


@pytest.mark.parametrize("session_zone", ["America/Los_Angeles", "Asia/Tokyo"])
@pytest.mark.parametrize("consumer", list(ZONED_CONSUMERS))
@pytest.mark.parametrize("kind", list(ZONED_KINDS))
def test_every_reader_of_the_event_time_counts_in_the_reporting_zone(
    zoned_tables, kind, consumer, session_zone
):
    """Every report on every event-time kind, run on the same rows in two
    session zones, against counts made by hand in Berlin. A value read in the
    session's zone, or a TIMESTAMP_TZ whose offset is dropped, moves a row
    across a midnight or out of the funnel's day."""
    cur, names = zoned_tables
    _typ, mapping = ZONED_KINDS[kind]
    extras, read, expected = ZONED_CONSUMERS[consumer]
    form = {"kind": "snowflake", "table": names[kind], "entity": "u", "event_time": "ts",
            "event_column": "ev", "event_values": ["a", "b"], "measure": "total",
            "reporting_timezone": "Europe/Berlin", **mapping, **RANGE, **extras}
    sql = _consumer_sql(consumer, form)
    cur.execute(f"ALTER SESSION SET TIMEZONE = '{session_zone}'")
    cur.execute(sql)
    rows = [{k.lower(): v for k, v in r.items()} for r in cur.fetchall()]
    assert read(rows) == expected, sql


@pytest.mark.parametrize("compare", ["", "previous"])
def test_a_group_column_called_fc_roll_sits_beside_the_active_flag(zoned_tables, compare):
    """The Active flag gives way to a caller's column of its name. Counted by
    hand from ZONED_EVENTS: entities with an a in the 7 days to each Berlin
    day, and the b rows of the day, split by the row's own plan."""
    cur, names = zoned_tables
    name = f"{names['tz']}_ROLL"
    cur.execute("ALTER SESSION SET TIMEZONE = 'UTC'")
    cur.execute(f"CREATE TEMPORARY TABLE {name} AS SELECT u, ev, ts, plan AS fc_roll FROM {names['tz']}")
    try:
        form = {"kind": "snowflake", "table": name, "entity": "u", "event_time": "ts",
                "event_column": "ev", "reporting_timezone": "Europe/Berlin", "grain": "day",
                "exact": True, "breakdown_column": "fc_roll", "compare": compare,
                "series": [{"event": "a", "measure": "active", "window_days": 7},
                           {"event": "b", "measure": "total"}],
                **ZONED_KINDS["tz"][1], **RANGE}
        cur.execute(events_sql_from_form(form))
        rows = [{k.lower(): v for k, v in r.items()} for r in cur.fetchall()]
    finally:
        cur.execute(f"DROP TABLE IF EXISTS {name}")
    got = {(int(r.get("fc_cmp", 0)), int(r["fc_roll_"]), r["bucket"], r["fc_roll"]): int(r["value"])
           for r in rows}
    want = {(0, 1, _d(17), None): 2, (0, 1, _d(18), None): 2, (0, 1, _d(19), None): 3,
            (0, 1, _d(20), None): 3, (0, 1, _d(18), "basic"): 1, (0, 1, _d(19), "basic"): 1,
            (0, 1, _d(20), "basic"): 1, (0, 0, _d(18), None): 2, (0, 0, _d(20), None): 1}
    if compare:
        want[(1, 1, _d(16), None)] = 1
    assert got == want


@pytest.mark.parametrize("session_zone", ["America/Los_Angeles", "Asia/Tokyo"])
@pytest.mark.parametrize("kind", list(ZONED_KINDS))
def test_a_range_in_hours_keeps_the_same_rows_in_every_session_zone(
    zoned_tables, kind, session_zone
):
    """"Last 2 hours" without the hour in progress: its bounds are the
    start of the hour two hours back and the start of this hour, compared with
    the column as stored. Rows written relative to the start of this UTC hour
    (Berlin's hours start with UTC's): 30 minutes before it, and the first
    second of the range, are kept; one second before the range, and one minute
    into this hour, are not."""
    cur, names = zoned_tables
    typ, mapping = ZONED_KINDS[kind]
    top = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    rows = [("kept", top - timedelta(minutes=30)), ("first", top - timedelta(hours=2)),
            ("early", top - timedelta(hours=2, seconds=1)),
            ("current", top + timedelta(minutes=1))]
    name = f"{names[kind]}_HOURS"
    cur.execute("ALTER SESSION SET TIMEZONE = 'UTC'")
    cur.execute(f"CREATE TEMPORARY TABLE {name} (u STRING, ev STRING, ts {typ})")
    try:
        values = ", ".join(
            f"('{u}', 'a', {_zoned_literal(kind, at.strftime('%Y-%m-%d %H:%M:%S'), '+05:30')})"
            for u, at in rows
        )
        cur.execute(f"INSERT INTO {name} SELECT column1, column2, column3::{typ} FROM VALUES {values}")
        form = {"kind": "snowflake", "table": name, "entity": "u", "event_time": "ts",
                "event_column": "ev", "event_values": ["a"], "measure": "uniques",
                "reporting_timezone": "Europe/Berlin", "grain": "hour", "range_mode": "last",
                "range_n": 2, "range_unit": "hour", "include_current": False, **mapping}
        sql = events_sql_from_form(form)
        cur.execute(f"ALTER SESSION SET TIMEZONE = '{session_zone}'")
        cur.execute(sql)
        got = {r["BUCKET"]: int(r["VALUE"]) for r in cur.fetchall()}
    finally:
        cur.execute(f"DROP TABLE IF EXISTS {name}")
    assert got == {
        _berlin_hour(top - timedelta(hours=2)): 1,
        _berlin_hour(top - timedelta(minutes=30)): 1,
    }, sql


def _berlin_hour(at: datetime) -> datetime:
    local = at.astimezone(ZoneInfo("Europe/Berlin")).replace(tzinfo=None)
    return local.replace(minute=0, second=0, microsecond=0)


@pytest.mark.parametrize("session_zone", ["America/Los_Angeles", "Asia/Tokyo"])
def test_a_date_entry_is_midnight_utc_whatever_the_session_zone(adapter, session_zone):
    """Retention's elapsed clock from a DATE entry to a zoned event reads the
    DATE as midnight UTC, as BigQuery does. Literal rows only: nothing is read
    from a table or written."""
    days = splice_elapsed_operands(
        transpile(f"SELECT {elapsed_days('d', 'e', 'snowflake')} AS n FROM t", "snowflake"),
        "snowflake",
    )
    sql = (
        "WITH t AS (SELECT CAST('2026-05-18' AS DATE) AS d, column1::TIMESTAMP_TZ AS e, "
        "column2 AS k FROM VALUES ('2026-05-18 20:00:00 +0000', 1), "
        "('2026-05-19 03:00:00 +0000', 2), ('2026-05-19 01:00:00 +0200', 3)) "
        f"SELECT n FROM ({days.replace('FROM t', ', k FROM t')}) ORDER BY k"
    )
    ctx = _open_connection(**adapter._connect_kwargs())
    try:
        cur = ctx.cursor()
        try:
            cur.execute(f"ALTER SESSION SET TIMEZONE = '{session_zone}'")
            cur.execute(sql)
            got = [r[0] for r in cur.fetchall()]
        finally:
            cur.close()
    finally:
        ctx.close()
    # 20 hours, 27 hours, and 23 hours (01:00 at +02:00 is 23:00 UTC).
    assert got == [0, 1, 0], sql


OWN_NAMES = ("offset_days", "period_index", "within_period_offset")


@pytest.mark.parametrize("on_or_after", [False, True])
@pytest.mark.parametrize("used", ["", *OWN_NAMES])
def test_retention_on_a_table_with_our_column_names(adapter, used, on_or_after):
    """One account that starts on 1 Jan and returns on day 8, on made-up rows
    whose own columns carry all three names and always say 2."""
    own = ", ".join(f"2 AS {name}" for name in OWN_NAMES)
    rows = " UNION ALL ".join(
        f"SELECT 'a' AS account, '{ev}' AS ev, TIMESTAMP '2026-01-{day} 00:00:00' AS ts, {own}"
        for ev, day in (("start", "01"), ("back", "09"))
    )
    spec = RetentionSpec(
        table=f"({rows}) AS p",
        entity="account",
        entity_time="ts",
        event_time="ts",
        period_days=7,
        n_periods=2,
        retained="ev = 'back'" + (f" AND {used} >= 0" if used else ""),
        on_or_after=on_or_after,
    )
    sql = retention_sql(spec, dialect="snowflake")
    if used:
        with pytest.raises(AdapterError, match="(?i)ambiguous"):
            adapter.run(sql)
        return
    kept = [int(r["retained_entities"]) for r in adapter.run(sql).rows]
    assert kept == ([1, 1, 0] if on_or_after else [0, 1, 0])
