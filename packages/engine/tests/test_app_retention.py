"""The Retention screen: form to RetentionSpec, its endpoints, its persistence,
and the cell states and Average the page draws.

Values are executed on DuckDB through the same spec the app builds; the
warehouse adapters are mocked, as everywhere in this suite.
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import duckdb
import pytest
from fastapi.testclient import TestClient

from factcat.warehouses import AdapterError, BytesCapError, QueryResult
from factcat_app.config import DEFAULTS, FUNNEL_KEYS, RETENTION_KEYS
from factcat_app.main import APP_DIR, app
from factcat_app.query import (
    RETENTION_PERIOD_PRESETS,
    WAREHOUSE_KINDS,
    retention_caption,
    retention_ensure_epoch,
    retention_range_days,
    retention_rows,
    retention_source_form,
    retention_spec_from_form,
    retention_sql_from_form,
)
from tests._node import require_node
from tests.conftest import RETAINED

TEMPLATES = Path(APP_DIR) / "templates"


def _form(**extra):
    base = {
        "kind": "bigquery",
        "project": "p",
        "location": "EU",
        "table": "analytics.events",
        "entity": "account_id",
        "entity_label": "Account",
        "entity_label_plural": "Accounts",
        "event_time": "occurred_at",
        "event_column": "event_name",
        "retention_start": {"mode": "event", "event": "signup_completed"},
        "retention_return": {"mode": "event", "event": "session_started"},
        "retention_period_days": 7,
        "retention_n_periods": 8,
        "retention_range": {
            "range_mode": "custom",
            "custom_kind": "absolute",
            "start_date": "2026-11-01",
            "end_date": "2026-11-30",
        },
    }
    base.update(extra)
    return base


PAYMENTS_SOURCE = {
    "mode": "table",
    "dataset": "billing",
    "table_name": "payments",
    "table": "billing.payments",
    "entity": "subscription_id",
    "event_time": "paid_at",
    "entry_time": "sub_start",
    "event_time_tz": "instant",
    "entity_label_plural": "Subscriptions",
    "location": "US",
    "columns": [
        {"name": "subscription_id", "type": "STRING"},
        {"name": "paid_at", "type": "TIMESTAMP"},
        {"name": "sub_start", "type": "DATE"},
        {"name": "status", "type": "STRING"},
    ],
}


def _other(**extra):
    base = {
        "retention_source": dict(PAYMENTS_SOURCE),
        "retention_start": {"mode": "any"},
        "retention_return": {"mode": "sql", "sql": RETAINED},
        "retention_period_days": 35,
    }
    return _form(**{**base, **extra})


# --- form -> spec ------------------------------------------------------------


@pytest.mark.parametrize("days", RETENTION_PERIOD_PRESETS)
def test_each_preset_is_its_number_of_days(days):
    assert retention_spec_from_form(_form(retention_period_days=days)).period_days == days


@pytest.mark.parametrize("days", [2, 10, 28, 35, 90, 365, "45"])
def test_a_custom_period_is_any_whole_number_of_days(days):
    """Mutation: snap the period to the nearest preset (a period enum) -> red."""
    assert retention_spec_from_form(_form(retention_period_days=days)).period_days == int(days)


@pytest.mark.parametrize("bad", [0, 366, -7, 1.5, "week", True])
def test_a_period_outside_whole_days_is_refused(bad):
    with pytest.raises(ValueError, match=r"^Period must be a whole number of days, 1 to 365\.$"):
        retention_spec_from_form(_form(retention_period_days=bad))


@pytest.mark.parametrize("bad", [0, 61, 2.5, "eight"])
def test_show_periods_outside_one_to_sixty_is_refused(bad):
    with pytest.raises(ValueError, match=r"^Show periods must be 1 to 60\.$"):
        retention_spec_from_form(_form(retention_n_periods=bad))


def test_defaults_are_one_day_periods_0_to_7_by_day_over_the_last_30_days():
    assert DEFAULTS["retention_period_days"] == 1
    assert DEFAULTS["retention_n_periods"] == 7
    assert DEFAULTS["retention_cohort_bucket"] == "auto"
    assert DEFAULTS["retention_on_or_after"] is False
    assert DEFAULTS["retention_range"]["range_n"] == 30
    form = {k: v for k, v in _form().items() if not k.startswith("retention_period")}
    form.pop("retention_n_periods")
    form.pop("retention_range")
    spec = retention_spec_from_form(form)
    assert (spec.period_days, spec.n_periods, spec.on_or_after) == (1, 7, False)
    assert "'day'" in spec.cohort_bucket


@pytest.mark.parametrize(
    ("days", "unit"), [(1, "day"), (7, "week"), (30, "month"), (35, "week"), (14, "week")]
)
def test_grouping_follows_the_period_until_it_is_picked(days, unit):
    spec = retention_spec_from_form(_form(retention_period_days=days))
    assert f"'{unit}'" in spec.cohort_bucket
    assert "cohort_ts" in spec.cohort_bucket


@pytest.mark.parametrize("grouping", ["day", "week", "month"])
@pytest.mark.parametrize("days", [1, 7, 35])
def test_grouping_never_changes_the_period(grouping, days):
    """Cohort rows are sugar over cohort_bucket; period_days stays the caller's.

    Mutation: derive period_days from the grouping -> red."""
    spec = retention_spec_from_form(
        _form(retention_period_days=days, retention_cohort_bucket=grouping)
    )
    assert spec.period_days == days
    assert f"'{grouping}'" in spec.cohort_bucket


def test_an_unknown_grouping_is_refused():
    with pytest.raises(ValueError, match="Group cohorts by"):
        retention_spec_from_form(_form(retention_cohort_bucket="quarter"))


def test_on_or_after_is_the_mode_and_on_is_the_default():
    assert retention_spec_from_form(_form()).on_or_after is False
    assert retention_spec_from_form(_form(retention_on_or_after=True)).on_or_after is True


def test_event_cards_with_filter_chips_become_predicates():
    spec = retention_spec_from_form(
        _form(
            retention_start={
                "mode": "event",
                "event": "signup_completed",
                "filters": [{"column": "plan", "type": "STRING", "op": "is_not", "value": "internal"}],
            }
        )
    )
    assert spec.entry_where.startswith("event_name = 'signup_completed' AND ")
    assert "plan" in spec.entry_where and "'internal'" in spec.entry_where
    assert spec.retained == "event_name = 'session_started'"
    assert spec.entity == "account_id"
    assert "user_id" not in retention_sql_from_form(_form())


def test_any_event_is_explicit_and_shown_as_true():
    spec = retention_spec_from_form(
        _form(retention_start={"mode": "any"}, retention_return={"mode": "any"})
    )
    assert spec.entry_where is None
    assert spec.retained == "TRUE"


def test_any_event_with_a_chip_is_just_the_chip():
    chip = {"column": "plan", "type": "STRING", "op": "is", "value": "pro"}
    spec = retention_spec_from_form(_form(retention_start={"mode": "any", "filters": [chip]}))
    assert spec.entry_where == "plan = 'pro'"


def test_sql_cards_are_interpolated_as_typed():
    """Mutation: drop the SQL branch so a card is only ever an event -> red."""
    spec = retention_spec_from_form(
        _form(
            retention_start={"mode": "sql", "sql": "event_name = 'trial' OR plan = 'pro'"},
            retention_return={"mode": "sql", "sql": "status = 'collected' AND within_period_offset <= 5"},
        )
    )
    assert spec.entry_where == "event_name = 'trial' OR plan = 'pro'"
    assert spec.retained == "status = 'collected' AND within_period_offset <= 5"


def test_sql_mode_ignores_a_stale_event_and_event_mode_ignores_stale_sql():
    spec = retention_spec_from_form(
        _form(
            retention_start={"mode": "event", "event": "a", "sql": "x > 1"},
            retention_return={"mode": "sql", "event": "b", "sql": "y > 2"},
        )
    )
    assert (spec.entry_where, spec.retained) == ("event_name = 'a'", "y > 2")


@pytest.mark.parametrize(
    "card", [{}, {"mode": "event", "event": ""}, {"mode": "sql", "sql": "  "}]
)
def test_nothing_is_assumed_for_retained(card):
    with pytest.raises(ValueError, match=r"^Pick what brings an account back\.$"):
        retention_spec_from_form(_form(retention_return=card))


def test_an_empty_start_card_says_so():
    with pytest.raises(ValueError, match=r"^Pick what starts an account\.$"):
        retention_spec_from_form(_form(retention_start={"mode": "event", "event": ""}))


@pytest.mark.parametrize(
    "sql", ["a = 1; DROP TABLE x", "a = 1 -- tail", "a /* c */ = 1", "SELECT 1", "x = 1 drop y"]
)
@pytest.mark.parametrize(
    ("key", "label"),
    [("retention_start", "Starts when"), ("retention_return", "Counts in a period when")],
)
def test_card_sql_is_guarded_like_funnel_steps(sql, key, label):
    """Mutation: interpolate the card without ``_single_expr`` -> red."""
    with pytest.raises(ValueError) as err:
        retention_spec_from_form(_form(**{key: {"mode": "sql", "sql": sql}}))
    assert str(err.value) == (
        f"\u201c{label}\u201d must be one condition, such as plan = 'pro'. "
        "It cannot hold a semicolon, a comment or a SELECT."
    )


def test_no_entity_is_refused_rather_than_defaulted():
    with pytest.raises(ValueError, match="no default column"):
        retention_spec_from_form(_form(entity=""))


def test_entry_time_may_be_another_column_of_the_same_row():
    spec = retention_spec_from_form(
        _form(retention_start={"mode": "event", "event": "signup_completed", "entry_time": "signup_at"})
    )
    assert "signup_at" in spec.entity_time
    assert "occurred_at" in spec.event_time


# --- the range picks cohorts by each entity's first entry ever -----------------


def test_range_is_cohort_where_on_cohort_ts_only():
    """Mutation: AND the range into entry_where (first-in-range) -> red."""
    spec = retention_spec_from_form(_form())
    assert "cohort_ts" in spec.cohort_where
    assert "2026-11-01" in spec.cohort_where and "2026-12-01" in spec.cohort_where
    assert spec.entry_where == "event_name = 'signup_completed'"
    assert spec.where is None
    assert "2026-11-01" not in spec.retained


def test_range_comes_from_retention_range_not_the_events_range_keys():
    spec = retention_spec_from_form(_form(range_mode="custom", start_date="1999-01-01", end_date="1999-01-02"))
    assert "1999" not in spec.cohort_where


def test_an_hour_range_is_refused_with_copy():
    # The picker offers no hour range; a hand-edited one must still say why.
    from factcat_app.query import _cohort_where

    with pytest.raises(ValueError, match="must be a range of days, weeks or months, not hours"):
        _cohort_where({"range_mode": "last", "range_n": 24, "range_unit": "hour", "grain": "hour"}, "utc")


_CLOCK = datetime(2026, 11, 18, 10, 30, tzinfo=timezone.utc)


def test_range_days_are_the_days_the_cohort_bound_admits():
    form = _form(retention_range={"range_mode": "last", "range_n": 30, "range_unit": "day", "include_current": True})
    assert retention_range_days(form, _CLOCK) == {"range_first": "2026-10-19", "range_last": None}
    form = _form(retention_range={"range_mode": "previous", "range_unit": "month"})
    assert retention_range_days(form, _CLOCK) == {"range_first": "2026-10-01", "range_last": "2026-10-31"}


# --- another table -------------------------------------------------------------


def test_another_table_reads_its_own_table_entity_and_times():
    spec = retention_spec_from_form(_other())
    assert spec.table == '"p"."billing"."payments"'
    assert spec.entity == "subscription_id"
    assert "sub_start" in spec.entity_time and "paid_at" in spec.event_time
    assert spec.entry_where is None
    assert spec.retained == RETAINED
    sql = retention_sql_from_form(_other())
    assert "analytics" not in sql and "account_id" not in sql and "event_name" not in sql


def test_another_table_has_no_event_list():
    with pytest.raises(ValueError, match="this table has no event names, so pick any event"):
        retention_spec_from_form(_other(retention_return={"mode": "event", "event": "paid"}))


def test_another_table_job_runs_where_its_data_is():
    assert retention_source_form(_other())["location"] == "US"
    assert retention_source_form(_form())["location"] == "EU"


def test_another_table_needs_a_table():
    src = {**PAYMENTS_SOURCE, "table": ""}
    with pytest.raises(ValueError, match="Another table"):
        retention_spec_from_form(_other(retention_source=src))


def test_another_tables_epoch_unit_is_its_own_never_setups(tmp_path):
    """Mutation: run the setup-table ``ensure_epoch`` for another table too -> red."""
    (tmp_path / "factcat.json").write_text(json.dumps({"event_time_epoch": "milliseconds"}), encoding="utf-8")
    cols = [{"name": "paid_ts", "type": "INT64"}, {"name": "subscription_id", "type": "STRING"}]
    src = {**PAYMENTS_SOURCE, "event_time": "paid_ts", "entry_time": "", "event_time_tz": "utc", "columns": cols}
    with pytest.raises(ValueError, match="unit is not known yet"):
        retention_ensure_epoch(_other(retention_source=src))
    src["event_time_epoch"] = "seconds"
    form = retention_ensure_epoch(_other(retention_source=src))
    assert "TIMESTAMP_SECONDS(paid_ts)" in retention_sql_from_form(form)


def test_an_epoch_timestamp_cannot_pair_with_a_date_entry():
    cols = [{"name": "paid_ts", "type": "INT64"}, {"name": "sub_start", "type": "DATE"}]
    src = {**PAYMENTS_SOURCE, "event_time": "paid_ts", "event_time_epoch": "seconds", "columns": cols}
    with pytest.raises(ValueError, match="both be Unix epoch numbers, or neither"):
        retention_spec_from_form(_other(retention_source=src))


def test_entities_word_is_the_sources_own_label():
    from factcat_app.query import retention_entities, retention_entity_one

    assert retention_entities(_form()) == "Accounts"
    assert retention_entities(_other()) == "Subscriptions"
    # No label: the id column's own name, as it is spelled.
    assert retention_entities(_other(retention_source={**PAYMENTS_SOURCE, "entity_label_plural": ""})) == "subscription_id"
    assert retention_entities(_form(entity_label="")) == "account_id"
    assert retention_entity_one(_form(entity_label="")) == "an account_id"


# --- values on DuckDB ---------------------------------------------------------


EVENTS = [
    # A: signs up at 23:00; returns 2 hours later (period 0 on the elapsed
    # clock, though the calendar says day 1) and again 25 hours later (period 1).
    ("A", "signup", "2026-11-02 23:00:00", "pro"),
    ("A", "session", "2026-11-03 01:00:00", "pro"),
    ("A", "session", "2026-11-04 00:00:00", "pro"),
    # B: first signed up before the range, again inside it -> not a range cohort.
    ("B", "signup", "2026-10-20 10:00:00", "pro"),
    ("B", "signup", "2026-11-10 10:00:00", "pro"),
    ("B", "session", "2026-11-11 10:00:00", "pro"),
    # C: returns only on day 3.
    ("C", "signup", "2026-11-05 10:00:00", "free"),
    ("C", "session", "2026-11-08 10:00:00", "free"),
    # D: never signs up.
    ("D", "session", "2026-11-06 10:00:00", "free"),
]


@pytest.fixture()
def events_con(monkeypatch) -> duckdb.DuckDBPyConnection:
    # DuckDB is admitted only here, to execute the app's own SQL.
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE main.events (account_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMP, plan VARCHAR)"
    )
    connection.executemany("INSERT INTO main.events VALUES (?, ?, ?, ?)", EVENTS)
    return connection


def _duck(con, form: dict) -> dict[int, float]:
    form = {**form, "kind": "duckdb", "table": "memory.main.events", "event_time_tz": "reporting"}
    cur = con.execute(retention_sql_from_form(form))
    names = [d[0] for d in cur.description]
    rows = [dict(zip(names, r)) for r in cur.fetchall()]
    assert len({r["cohort"] for r in rows}) == 1, rows
    return {r["period_index"]: float(r["retention_pct"]) for r in rows} | {
        -1: rows[0]["cohort_size"]
    }


def _signup_session(**extra):
    base = {
        "retention_start": {"mode": "event", "event": "signup"},
        "retention_return": {"mode": "event", "event": "session"},
        "retention_period_days": 1,
        "retention_n_periods": 3,
        "retention_cohort_bucket": "month",
    }
    return _form(**{**base, **extra})


def test_values_first_ever_entry_in_range_on_the_elapsed_clock(events_con):
    """A and C enter (B first signed up before the range; D never did).

    A's 01:00 return is period 0 because only two hours have elapsed."""
    got = _duck(events_con, _signup_session())
    assert got == {-1: 2, 0: 50.0, 1: 50.0, 2: 0.0, 3: 50.0}


def test_values_on_or_after_counts_a_later_return_in_every_earlier_period(events_con):
    got = _duck(events_con, _signup_session(retention_on_or_after=True))
    assert got == {-1: 2, 0: 100.0, 1: 100.0, 2: 50.0, 3: 50.0}


def test_values_any_event_entry_lets_d_in(events_con):
    got = _duck(events_con, _signup_session(retention_start={"mode": "any"}))
    # A, C, D enter (B's first row is in October). Period 0: A and D (D's
    # entry row is a session); period 3: C.
    assert got[-1] == 3
    assert got[0] == 66.67 and got[3] == 33.33


def test_values_a_chip_on_the_start_card_narrows_entry_not_returns(events_con):
    chip = {"column": "plan", "type": "STRING", "op": "is", "value": "free"}
    got = _duck(events_con, _signup_session(retention_start={"mode": "event", "event": "signup", "filters": [chip]}))
    assert got == {-1: 1, 0: 0.0, 1: 0.0, 2: 0.0, 3: 100.0}


@pytest.mark.parametrize("name", ["offset_days", "period_index", "within_period_offset"])
def test_values_a_table_with_a_column_named_like_ours_reads_the_same(events_con, name):
    """The counts are the first values test's. Reading the table's column would
    put every return in period 2."""
    events_con.execute(f"ALTER TABLE main.events ADD COLUMN {name} INTEGER DEFAULT 2")
    columns = [{"name": name, "type": "INTEGER"}]
    got = _duck(events_con, _signup_session(columns=columns))
    assert got == {-1: 2, 0: 50.0, 1: 50.0, 2: 0.0, 3: 50.0}


def test_values_another_table_is_the_dunning_report(con, monkeypatch):
    """The 35-day dunning definition through the screen's another-table form.
    Ground truth is test_retention_subscription_dunning's, computed by hand."""
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    src = {**PAYMENTS_SOURCE, "table": "memory.main.payments", "event_time_tz": "reporting",
           "columns": [{"name": "sub_start", "type": "DATE"}, {"name": "paid_at", "type": "DATE"}]}
    form = _other(
        kind="duckdb",
        retention_source=src,
        retention_n_periods=2,
        retention_cohort_bucket="month",
        retention_range={"range_mode": "custom", "custom_kind": "absolute",
                         "start_date": "2026-01-01", "end_date": "2026-02-28"},
    )
    cur = con.execute(retention_sql_from_form(form))
    got = {(str(r[0]), r[1]): float(r[4]) for r in cur.fetchall()}
    assert got == {
        ("2026-01-01", 0): 100.0, ("2026-01-01", 1): 66.67, ("2026-01-01", 2): 33.33,
        ("2026-02-01", 0): 100.0, ("2026-02-01", 1): 0.0, ("2026-02-01", 2): 0.0,
    }


# --- cell states and the Average ---------------------------------------------

_NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def _cell(cohort, first, last, size, n, kept):
    return {
        "cohort": cohort, "period_index": n, "cohort_size": size, "retained_entities": kept,
        "retention_pct": round(100.0 * kept / size, 2), "cohort_first_at": first, "cohort_last_at": last,
    }


def _two_cohorts():
    c1 = (date(2026, 10, 1), datetime(2026, 10, 1, tzinfo=timezone.utc), datetime(2026, 10, 7, 20, tzinfo=timezone.utc), 100)
    # Snowflake hands back a naive UTC wall clock; it must read as UTC.
    c2 = (date(2026, 11, 16), datetime(2026, 11, 16), datetime(2026, 11, 22, 20), 50)
    rows = [_cell(*c1, n, k) for n, k in enumerate((60, 40, 30, 20))]
    rows += [_cell(*c2, n, k) for n, k in enumerate((40, 10, 5, 0))]
    return rows


def test_cell_states_against_now():
    """Period n starts for a cohort when its earliest entry is n periods old and
    is complete when its latest entry is n + 1 periods old."""
    out = retention_rows(_two_cohorts(), _form(retention_period_days=7), _NOW)
    states = {(r["cohort"], r["period_index"]): r["state"] for r in out["rows"]}
    assert [states[("2026-10-01", n)] for n in range(4)] == ["complete"] * 4
    # C2: first 16 Nov, last 22 Nov 20:00, now 30 Nov 12:00.
    assert [states[("2026-11-16", n)] for n in range(4)] == [
        "complete", "in_progress", "in_progress", "not_started",
    ]


def test_a_cell_not_started_is_blank_never_zero():
    """Mutation: keep the warehouse's 0.00 for a period nobody has reached -> red."""
    out = retention_rows(_two_cohorts(), _form(retention_period_days=7), _NOW)
    cell = next(r for r in out["rows"] if r["cohort"] == "2026-11-16" and r["period_index"] == 3)
    assert cell["retention_pct"] is None and cell["retained_entities"] is None
    started = next(r for r in out["rows"] if r["cohort"] == "2026-11-16" and r["period_index"] == 2)
    assert started["retention_pct"] == 10.0


def test_average_weights_by_size_over_complete_cells_only():
    """Hand-computed: P0 = (60 + 40) / (100 + 50); P1..P3 are C1 alone, because
    C2 has not finished them. A simple mean of P0 would be 70.

    Mutation: let in-progress cells into the Average -> red."""
    out = retention_rows(_two_cohorts(), _form(retention_period_days=7), _NOW)
    avg = {a["period_index"]: a["retention_pct"] for a in out["average"]}
    assert avg == {0: 66.67, 1: 40.0, 2: 30.0, 3: 20.0}
    assert [a["cohort_size"] for a in out["average"]] == [150, 100, 100, 100]
    assert out["entities"] == 150


def test_average_is_none_where_no_cohort_has_finished():
    rows = [r for r in _two_cohorts() if r["cohort"] == date(2026, 11, 16)]
    out = retention_rows(rows, _form(retention_period_days=7), _NOW)
    assert [a["retention_pct"] for a in out["average"]] == [80.0, None, None, None]


def test_states_use_the_clock_not_fixed_dates():
    now = datetime.now(timezone.utc)
    rows = [_cell(date.today(), now - timedelta(hours=1), now - timedelta(minutes=5), 10, 0, 3)]
    assert retention_rows(rows, _form(retention_period_days=1))["rows"][0]["state"] == "in_progress"


def test_rows_are_json_ready():
    out = retention_rows(_two_cohorts(), _form(retention_period_days=7), _NOW)
    json.dumps(out)
    assert out["rows"][0]["cohort"] == "2026-10-01"


# --- caption -------------------------------------------------------------------


def _plain(segments) -> str:
    """Segments as one string, caller SQL in backticks, for comparing copy."""
    return "".join(f"`{seg['sql']}`" if "sql" in seg else seg["text"] for seg in segments)


def test_caption_names_entry_grouping_rule_and_marks():
    form = _form(retention_cohort_bucket="week")
    cells = retention_rows(_two_cohorts(), form, _NOW)["rows"]
    days = {"range_first": "2026-11-01", "range_last": "2026-11-30"}
    got = retention_caption(form, days, cells, date(2026, 11, 30))
    assert _plain(got["caption"]) == (
        "Accounts that first did signup_completed between 1 Nov and 30 Nov, grouped by week "
        "starting Monday. An account comes back in a period if it did session_started during that 7-day period "
        "after it started (24-hour days). Hatched cells* are still in progress and left "
        "out of the Average; blank cells have not started."
    )
    assert _plain(got["empty"]) == "No accounts first did signup_completed between 1 Nov and 30 Nov."
    assert all("sql" not in seg for seg in got["caption"])


@pytest.mark.parametrize(("extra", "caption", "empty"), [
    ({}, "Accounts that were first seen between 1 Nov and 30 Nov, grouped by week starting Monday. An account comes back",
     "No accounts were first seen between 1 Nov and 30 Nov."),
    ({"entity_label": ""}, "Every account_id that was first seen between 1 Nov and 30 Nov, grouped by week starting Monday. "
     "An account_id comes back", "No account_id was first seen between 1 Nov and 30 Nov."),
    ({"entity_label": "", "entity": "ACCOUNT_ID"}, "Every ACCOUNT_ID that was first seen between 1 Nov and "
     "30 Nov, grouped by week starting Monday. An ACCOUNT_ID comes back", "No ACCOUNT_ID was first seen between 1 Nov and 30 Nov."),
], ids=["labelled", "unlabelled", "upper-case column"])
def test_the_retention_caption_reads_as_a_sentence(extra, caption, empty):
    """An id column is one name, spelled as mapped. Mutation: drop "Every", put back
    "were" for a column, or lower-case the empty state's column -> red."""
    form = _form(retention_start={"mode": "any"}, **extra)
    days = {"range_first": "2026-11-01", "range_last": "2026-11-30"}
    got = retention_caption(form, days, [], date(2026, 11, 30))
    assert _plain(got["caption"]).startswith(caption), _plain(got["caption"])
    assert _plain(got["empty"]) == empty


@pytest.mark.parametrize(("word", "an"), [
    ("account_id", "an account_id"), ("user_id", "a user_id"), ("uuid", "a uuid"),
    ("eu_customer", "a eu_customer"), ("one_id", "a one_id"), ("ID", "an ID"), ("uid", "a uid"), ("utm_id", "a utm_id"), ("", ""),
])
def test_one_article_rule(word, an):
    """Mutation: drop the uu, ui, ut, eu or one exceptions, or the empty-word guard -> red."""
    from factcat_app.config import with_article

    assert with_article(word) == an


def test_caption_on_another_table_carries_the_sql_as_its_own_segment():
    form = _other(retention_cohort_bucket="month")
    days = {"range_first": "2026-06-01", "range_last": None}
    got = retention_caption(form, days, [], date(2026, 11, 30))
    assert {"sql": RETAINED} in got["caption"]
    assert _plain(got["caption"]) == (
        "Subscriptions that started between 1 Jun and 30 Nov, grouped by month. A subscription counts in a "
        f"period if `{RETAINED}` holds for it in that 35-day period after it started "
        "(24-hour days)."
    )


def test_caller_sql_with_back_quoted_names_survives_the_caption_whole():
    """BigQuery quotes names with backticks; marking SQL with backticks split it.

    Mutation: render the caption as backtick-marked text -> red."""
    sql = "account_id IN (SELECT id FROM `my-project.ds.t`)"
    entry = "plan = `my-project.ds.plans`.tier"
    form = _form(
        retention_start={"mode": "sql", "sql": entry},
        retention_return={"mode": "sql", "sql": sql},
    )
    got = retention_caption(form, {"range_first": "2026-11-01", "range_last": "2026-11-30"}, [], date(2026, 11, 30))
    assert [seg["sql"] for seg in got["caption"] if "sql" in seg] == [entry, sql]
    assert [seg["sql"] for seg in got["empty"] if "sql" in seg] == [entry]
    assert all("`" not in seg.get("text", "") for seg in got["caption"])


def test_on_or_after_says_a_finished_period_can_still_rise():
    """A complete cell under On or after rises when a later return lands."""
    days = {"range_first": "2026-11-01", "range_last": "2026-11-30"}
    off = _plain(retention_caption(_form(), days, [], date(2026, 11, 30))["caption"])
    on = _plain(retention_caption(_form(retention_on_or_after=True), days, [], date(2026, 11, 30))["caption"])
    sentence = "Because later returns count too, a finished period can still rise."
    assert sentence not in off
    assert on.endswith(sentence)
    assert "during that 7-day period or a later one" in on


# --- persistence --------------------------------------------------------------


EVENTS_STATE = {
    "series": [{"event": "opened"}],
    "range_mode": "previous",
    "range_unit": "week",
    "start_date": "2025-01-01",
    "filters": [{"column": "country", "op": "is", "value": "DE"}],
    "measure": "total",
}
FUNNEL_STATE = {
    "funnel_steps": [{"event": "a"}, {"event": "b"}],
    "funnel_window_days": 3,
    "funnel_range": {"range_mode": "last", "range_n": 14, "range_unit": "day"},
}
SETUP_STATE = {
    "table": "analytics.events",
    "entity": "account_id",
    "event_time": "occurred_at",
    "columns": [{"name": "occurred_at", "type": "TIMESTAMP"}],
    "event_time_epoch": "",
}


def _seed(tmp_path) -> dict:
    cfg = {"project": "p", "location": "EU", **SETUP_STATE, **EVENTS_STATE, **FUNNEL_STATE}
    (tmp_path / "factcat.json").write_text(json.dumps(cfg), encoding="utf-8")
    return cfg


def _stored(tmp_path) -> dict:
    return json.loads((tmp_path / "factcat.json").read_text(encoding="utf-8"))


def _untouched(stored):
    for key, value in {**SETUP_STATE, **EVENTS_STATE, **FUNNEL_STATE}.items():
        assert stored[key] == value, key


def test_retention_save_writes_its_keys_and_never_events_funnel_or_setup(tmp_path):
    """Mutation: save the whole body in /api/retention/save -> red."""
    _seed(tmp_path)
    body = {
        "retention_source": dict(PAYMENTS_SOURCE),
        "retention_start": {"mode": "any"},
        "retention_return": {"mode": "sql", "sql": "x = 1"},
        "retention_period_days": 35,
        "retention_n_periods": 6,
        "retention_on_or_after": True,
        "retention_cohort_bucket": "month",
        "retention_range": {"range_mode": "last", "range_n": 180, "range_unit": "day"},
        "retention_chart_title": "Payment retention",
        "retention_chart_title_locked": True,
        # What a careless client might also send.
        "series": [{"event": "hijacked"}],
        "range_mode": "custom",
        "start_date": "1999-01-01",
        "filters": [],
        "measure": "uniques",
        "funnel_steps": [],
        "funnel_window_days": 99,
        "table": "billing.payments",
        "entity": "subscription_id",
        "columns": [],
    }
    answer = TestClient(app).post("/api/retention/save", json=body).json()
    assert answer["ok"] and answer["report"]["kind"] == "retention"
    stored = _stored(tmp_path)
    _untouched(stored)
    for key in RETENTION_KEYS:
        assert stored[key] == body[key], key


def test_retention_run_saves_only_retention_keys(monkeypatch, tmp_path):
    _seed(tmp_path)
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = {**_other(), "series": [{"event": "hijacked"}], "funnel_window_days": 99}
    assert TestClient(app).post("/api/retention/run", json=body).json()["ok"] is True
    stored = _stored(tmp_path)
    _untouched(stored)
    assert stored["retention_source"]["table"] == "billing.payments"


def test_retention_keys_are_defaults_and_disjoint_from_funnels():
    for key in RETENTION_KEYS:
        assert key in DEFAULTS
    assert not set(RETENTION_KEYS) & set(FUNNEL_KEYS)


def test_another_tables_columns_never_become_setups(monkeypatch, tmp_path):
    """Mutation: drop the scope check in /api/columns -> red."""
    _seed(tmp_path)
    monkeypatch.setattr(
        "factcat_app.main.columns_from_form",
        lambda form: {"columns": [{"name": "paid_at", "type": "TIMESTAMP"}], "location": "US"},
    )
    client = TestClient(app)
    res = client.post("/api/columns", json={"scope": "retention", "dataset": "billing", "table_name": "payments"})
    assert res.json()["columns"] == [{"name": "paid_at", "type": "TIMESTAMP"}]
    _untouched(_stored(tmp_path))
    client.post("/api/columns", json={"dataset": "analytics", "table_name": "events"})
    assert _stored(tmp_path)["columns"] == [{"name": "paid_at", "type": "TIMESTAMP"}]


def test_another_tables_epoch_never_becomes_setups(monkeypatch, tmp_path):
    """Mutation: drop the scope check in /api/infer_epoch -> red."""
    _seed(tmp_path)
    monkeypatch.setattr("factcat_app.main.infer_epoch_from_form", lambda form: "milliseconds")
    client = TestClient(app)
    res = client.post("/api/infer_epoch", json={"scope": "retention", "event_time": "paid_ts"})
    assert res.json()["event_time_epoch"] == "milliseconds"
    assert _stored(tmp_path)["event_time_epoch"] == ""
    client.post("/api/infer_epoch", json={"event_time": "occurred_at"})
    assert _stored(tmp_path)["event_time_epoch"] == "milliseconds"


# --- page and rail -------------------------------------------------------------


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


def test_retention_page_renders_after_funnel_in_the_rail(tmp_path):
    _mapped(tmp_path, entity_label="Account")
    client = TestClient(app)
    html = client.get("/retention").text
    assert '<a href="/retention" class="rail-item active">Retention</a>' in html
    for copy in ("Starts when", "Comes back when it", "Started in", "Show periods",
                 "Or later", "One row per", "Another table…", ">Accounts</th>"):
        assert copy in html, copy
    offered = re.search(r'<select id="period_choice">(.*?)</select>', html, re.S).group(1)
    assert re.findall(r'<option value="(\w+)">([^<]+)</option>', offered) == [
        ("1", "1 day"), ("7", "7 days"), ("14", "14 days"), ("30", "30 days"), ("custom", "Custom…")]
    listed = json.loads(re.search(r"const PERIOD_PRESETS = (\[.*?\]);", html).group(1))
    assert tuple(listed) == RETENTION_PERIOD_PRESETS == (1, 7, 14, 30)
    assert "/api/retention/run" in html and "/api/retention/estimate" in html
    assert "/api/retention/save" in html
    assert "setChartEmpty" in html and "/static/waiting.jpg" in html
    assert '"Pick what brings " + one + " back."' in html
    events = client.get("/events").text
    assert '<a href="/retention" class="rail-item">Retention</a>' in events
    assert events.index('href="/funnel"') < events.index('href="/retention"')


def test_another_table_renders_its_source_box(tmp_path):
    _mapped(tmp_path, retention_source={**PAYMENTS_SOURCE})
    html = TestClient(app).get("/retention").text
    assert '<section class="cfg-section" id="source-box">' in html
    assert 'id="source-setup-line" hidden>' in html
    assert "Describe each step as a SQL condition" in html


def test_unmapped_page_points_at_setup(tmp_path):
    (tmp_path / "factcat.json").write_text("{}", encoding="utf-8")
    html = TestClient(app).get("/retention").text
    assert "before Retention can run" in html
    assert 'id="run" disabled' in html


def _template(name: str) -> str:
    return (TEMPLATES / name).read_text(encoding="utf-8")


def test_retention_page_includes_the_shared_partials_never_copies_them():
    text = _template("retention.html")
    for partial in ("mascot/mascot.js", "mascot/mascot.css", "estimate-chip/estimate-chip.js",
                    "estimate-chip/estimate-chip.css", "mapping-fields/mapping-fields.html",
                    "mapping-checks/mapping-checks.js", "filter-row/filter-row.js",
                    "filter-row/filter-row.css", "range-control/range-field.html",
                    "range-control/range-extras.html", "range-control/range-control.js",
                    "range-control/range-object.js", "query-panel/query-panel.js",
                    "report-pane/report-pane.js", "report-pane/sql-pane.html",
                    "run-toolbar/run-toolbar.html"):
        partial = f"components/{partial}"
        assert f'{{% include "{partial}" %}}' in text, partial
    for defined in ("function setCatSrc", "function paintEstimate", "function writeDestReady",
                    "function addFilterLine", "function readRange"):
        assert defined not in text, defined


_KIND_BRANCH = re.compile(r"""(?i)[!=]==?\s*["']snowflake["']|["']snowflake["']\s*[!=]==?|\bcase\s+["']snowflake""")
_JINJA_KIND_BRANCH = re.compile(r"(?i)\{%-?\s*(?:if|elif|set)\b[^%]*['\"]snowflake['\"]")


def test_write_dest_and_location_checks_live_in_one_partial():
    """Mutation: put one ``KIND === "snowflake"`` back in a report page -> red."""
    for page in ("index.html", "funnel.html", "retention.html"):
        text = _template(page)
        assert '{% include "components/mapping-checks/mapping-checks.js" %}' in text, page
        assert "function writeDestReady" not in text, page
        assert not _KIND_BRANCH.search(text), (page, _KIND_BRANCH.search(text).group(0))
    assert not _JINJA_KIND_BRANCH.search(_template("retention.html"))
    assert "function writeDestReady" in _template("components/mapping-checks/mapping-checks.js")


@pytest.mark.parametrize(("kind", "fields"), [
    ("bigquery", ["dataset", "table_name"]),
    ("snowflake", ["database", "schema", "table_name"]),
])
def test_another_table_fields_are_the_kinds_catalog_steps(tmp_path, kind, fields):
    """The picker renders one select per table-naming catalog step, in order."""
    _mapped(tmp_path, kind=kind)
    html = TestClient(app).get("/retention").text
    found = re.findall(r'<select id="src-([a-z_]+)" data-step=', html)
    assert found == fields
    assert "TABLE_PARTS" in html and "COLUMNS_STEP" in html


def test_retention_page_gates_chrome_on_capabilities_not_kind():
    text = _template("retention.html")
    assert 'CAPABILITIES.has("dry_run")' in text
    assert 'CAPABILITIES.has("scan_cap")' in text
    assert 'kind === "bigquery"' not in text and "kind == 'bigquery'" not in text


def test_caption_and_states_come_from_the_server():
    """A second derivation of dates or cell states in the page drifts from the query."""
    text = _template("retention.html")
    assert "data.caption" in text and "data.empty" in text
    assert "cohort_first_at" not in text and "cohort_last_at" not in text
    assert "rangeDays" not in text


# --- endpoints ----------------------------------------------------------------


def test_sql_endpoint_compiles_without_a_warehouse(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("compiling must not connect")

    monkeypatch.setattr("factcat_app.main.connect", boom)
    body = TestClient(app).post("/api/retention/sql", json=_form()).json()
    assert body["ok"] is True
    assert "retained_periods" in body["sql"]
    assert body["range_first"] == "2026-11-01"


def test_sql_endpoint_returns_the_copy_with_no_retained_card():
    res = TestClient(app).post("/api/retention/sql", json=_form(retention_return={}))
    assert res.status_code == 400
    assert res.json()["error"] == "Pick what brings an account back."


def _day(d: date, today: date) -> str:
    """A caption day as the app writes it: the year only when it is not today's."""
    text = f"{d.day} {d.strftime('%b')}"
    return text if d.year == today.year else f"{text} {d.year}"


def _rows_now():
    now = datetime.now(timezone.utc)
    first = now - timedelta(days=30)
    return [
        {"cohort": first.date(), "period_index": n, "cohort_size": 10, "retained_entities": k,
         "retention_pct": float(10 * k), "cohort_first_at": first, "cohort_last_at": first + timedelta(hours=1)}
        for n, k in enumerate((8, 5, 3))
    ]


def test_run_returns_states_average_and_caption(monkeypatch):
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=_rows_now())
    captured = {}

    def fake_connect(kind, **kw):
        captured["kind"] = kind
        captured.update(kw)
        return warehouse

    monkeypatch.setattr("factcat_app.main.connect", fake_connect)
    body = TestClient(app).post("/api/retention/run", json=_form(retention_n_periods=2)).json()
    assert body["ok"] is True, body
    assert [r["state"] for r in body["rows"]] == ["complete"] * 3
    assert [a["retention_pct"] for a in body["average"]] == [80.0, 50.0, 30.0]
    assert body["entities"] == 10
    assert body["grouping"] == "week" and body["period_days"] == 7
    assert body["entities_label"] == "Accounts" and body["entities_word"] == "accounts"
    today = datetime.now(timezone.utc).date()
    when = f"between {_day(date(2026, 11, 1), today)} and {_day(date(2026, 11, 30), today)}"
    assert _plain(body["caption"]).startswith(f"Accounts that first did signup_completed {when}")
    assert body["truncated"] is False
    assert captured["kind"] == "bigquery"
    assert captured["maximum_bytes_billed"] == 10 * 1024**3
    assert captured["location"] == "EU"


def test_run_captions_the_day_it_asked_about_when_the_job_crosses_midnight(monkeypatch):
    """Mutations that must fail: let the caption, or the cell states, read
    the clock again after the job instead of taking the run's reading."""
    asked = datetime.combine(
        datetime.now(timezone.utc).date(), datetime.max.time(), tzinfo=timezone.utc
    )
    clock = {"now": asked}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"].astimezone(tz)

    monkeypatch.setattr("factcat_app.query.datetime", Clock)

    # Entered so its first period ends between the two readings.
    entered = asked - timedelta(days=7) + timedelta(minutes=2)
    cell = {"cohort": entered.date().isoformat(), "period_index": 0, "cohort_size": 4,
            "retained_entities": 4, "retention_pct": 100.0,
            "cohort_first_at": entered.isoformat(), "cohort_last_at": entered.isoformat()}

    def run(sql, **kw):
        clock["now"] = asked + timedelta(minutes=5)
        return QueryResult(rows=[cell])

    warehouse = MagicMock()
    warehouse.run.side_effect = run
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    open_range = {"range_mode": "last", "range_n": 7, "range_unit": "day", "include_current": True}
    form = _form(retention_range=open_range)
    body = TestClient(app).post("/api/retention/run", json=form).json()
    assert body["ok"] is True, body

    first = date.fromisoformat(body["range_first"])
    assert first == asked.date() - timedelta(days=7)
    want = f"between {_day(first, asked.date())} and {_day(asked.date(), asked.date())}"
    assert f"{want}," in _plain(body["caption"])
    assert want in _plain(body["empty"])
    assert [r["state"] for r in body["rows"]] == ["in_progress"]
    assert body["asked_on"] == asked.date().isoformat()


def test_caption_has_no_clock_of_its_own():
    """Mutation that must fail: give ``today`` a default that reads the clock."""
    days = {"range_first": "2026-11-01", "range_last": "2026-11-30"}
    with pytest.raises(TypeError):
        retention_caption(_form(), days, [])


def _cohort_label_under_node(iso: str, grouping: str, asked_on: str, browser_today: str):
    """The page's own cohortLabel, run where the browser's clock reads
    ``browser_today``."""
    source = (Path(APP_DIR) / "templates" / "retention.html").read_text(encoding="utf-8")
    functions = "\n".join(
        re.search(rf"^function {name}\(.*?^}}$", source, re.S | re.M).group(0)
        for name in ("dayLabel", "cohortLabel")
    )
    script = (
        "const RealDate = Date;\n"
        f'const NOW = RealDate.parse("{browser_today}T12:00:00Z");\n'
        "globalThis.Date = class extends RealDate {\n"
        "  constructor(...args) { if (args.length) super(...args); else super(NOW); }\n"
        "  static now() { return NOW; }\n"
        "};\n"
        "const MONTH_NAMES = [];\n"
        f"{functions}\n"
        f"process.stdout.write(cohortLabel({json.dumps(iso)}, {json.dumps(grouping)}, {json.dumps(asked_on)}));"
    )
    return subprocess.run(
        [require_node(), "-e", script],
        capture_output=True, text=True, encoding="utf-8",
    )


@pytest.mark.parametrize(
    ("asked_on", "browser_today", "grouping", "want"),
    [
        ("2026-12-31", "2027-01-01", "day", "28 Dec"),
        ("2027-01-01", "2026-12-31", "day", "28 Dec 2026"),
        ("2027-01-01", "2026-12-31", "week", "Week of 28 Dec 2026"),
    ],
)
def test_page_labels_a_cohorts_year_against_the_servers_day(asked_on, browser_today, grouping, want):
    """Mutation that must fail: take the current year from the browser."""
    got = _cohort_label_under_node("2026-12-28", grouping, asked_on, browser_today)
    assert got.returncode == 0, got.stderr
    assert got.stdout == want


def test_run_takes_its_range_and_caption_from_one_clock_reading(monkeypatch):
    """Mutation that must fail: let the range take a reading of its own
    instead of the one the caption gets."""
    start = datetime.combine(datetime.now(timezone.utc).date(), time(12), tzinfo=timezone.utc)
    reads = {"n": 0}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            reads["n"] += 1
            return (start + timedelta(days=reads["n"])).astimezone(tz)

    monkeypatch.setattr("factcat_app.query.datetime", Clock)
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    open_range = {"range_mode": "last", "range_n": 7, "range_unit": "day", "include_current": True}
    body = TestClient(app).post("/api/retention/run", json=_form(retention_range=open_range)).json()
    assert body["ok"] is True, body
    first = date.fromisoformat(body["range_first"])
    last = first + timedelta(days=7)
    assert f"between {_day(first, last)} and {_day(last, last)}," in _plain(body["caption"])


def test_run_on_another_table_connects_where_its_data_is(monkeypatch):
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    captured = {}
    monkeypatch.setattr(
        "factcat_app.main.connect", lambda kind, **kw: captured.update(kw) or warehouse
    )
    body = TestClient(app).post("/api/retention/run", json=_other()).json()
    assert body["ok"] is True
    assert captured["location"] == "US"
    assert body["rows"] == [] and _plain(body["empty"]).startswith("No subscriptions started between")


def test_run_without_a_retained_card_is_a_400_with_the_copy(monkeypatch):
    monkeypatch.setattr("factcat_app.main.connect", lambda *a, **kw: MagicMock())
    res = TestClient(app).post("/api/retention/run", json=_form(retention_return={"mode": "event"}))
    assert res.status_code == 400
    assert res.json()["error"] == "Pick what brings an account back."


def test_run_cap_rejection_is_flagged(monkeypatch):
    warehouse = MagicMock()
    warehouse.run.side_effect = BytesCapError(
        "too big", bytes_processed=20 * 1024**3, maximum_bytes_billed=10 * 1024**3
    )
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    res = TestClient(app).post("/api/retention/run", json=_form())
    assert res.status_code == 400
    body = res.json()
    assert body["over_cap"] is True
    assert body["bytes"] == 20 * 1024**3
    assert body["cap"] == 10 * 1024**3
    assert "retained_periods" in body["sql"]


def test_run_warehouse_failure_returns_the_reason_and_no_cap_flag(monkeypatch):
    warehouse = MagicMock()
    warehouse.run.side_effect = AdapterError("Unrecognized name: statuss at [41:7]")
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/retention/run", json=_form()).json()
    assert body["ok"] is False
    assert "over_cap" not in body
    assert body["error"] == "Unrecognized name: statuss at [41:7]"


def test_run_flags_truncation_at_the_row_limit(monkeypatch):
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=_rows_now())
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/retention/run", json=_form(query_row_limit_run=3)).json()
    assert body["truncated"] is True
    assert body["limit"] == 3


def test_row_fuse_keeps_the_most_recent_cohorts():
    sql = retention_sql_from_form(_form(query_row_limit_run=500))
    assert "ORDER BY cohort DESC, period_index\n  LIMIT 500 -- safety cap" in sql
    assert sql.rstrip().endswith("ORDER BY cohort, period_index")


def test_estimate_is_a_dry_run(monkeypatch):
    warehouse = MagicMock()
    seen = {}

    def fake_run(sql, *, dry_run=False):
        seen["dry_run"] = dry_run
        seen["sql"] = sql
        return QueryResult(rows=[], bytes_processed=1500)

    warehouse.run.side_effect = fake_run
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/retention/estimate", json=_form()).json()
    assert body == {"ok": True, "bytes": 1500, "cap": 10 * 1024**3, "over_cap": False}
    assert seen["dry_run"] is True
    assert "retained_periods" in seen["sql"]


def test_estimate_over_cap_still_returns_bytes(monkeypatch):
    warehouse = MagicMock()
    warehouse.run.side_effect = BytesCapError(
        "too big", bytes_processed=20 * 1024**3, maximum_bytes_billed=10 * 1024**3
    )
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/retention/estimate", json=_form()).json()
    assert body["ok"] is True and body["over_cap"] is True
    assert body["bytes"] == 20 * 1024**3


@pytest.mark.parametrize("plural,one", [("Companies", "a company"), ("Businesses", "a business"),
                                        ("Subscriptions", "a subscription"), ("Entities", "an entity")])
def test_another_tables_label_reads_as_one_of_them(plural, one):
    """Mutation: drop the -ies and -es rules from _singular -> red."""
    from factcat_app.query import retention_entity_one
    form = _other(retention_source={**_other()["retention_source"], "entity_label_plural": plural})
    assert retention_entity_one(form) == one


def test_any_row_on_a_table_with_no_event_column_reads_in_plain_words():
    """The caption never says "row" in plain wording (code.md § Saying things on screen)."""
    form = _form(event_column="", retention_return={"mode": "any"})
    days = {"range_first": "2026-11-01", "range_last": "2026-11-30"}
    text = _plain(retention_caption(form, days, [], date(2026, 11, 30))["caption"])
    assert "if it appears in the table during that 7-day period" in text, text
    assert " row" not in text
