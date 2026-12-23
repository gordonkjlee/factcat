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
from pathlib import Path

import pytest

from factcat.warehouses.snowflake import SnowflakeAdapter, _open_connection
from factcat_app.layout import job_access_from_form, write_access_from_form
from factcat_app.query import connection_from_form, events_sql_from_form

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
