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
from pathlib import Path

import pytest

from factcat._emit import elapsed_days, transpile
from factcat.dialects import splice_elapsed_operands, splice_placeholders
from factcat.warehouses import is_missing_relation
from factcat.warehouses.snowflake import SnowflakeAdapter, _open_connection, list_columns, table_stats
from factcat_app.layout import job_access_from_form, write_access_from_form
from factcat_app.query import _filters_from_form, connection_from_form, events_sql_from_form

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
