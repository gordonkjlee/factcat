"""The Funnel screen: form to FunnelSpec, its endpoints, and its persistence.

Values are executed on DuckDB through the same spec the app builds; the
warehouse adapters are mocked, as everywhere in this suite.
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import duckdb
import pytest
from fastapi.testclient import TestClient

from factcat.warehouses import AdapterError, BytesCapError, QueryResult
from factcat_app.config import DEFAULTS, FUNNEL_KEYS
from factcat_app.main import app
from factcat_app.query import (
    WAREHOUSE_KINDS,
    funnel_provisional,
    funnel_range_days,
    funnel_rows,
    funnel_spec_from_form,
    funnel_sql_from_form,
)
from tests._node import require_node


def _form(**extra):
    base = {
        "kind": "bigquery",
        "project": "p",
        "location": "EU",
        "table": "analytics.events",
        "entity": "account_id",
        "event_time": "occurred_at",
        "event_column": "event_name",
        "funnel_steps": [{"event": "signup_started"}, {"event": "signup_completed"}],
        "funnel_window_days": 7,
        "funnel_range": {
            "range_mode": "custom",
            "custom_kind": "absolute",
            "start_date": "2026-11-01",
            "end_date": "2026-11-30",
        },
    }
    base.update(extra)
    return base


# --- form -> spec ------------------------------------------------------------


def test_event_steps_with_filter_chips_become_card_predicates():
    spec = funnel_spec_from_form(
        _form(
            funnel_steps=[
                {"event": "signup_started"},
                {
                    "event": "signup_completed",
                    "filters": [
                        {"column": "platform", "type": "STRING", "op": "is", "value": "ios"}
                    ],
                },
            ]
        )
    )
    assert spec.steps == (
        "event_name = 'signup_started'",
        "event_name = 'signup_completed' AND platform = 'ios'",
    )
    assert spec.step_labels == ("signup_started", "signup_completed")
    assert spec.entity == "account_id"
    assert "user_id" not in funnel_sql_from_form(_form())


def test_sql_step_is_interpolated_as_written_and_labelled():
    spec = funnel_spec_from_form(
        _form(
            funnel_steps=[
                {"event": "signup_started"},
                {"mode": "sql", "sql": "event_name = 'invoice_paid' AND amount > 0"},
            ]
        )
    )
    assert spec.steps[1] == "event_name = 'invoice_paid' AND amount > 0"
    assert spec.step_labels[1] == "Step 2 (SQL)"


def test_a_label_overrides_the_default():
    spec = funnel_spec_from_form(
        _form(
            funnel_steps=[
                {"event": "signup_started", "label": "Started"},
                {"mode": "sql", "sql": "amount > 0", "label": "Paid"},
            ]
        )
    )
    assert spec.step_labels == ("Started", "Paid")


def test_sql_mode_ignores_a_stale_event_and_event_mode_ignores_stale_sql():
    spec = funnel_spec_from_form(
        _form(
            funnel_steps=[
                {"mode": "event", "event": "a", "sql": "x > 1"},
                {"mode": "sql", "event": "b", "sql": "y > 2"},
            ]
        )
    )
    assert spec.steps == ("event_name = 'a'", "y > 2")


def test_window_is_elapsed_days_and_no_limit_is_none():
    assert funnel_spec_from_form(_form(funnel_window_days=3)).within_days == 3
    assert funnel_spec_from_form(_form(funnel_window_days="")).within_days == DEFAULTS["funnel_window_days"]
    assert funnel_spec_from_form(_form(funnel_no_limit=True, funnel_window_days=0)).within_days is None
    sql = funnel_sql_from_form(_form(funnel_window_days=7))
    assert "INTERVAL '168' HOUR" in sql
    assert "INTERVAL" not in funnel_sql_from_form(_form(funnel_no_limit=True)).split("step_1 AS")[1].split("counts AS")[0]


@pytest.mark.parametrize("bad", [0, 366, -1, "seven", 1.5])
def test_window_outside_one_to_365_is_refused(bad):
    with pytest.raises(ValueError, match="Complete within"):
        funnel_spec_from_form(_form(funnel_window_days=bad))


def test_range_picks_who_enters_and_does_not_bound_later_steps():
    """Mutation: pass the range as ``where`` instead of ``entry_where`` -> red."""
    spec = funnel_spec_from_form(_form())
    assert "2026-11-01" in spec.entry_where
    assert "2026-12-01" in spec.entry_where  # end-exclusive day after the range
    # ``where`` reaches every step, so it may carry only the start, which no
    # later step can precede: the end of the range must not be there.
    assert "2026-11-01" in spec.where
    assert "2026-12-01" not in spec.where
    assert " < " not in spec.where


def test_range_comes_from_funnel_range_not_the_events_range_keys():
    spec = funnel_spec_from_form(
        _form(range_mode="custom", start_date="2020-01-01", end_date="2020-01-02")
    )
    assert "2020-01-01" not in spec.entry_where
    assert "2026-11-01" in spec.entry_where


def test_an_events_range_key_does_not_leak_into_the_funnel_range():
    """Mutation: keep the form's Events range keys under ``funnel_range`` -> red."""
    spec = funnel_spec_from_form(
        _form(
            funnel_range={"range_mode": "last", "range_n": 7, "range_unit": "day"},
            include_current=False,
            exclude_current=True,
        )
    )
    # Last 7 days runs to now unless the Funnel's own range says otherwise.
    assert " < " not in spec.entry_where


def test_missing_range_defaults_to_the_last_30_days():
    spec = funnel_spec_from_form(_form(funnel_range={}))
    assert "INTERVAL 30 DAY" in funnel_sql_from_form(_form(funnel_range={}))
    assert spec.entry_where


def test_source_is_setups_table_entity_and_timestamp():
    spec = funnel_spec_from_form(_form())
    assert spec.table == '"p"."analytics"."events"'
    assert "occurred_at" in spec.event_time


def test_sql_keeps_the_row_fuse_and_its_comment():
    sql = funnel_sql_from_form(_form(query_row_limit_run=50))
    assert sql.rstrip().endswith(
        'LIMIT 50 -- safety cap, not meant to be hit; adjust "Most rows in a result" in Setup'
    )
    assert "FACTCAT_" not in sql.upper()


# --- refusals ----------------------------------------------------------------


@pytest.mark.parametrize(
    "steps",
    [[], [{"event": "a"}]],
    ids=["none", "one"],
)
def test_fewer_than_two_steps_asks_for_a_second(steps):
    with pytest.raises(ValueError, match="^Add a second step to run a funnel\\.$"):
        funnel_spec_from_form(_form(funnel_steps=steps))


@pytest.mark.parametrize(
    "step",
    [{}, {"event": ""}, {"mode": "sql", "sql": "  "}],
    ids=["blank", "no_event", "blank_sql"],
)
def test_an_empty_step_is_named(step):
    with pytest.raises(ValueError, match="^Pick an event for step 2, or write a condition\\.$"):
        funnel_spec_from_form(_form(funnel_steps=[{"event": "a"}, step]))


def test_more_than_ten_steps_is_refused():
    with pytest.raises(ValueError, match="at most 10"):
        funnel_spec_from_form(_form(funnel_steps=[{"event": "a"}] * 11))


@pytest.mark.parametrize(
    "sql",
    [
        "amount > 0; DROP TABLE x",
        "amount > 0 -- comment",
        "amount > 0 /* x */",
        "SELECT 1",
        "select account_id from t",
    ],
)
def test_step_sql_is_guarded_like_breakdown_expressions(sql):
    with pytest.raises(ValueError, match=(
        r"^Step 2 must be one condition, such as plan = 'pro'\. "
        r"It cannot hold a semicolon, a comment or a SELECT\.$"
    )):
        funnel_spec_from_form(_form(funnel_steps=[{"event": "a"}, {"mode": "sql", "sql": sql}]))


def test_event_step_without_an_event_column_is_refused():
    with pytest.raises(ValueError, match="event column"):
        funnel_spec_from_form(_form(event_column=""))
    spec = funnel_spec_from_form(
        _form(
            event_column="",
            funnel_steps=[{"mode": "sql", "sql": "a = 1"}, {"mode": "sql", "sql": "b = 2"}],
        )
    )
    assert spec.steps == ("a = 1", "b = 2")


def test_no_entity_is_refused_rather_than_defaulted():
    with pytest.raises(ValueError, match="entity is required"):
        funnel_spec_from_form(_form(entity=""))


# --- values on DuckDB ---------------------------------------------------------


EVENTS = [
    # A: enters on the range's last day, converts the next day -> counts.
    ("A", "signup", "2026-11-30 22:00:00"),
    ("A", "paid", "2026-12-01 09:00:00"),
    # B: did step 1 before the range, and again inside it -> enters at the later one.
    ("B", "signup", "2026-10-20 10:00:00"),
    ("B", "signup", "2026-11-10 10:00:00"),
    ("B", "paid", "2026-11-12 10:00:00"),
    # C: enters, converts 8 days later -> outside a 7-day window.
    ("C", "signup", "2026-11-05 10:00:00"),
    ("C", "paid", "2026-11-13 10:00:01"),
    # D: converts before the range only -> never enters.
    ("D", "signup", "2026-10-01 10:00:00"),
    ("D", "paid", "2026-10-02 10:00:00"),
]


@pytest.fixture()
def con(monkeypatch) -> duckdb.DuckDBPyConnection:
    # DuckDB is admitted only here, to execute the app's own SQL.
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE main.events (account_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMP)"
    )
    connection.executemany("INSERT INTO main.events VALUES (?, ?, ?)", EVENTS)
    return connection


def _run_duckdb(con, form: dict) -> list[tuple]:
    form = {**form, "kind": "duckdb", "table": "memory.main.events", "event_time_tz": "reporting"}
    return con.execute(funnel_sql_from_form(form)).fetchall()


def _counts(rows):
    return [r[2] for r in rows]


def test_values_entry_in_range_conversion_after_range_end_counts(con):
    """Mutation: AND the range end into ``where`` -> A stops converting, red."""
    form = _form(funnel_steps=[{"event": "signup"}, {"event": "paid"}])
    # Entered: A, B, C (D only before the range). Converted within 7 days: A, B.
    assert _counts(_run_duckdb(con, form)) == [3, 2]


def test_values_no_limit_lets_the_slow_converter_through(con):
    form = _form(funnel_steps=[{"event": "signup"}, {"event": "paid"}], funnel_no_limit=True)
    assert _counts(_run_duckdb(con, form)) == [3, 3]


def test_values_range_end_excludes_a_later_entry(con):
    form = _form(
        funnel_steps=[{"event": "signup"}, {"event": "paid"}],
        funnel_range={
            "range_mode": "custom",
            "custom_kind": "absolute",
            "start_date": "2026-11-01",
            "end_date": "2026-11-29",
        },
    )
    # A's only signup is on 30 Nov, now after the range: B and C enter.
    assert _counts(_run_duckdb(con, form)) == [2, 1]


# --- rates -------------------------------------------------------------------


def test_funnel_rows_compute_previous_and_drop_off_once():
    rows = funnel_rows(
        [
            {"step_index": 1, "step_label": "b", "entities": 2906, "pct_of_first": 60.39},
            {"step_index": 0, "step_label": "a", "entities": 4812, "pct_of_first": 100.0},
            {"step_index": 2, "step_label": "c", "entities": 1544, "pct_of_first": 32.09},
        ]
    )
    assert [r["step_index"] for r in rows] == [0, 1, 2]
    assert rows[0]["pct_of_previous"] is None
    assert rows[0]["dropped"] is None
    assert rows[1]["pct_of_previous"] == 60.39
    assert rows[1]["dropped"] == 1906
    assert rows[2]["pct_of_previous"] == 53.13
    assert rows[2]["dropped"] == 1362


def test_funnel_rows_with_nobody_at_step_one_has_no_rate():
    rows = funnel_rows(
        [
            {"step_index": 0, "step_label": "a", "entities": 0, "pct_of_first": None},
            {"step_index": 1, "step_label": "b", "entities": 0, "pct_of_first": None},
        ]
    )
    assert rows[1]["pct_of_previous"] is None
    assert rows[1]["pct_of_first"] is None
    assert rows[1]["dropped"] == 0


# --- persistence --------------------------------------------------------------


EVENTS_STATE = {
    "series": [{"event": "opened"}],
    "range_mode": "previous",
    "range_unit": "week",
    "start_date": "2025-01-01",
    "filters": [{"column": "country", "op": "is", "value": "DE"}],
    "measure": "total",
}


def _seed_events(tmp_path) -> dict:
    cfg = {
        "project": "p",
        "location": "EU",
        "table": "analytics.events",
        "entity": "account_id",
        "event_time": "occurred_at",
        **EVENTS_STATE,
    }
    (tmp_path / "factcat.json").write_text(json.dumps(cfg), encoding="utf-8")
    return cfg


def _stored(tmp_path) -> dict:
    return json.loads((tmp_path / "factcat.json").read_text(encoding="utf-8"))


def test_funnel_save_writes_its_keys_and_never_an_events_key(tmp_path):
    """Mutation: save the whole body in /api/funnel/save -> red."""
    _seed_events(tmp_path)
    res = TestClient(app).post(
        "/api/funnel/save",
        json={
            "funnel_steps": [{"event": "a"}, {"mode": "sql", "sql": "b = 1"}],
            "funnel_window_days": 14,
            "funnel_no_limit": True,
            "funnel_range": {"range_mode": "last", "range_n": 7, "range_unit": "day"},
            # What a careless client might also send: the Events keys.
            "series": [{"event": "hijacked"}],
            "range_mode": "custom",
            "start_date": "1999-01-01",
            "filters": [],
            "measure": "uniques",
        },
    )
    assert res.json()["ok"] and res.json()["report"]["kind"] == "funnel"
    stored = _stored(tmp_path)
    for key, value in EVENTS_STATE.items():
        assert stored[key] == value, key
    assert stored["funnel_steps"][1] == {"mode": "sql", "sql": "b = 1"}
    assert stored["funnel_window_days"] == 14
    assert stored["funnel_no_limit"] is True
    assert stored["funnel_range"]["range_n"] == 7


def test_funnel_run_saves_only_funnel_keys(monkeypatch, tmp_path):
    _seed_events(tmp_path)
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = {**_form(), "series": [{"event": "hijacked"}], "range_mode": "custom"}
    assert TestClient(app).post("/api/funnel/run", json=body).json()["ok"] is True
    stored = _stored(tmp_path)
    for key, value in EVENTS_STATE.items():
        assert stored[key] == value, key
    assert stored["funnel_steps"] == body["funnel_steps"]


def test_funnel_keys_are_defaults():
    for key in FUNNEL_KEYS:
        assert key in DEFAULTS


# --- page and rail ---------------------------------------------------------------


def _mapped(tmp_path, **extra):
    cfg = {
        "project": "p",
        "location": "EU",
        "table": "analytics.events",
        "entity": "account_id",
        "event_time": "occurred_at",
        "event_column": "event_name",
        "event_names": ["signup", "paid"],
        **extra,
    }
    (tmp_path / "factcat.json").write_text(json.dumps(cfg), encoding="utf-8")


def test_funnel_page_renders_with_the_rail_entry(tmp_path):
    _mapped(tmp_path, entity_label="Account")
    client = TestClient(app)
    html = client.get("/funnel").text
    assert '<a href="/funnel" class="rail-item active">Funnel</a>' in html
    assert "Steps, in order" in html
    assert "Complete within" in html
    assert "No limit" in html
    assert ">Accounts</th>" in html
    assert "% of step 1" in html and "% of previous" in html and "Dropped" in html
    assert "/api/funnel/run" in html and "/api/funnel/estimate" in html
    assert "setChartEmpty" in html and "/static/waiting.jpg" in html
    assert "Add a second step to run a funnel." in html
    events = client.get("/events").text
    assert '<a href="/funnel" class="rail-item">Funnel</a>' in events
    assert events.index('href="/events"') < events.index('href="/funnel"')


def test_entity_word_falls_back_to_the_id_column(tmp_path):
    _mapped(tmp_path, entity_label="")
    assert ">account_id</th>" in TestClient(app).get("/funnel").text


def test_no_event_column_says_steps_are_sql(tmp_path):
    _mapped(tmp_path, event_column="")
    html = TestClient(app).get("/funnel").text
    assert 'id="no-event-column" class="hint">' in html
    assert 'id="refresh-events" class="linkish" hidden' in html


def test_funnel_page_gates_chrome_on_capabilities_not_kind():
    from pathlib import Path

    from factcat_app.main import APP_DIR

    text = (Path(APP_DIR) / "templates" / "funnel.html").read_text(encoding="utf-8")
    assert 'CAPABILITIES.has("dry_run")' in text
    assert 'CAPABILITIES.has("scan_cap")' in text
    assert 'kind === "bigquery"' not in text
    assert "kind == 'bigquery'" not in text


# --- endpoints ----------------------------------------------------------------


def test_sql_endpoint_compiles_without_a_warehouse(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("compiling must not connect")

    monkeypatch.setattr("factcat_app.main.connect", boom)
    body = TestClient(app).post("/api/funnel/sql", json=_form()).json()
    assert body["ok"] is True
    assert "step_0" in body["sql"]


def test_sql_endpoint_returns_the_copy_for_a_one_step_funnel():
    res = TestClient(app).post("/api/funnel/sql", json=_form(funnel_steps=[{"event": "a"}]))
    assert res.status_code == 400
    assert res.json()["error"] == "Add a second step to run a funnel."


def test_run_returns_rows_with_rates(monkeypatch):
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(
        rows=[
            {"step_index": 0, "step_label": "signup_started", "entities": 10, "pct_of_first": 100.0},
            {"step_index": 1, "step_label": "signup_completed", "entities": 4, "pct_of_first": 40.0},
        ]
    )
    captured = {}

    def fake_connect(kind, **kw):
        captured["kind"] = kind
        captured.update(kw)
        return warehouse

    monkeypatch.setattr("factcat_app.main.connect", fake_connect)
    body = TestClient(app).post("/api/funnel/run", json=_form()).json()
    assert body["ok"] is True
    assert body["rows"][1]["pct_of_previous"] == 40.0
    assert body["rows"][1]["dropped"] == 6
    assert body["truncated"] is False
    assert captured["kind"] == "bigquery"
    assert captured["maximum_bytes_billed"] == 10 * 1024**3
    sql = warehouse.run.call_args.args[0]
    assert "step_1" in sql and "account_id" in sql


def test_run_one_step_is_a_400_with_the_copy(monkeypatch):
    monkeypatch.setattr("factcat_app.main.connect", lambda *a, **kw: MagicMock())
    res = TestClient(app).post(
        "/api/funnel/run",
        json=_form(funnel_steps=[{"event": "a"}, {"event": ""}]),
    )
    assert res.status_code == 400
    assert res.json()["error"] == "Pick an event for step 2, or write a condition."


def test_run_cap_rejection_is_flagged(monkeypatch):
    warehouse = MagicMock()
    warehouse.run.side_effect = BytesCapError(
        "too big", bytes_processed=20 * 1024**3, maximum_bytes_billed=10 * 1024**3
    )
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    res = TestClient(app).post("/api/funnel/run", json=_form())
    assert res.status_code == 400
    body = res.json()
    assert body["over_cap"] is True
    assert body["bytes"] == 20 * 1024**3
    assert body["cap"] == 10 * 1024**3
    assert "step_0" in body["sql"]


def test_run_warehouse_failure_returns_sql_and_no_cap_flag(monkeypatch):
    warehouse = MagicMock()
    warehouse.run.side_effect = AdapterError("syntax error at [3:1]")
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/funnel/run", json=_form()).json()
    assert body["ok"] is False
    assert "over_cap" not in body
    assert body["error"] == "syntax error at [3:1]"


def test_run_flags_truncation_at_the_row_limit(monkeypatch):
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(
        rows=[
            {"step_index": 0, "step_label": "a", "entities": 2, "pct_of_first": 100.0},
            {"step_index": 1, "step_label": "b", "entities": 1, "pct_of_first": 50.0},
        ]
    )
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/funnel/run", json=_form(query_row_limit_run=2)).json()
    assert body["truncated"] is True
    assert body["limit"] == 2


def test_estimate_is_a_dry_run(monkeypatch):
    warehouse = MagicMock()
    seen = {}

    def fake_run(sql, *, dry_run=False):
        seen["dry_run"] = dry_run
        seen["sql"] = sql
        return QueryResult(rows=[], bytes_processed=1500)

    warehouse.run.side_effect = fake_run
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/funnel/estimate", json=_form()).json()
    assert body == {"ok": True, "bytes": 1500, "cap": 10 * 1024**3, "over_cap": False}
    assert seen["dry_run"] is True
    assert "step_1" in seen["sql"]


def test_estimate_over_cap_still_returns_bytes(monkeypatch):
    warehouse = MagicMock()
    warehouse.run.side_effect = BytesCapError(
        "too big", bytes_processed=20 * 1024**3, maximum_bytes_billed=10 * 1024**3
    )
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/funnel/estimate", json=_form()).json()
    assert body["ok"] is True
    assert body["over_cap"] is True
    assert body["bytes"] == 20 * 1024**3


def test_a_lower_case_entity_plural_still_starts_the_heading_and_caption_capitalised(tmp_path):
    """Setup stores the label as typed; the table head and the caption open with it."""
    _mapped(tmp_path, entity_label="account", entity_label_plural="accounts")
    html = TestClient(app).get("/funnel").text
    assert ">Accounts</th>" in html
    assert 'const ENTITIES = "Accounts";' in html


# --- range days for the caption ----------------------------------------------

_CLOCK = datetime(2026, 11, 18, 10, 30, tzinfo=timezone.utc)  # a Wednesday


@pytest.mark.parametrize(
    ("funnel_range", "first", "last"),
    [
        ({"range_mode": "last", "range_n": 30, "range_unit": "day", "include_current": True},
         "2026-10-19", "2026-11-18"),
        ({"range_mode": "last", "range_n": 7, "range_unit": "day", "include_current": False},
         "2026-11-11", "2026-11-17"),
        # A funnel has no buckets: a hand-edited week or month Last-N is
        # bounded as the day default, so the caption must say those days.
        ({"range_mode": "last", "range_n": 2, "range_unit": "week"}, "2026-10-19", "2026-11-18"),
        ({"range_mode": "this", "range_unit": "month"}, "2026-11-01", "2026-11-18"),
        ({"range_mode": "previous", "range_unit": "week"}, "2026-11-09", "2026-11-15"),
        ({"range_mode": "custom", "custom_kind": "relative", "rel_start_n": 10,
          "rel_end_n": 3}, "2026-11-08", "2026-11-15"),
        ({"range_mode": "custom", "custom_kind": "absolute",
          "start_date": "2026-11-01", "end_date": "2026-11-30"}, "2026-11-01", "2026-11-30"),
    ],
)
def test_range_days_are_the_days_the_entry_bound_admits(funnel_range, first, last):
    assert funnel_range_days(_form(funnel_range=funnel_range), _CLOCK) == {
        "range_first": first,
        "range_last": last,
    }


def test_range_days_honour_sunday_weeks():
    form = _form(week_start="sunday", funnel_range={"range_mode": "previous", "range_unit": "week"})
    assert funnel_range_days(form, _CLOCK) == {
        "range_first": "2026-11-08",
        "range_last": "2026-11-14",
    }


_WEEK = {"range_mode": "this", "range_unit": "week"}


def test_sql_endpoint_returns_the_range_days(monkeypatch):
    monkeypatch.setattr("factcat_app.query._now_in_zone", lambda form: _CLOCK)
    body = TestClient(app).post("/api/funnel/sql", json=_form(funnel_range=_WEEK)).json()
    assert body["range_first"] == "2026-11-16"
    assert body["range_last"] == "2026-11-18"


def test_run_returns_the_range_days(monkeypatch):
    _freeze(monkeypatch, _CLOCK)
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda *a, **kw: warehouse)
    prev = {"range_mode": "previous", "range_unit": "month"}
    body = TestClient(app).post("/api/funnel/run", json=_form(funnel_range=prev)).json()
    assert body["ok"] is True
    assert (body["range_first"], body["range_last"]) == ("2026-10-01", "2026-10-31")


def test_caption_takes_its_days_from_the_server():
    """A second derivation of the range in the page drifts from the query."""
    from factcat_app.main import APP_DIR

    text = (Path(APP_DIR) / "templates" / "funnel.html").read_text(encoding="utf-8")
    assert "rangeDays" not in text
    assert "data.range_first" in text and "data.range_last" in text


def _freeze(monkeypatch, instant):
    """The app's clock stopped at ``instant``, whatever zone it is asked in."""

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr("factcat_app.query.datetime", Frozen)


_UTC_TODAY = datetime.now(timezone.utc).date()
_OPEN = {"range_mode": "last", "range_n": 7, "range_unit": "day", "include_current": True}


@pytest.mark.parametrize(
    ("zone", "utc_time", "shift"),
    [
        ("UTC", time(12, 0), 0),
        ("Pacific/Auckland", time(23, 30), 1),
        ("America/Los_Angeles", time(3, 0), -1),
    ],
)
def test_an_open_range_ends_on_the_reporting_zones_today(monkeypatch, zone, utc_time, shift):
    """Mutations that must fail: send None for an open range; take the last
    day from UTC instead of the reporting zone."""
    _freeze(monkeypatch, datetime.combine(_UTC_TODAY, utc_time, tzinfo=timezone.utc))
    want = (_UTC_TODAY + timedelta(days=shift)).isoformat()
    form = _form(funnel_range=_OPEN, reporting_timezone=zone)
    assert funnel_range_days(form)["range_last"] == want

    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda *a, **kw: warehouse)
    client = TestClient(app)
    assert client.post("/api/funnel/run", json=form).json()["range_last"] == want
    assert client.post("/api/funnel/sql", json=form).json()["range_last"] == want


def test_a_closed_range_keeps_its_own_last_day(monkeypatch):
    _freeze(monkeypatch, datetime.combine(_UTC_TODAY, time(23, 30), tzinfo=timezone.utc))
    closed = {**_OPEN, "include_current": False}
    form = _form(funnel_range=closed, reporting_timezone="Pacific/Auckland")
    assert funnel_range_days(form)["range_last"] == _UTC_TODAY.isoformat()


def test_run_sends_the_day_it_asked_on_when_the_job_crosses_midnight(monkeypatch):
    """Mutation that must fail: read the clock again after the job for the
    day the page captions against."""
    asked = datetime.combine(_UTC_TODAY, time.max, tzinfo=timezone.utc)
    clock = {"now": asked}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"].astimezone(tz)

    monkeypatch.setattr("factcat_app.query.datetime", Clock)

    def run(sql, **kw):
        clock["now"] = asked + timedelta(minutes=5)
        return QueryResult(rows=[])

    warehouse = MagicMock()
    warehouse.run.side_effect = run
    monkeypatch.setattr("factcat_app.main.connect", lambda *a, **kw: warehouse)
    body = TestClient(app).post("/api/funnel/run", json=_form(funnel_range=_OPEN)).json()
    assert body["ok"] is True, body
    assert body["asked_on"] == _UTC_TODAY.isoformat()
    assert body["range_last"] == body["asked_on"]


def test_run_takes_its_range_and_its_day_from_one_clock_reading(monkeypatch):
    """Mutation that must fail: let the range take a reading of its own."""
    start = datetime.combine(_UTC_TODAY, time(12), tzinfo=timezone.utc)
    reads = {"n": 0}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            reads["n"] += 1
            return (start + timedelta(days=reads["n"])).astimezone(tz)

    monkeypatch.setattr("factcat_app.query.datetime", Clock)
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda *a, **kw: warehouse)
    body = TestClient(app).post("/api/funnel/run", json=_form(funnel_range=_OPEN)).json()
    assert body["ok"] is True, body
    assert body["range_last"] == body["asked_on"]


def test_run_sends_the_reporting_zones_day(monkeypatch):
    _freeze(monkeypatch, datetime.combine(_UTC_TODAY, time(23, 30), tzinfo=timezone.utc))
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda *a, **kw: warehouse)
    form = _form(funnel_range=_OPEN, reporting_timezone="Pacific/Auckland")
    body = TestClient(app).post("/api/funnel/run", json=form).json()
    assert body["asked_on"] == (_UTC_TODAY + timedelta(days=1)).isoformat()


def _caption_under_node(data: dict, browser_today: str = "1999-01-01") -> subprocess.CompletedProcess:
    """The page's own captionFor, run where the browser's clock reads
    ``browser_today``."""
    from factcat_app.main import APP_DIR

    source = (Path(APP_DIR) / "templates" / "funnel.html").read_text(encoding="utf-8")
    functions = "\n".join(
        re.search(rf"^function {name}\(.*?^}}$", source, re.S | re.M).group(0)
        for name in ("dayLabel", "captionFor")
    )
    script = (
        "const RealDate = Date;\n"
        f'const NOW = RealDate.parse("{browser_today}T12:00:00Z");\n'
        "globalThis.Date = class extends RealDate {\n"
        "  constructor(...args) { if (args.length) super(...args); else super(NOW); }\n"
        "  static now() { return NOW; }\n"
        "};\n"
        'const ENTITIES = "Accounts";\nconst ENTITY_LABELLED = true;\nconst ENTITY_AN = "an account";\n'
        f"{functions}\n"
        f"process.stdout.write(captionFor({{funnel_window_days: 7}}, {json.dumps(data)}));"
    )
    return subprocess.run(
        [require_node(), "-e", script],
        capture_output=True, text=True, encoding="utf-8",
    )


def test_page_captions_the_last_day_the_server_sent():
    """Mutation that must fail: fall back to the browser's today when
    ``range_last`` is missing."""
    sent = _caption_under_node(
        {"range_first": "2026-11-12", "range_last": "2026-11-18", "asked_on": "2027-01-02"}
    )
    assert sent.returncode == 0, sent.stderr
    assert "between 12 Nov 2026 and 18 Nov 2026" in sent.stdout
    # No server path omits the last day; if one did, the page fails rather than guesses.
    missing = _caption_under_node(
        {"range_first": "2026-11-12", "range_last": None, "asked_on": "2027-01-02"}
    )
    assert missing.returncode != 0 and missing.stdout == ""


_MAY = "may still convert"


@pytest.mark.parametrize("provisional", [True, False])
def test_page_says_may_still_convert_only_when_the_server_does(provisional):
    """Mutation that must fail: decide from the range's last day and today."""
    data = {
        "range_first": "2026-11-01",
        "range_last": "2026-11-11",
        "asked_on": "2026-11-18",
        "provisional": provisional,
    }
    got = _caption_under_node(data, "2026-11-18")
    assert got.returncode == 0, got.stderr
    assert (_MAY in got.stdout) is provisional, got.stdout


def _closed_on(last: str, days: int, zone: str = "UTC", **extra) -> dict:
    rng = {"range_mode": "custom", "custom_kind": "absolute",
           "start_date": "2026-01-01", "end_date": last}
    return _form(funnel_range=rng, funnel_window_days=days, reporting_timezone=zone, **extra)


def _at(zone: str, *parts: int) -> datetime:
    from zoneinfo import ZoneInfo

    return datetime(*parts, tzinfo=ZoneInfo(zone))


@pytest.mark.parametrize(
    ("last", "days", "now", "provisional"),
    [
        # Worked by hand: the last entrant can arrive at 23:59:59 on the
        # range's last day, so its window closes that many 24-hour days
        # after the next midnight.
        ("2026-11-11", 7, (2026, 11, 18, 23, 59), True),
        ("2026-11-11", 7, (2026, 11, 19, 0, 0), False),
        ("2026-11-10", 7, (2026, 11, 18, 12, 0), False),
    ],
)
def test_provisional_is_counted_in_elapsed_days(last, days, now, provisional):
    form = _closed_on(last, days)
    assert funnel_provisional(form, _at("UTC", *now)) is provisional


@pytest.mark.parametrize(
    ("last", "now", "provisional"),
    [
        # London springs forward on 29 March 2026: that day is 23 hours, so
        # a window opened at its midnight closes at 01:00 on 30 March.
        ("2026-03-28", (2026, 3, 30, 0, 30), True),
        ("2026-03-28", (2026, 3, 30, 1, 0), False),
        # London falls back on 25 October 2026: that day is 25 hours, so the
        # window closes at 23:00 on 25 October.
        ("2026-10-24", (2026, 10, 25, 22, 30), True),
        ("2026-10-24", (2026, 10, 25, 23, 30), False),
    ],
)
def test_provisional_follows_the_hours_across_a_clock_change(last, now, provisional):
    """Mutation that must fail: count calendar days from the range's last day."""
    form = _closed_on(last, 1, "Europe/London")
    assert funnel_provisional(form, _at("Europe/London", *now)) is provisional


@pytest.mark.parametrize(
    ("last", "now", "provisional"),
    [
        # A wall-clock column's window adds wall-clock hours: the last entrant
        # of 28 March (23:59:59) closes at 00:00 on 30 March whatever the
        # clocks did, so 00:30 is closed; the last of 24 October closes at
        # 00:00 on 26 October, so 23:30 on the 25th is still open.
        ("2026-03-28", (2026, 3, 30, 0, 30), False),
        ("2026-10-24", (2026, 10, 25, 23, 30), True),
    ],
)
def test_provisional_on_a_wall_clock_column_follows_the_wall_clock(last, now, provisional):
    """Mutation that must fail: take the elapsed-UTC path for a reporting column."""
    form = _closed_on(last, 1, "Europe/London", event_time_tz="reporting")
    assert funnel_provisional(form, _at("Europe/London", *now)) is provisional


def test_provisional_is_true_while_the_range_runs_or_has_no_limit():
    now = _at("UTC", 2026, 11, 18, 12, 0)
    assert funnel_provisional(_form(funnel_range=_OPEN), now) is True
    assert funnel_provisional({**_closed_on("2020-01-01", 1), "funnel_no_limit": True}, now) is True


def test_run_sends_provisional_from_its_one_clock_reading(monkeypatch):
    """Mutation that must fail: leave the flag out of the run's answer."""
    _freeze(monkeypatch, datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc))
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda *a, **kw: warehouse)
    client = TestClient(app)
    assert client.post("/api/funnel/run", json=_closed_on("2026-11-11", 7)).json()["provisional"] is True
    assert client.post("/api/funnel/run", json=_closed_on("2026-11-10", 7)).json()["provisional"] is False


@pytest.mark.parametrize(
    ("asked_on", "browser_today", "when"),
    [
        ("2026-12-31", "2027-01-01", "between 20 Dec and 31 Dec"),
        ("2027-01-01", "2026-12-31", "between 20 Dec 2026 and 31 Dec 2026"),
    ],
)
def test_page_prints_the_year_against_the_servers_day(asked_on, browser_today, when):
    """Mutation that must fail: take the current year from the browser."""
    data = {"range_first": "2026-12-20", "range_last": "2026-12-31", "asked_on": asked_on}
    got = _caption_under_node(data, browser_today)
    assert got.returncode == 0, got.stderr
    assert f"{when}, then each later step" in got.stdout, got.stdout


def test_page_does_not_caption_without_the_servers_day():
    got = _caption_under_node({"range_first": "2026-11-12", "range_last": "2026-11-18"})
    assert got.returncode != 0 and got.stdout == ""


def test_page_never_reads_its_own_clock_for_the_caption():
    from factcat_app.main import APP_DIR

    text = (Path(APP_DIR) / "templates" / "funnel.html").read_text(encoding="utf-8")
    assert "new Date()" not in text and "Date.now" not in text


def test_page_has_no_clock_fallback_for_the_last_day():
    from factcat_app.main import APP_DIR

    text = (Path(APP_DIR) / "templates" / "funnel.html").read_text(encoding="utf-8")
    assert "const to = data.range_last;" in text
    assert "data.range_last ||" not in text
