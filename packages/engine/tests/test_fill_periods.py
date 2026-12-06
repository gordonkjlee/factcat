"""A period with no rows stays on the Events chart's axis.

Ground truth is counted by hand from ``ROWS`` below (1 Nov 2026 is a Sunday).
The DuckDB cases execute the real emitted SQL; ``now`` is passed in, so the
range never depends on the day the suite runs.

Mutations that turn this file red:
- return the rows unfilled from ``fill_periods``: every hole test;
- fill every measure with 0 (``_fills_with_zero`` always true): the property
  gap tests;
- fill every measure with None: the count tests;
- drop the fuse branch (fill from the range start when truncated):
  ``test_under_the_fuse_nothing_before_the_earliest_period_is_filled``;
- return truncated cyclic rows as they arrived (drop the slot sort), or sort
  them by the bucket's number: the ``test_truncated_*`` order tests;
- fill a truncated cyclic chart: ``test_a_truncated_cyclic_chart_is_ordered_not_filled``;
- drop the ``min(last, now.date())`` clamp: ``test_a_future_range_end_stops_at_today``;
- match an overlay row to its card by the whole series only (no prefix):
  ``test_overlay_series_joined_with_groups_find_their_card``;
- name a repeated wall hour twice in the hour grid:
  ``test_hour_across_clock_changes_follows_the_wall_clock``.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import pytest

from factcat_app.query import (
    WAREHOUSE_KINDS,
    _period_grid,
    annotate_incomplete,
    events_sql_from_form,
    fill_periods,
)

ROWS = [
    # account, event, at, amount, country
    ("a1", "signup", "2026-09-10 12:00:00", 2.0, "UK"),
    ("a1", "signup", "2026-11-01 09:00:00", 10.0, "US"),
    ("a2", "signup", "2026-11-01 10:00:00", 20.0, "UK"),
    ("a1", "purchase", "2026-11-01 11:00:00", 30.0, "US"),
    ("a3", "signup", "2026-11-03 09:00:00", 5.0, "US"),
    ("a3", "purchase", "2026-11-03 13:00:00", 7.0, "US"),
    ("a4", "signup", "2026-11-15 12:00:00", 1.0, "UK"),
]
LATER = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
FIVE_DAYS = ["2026-10-31", "2026-11-01", "2026-11-02", "2026-11-03", "2026-11-04"]


@pytest.fixture()
def con(monkeypatch) -> duckdb.DuckDBPyConnection:
    # DuckDB is the reference dialect, not an adapter: admitted for this file only.
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE main.events (account_id VARCHAR, event_name VARCHAR,"
        " occurred_at TIMESTAMP, amount DOUBLE, country VARCHAR)"
    )
    connection.executemany("INSERT INTO main.events VALUES (?, ?, ?, ?, ?)", ROWS)
    return connection


def _form(**extra) -> dict:
    base = {
        "kind": "duckdb",
        "table": "memory.main.events",
        "entity": "account_id",
        "event_time": "occurred_at",
        "event_time_tz": "reporting",
        "measure": "total",
        "grain": "day",
        "range_mode": "custom",
        "custom_kind": "absolute",
        "start_date": "2026-10-31",
        "end_date": "2026-11-04",
        "exact": True,
    }
    base.update(extra)
    return base


def _chart(con, form, now=LATER) -> list[dict]:
    """What /api/run hands the page: warehouse rows as strings, then filled."""
    cur = con.execute(events_sql_from_form(form))
    names = [c[0] for c in cur.description]
    rows = []
    for raw in cur.fetchall():
        row = dict(zip(names, raw))
        row["bucket"] = str(row["bucket"])
        rows.append(row)
    return fill_periods(rows, form, now=now)


def _values(rows, **match) -> dict[str, object]:
    return {
        r["bucket"][:10] if len(r["bucket"]) <= 10 else r["bucket"]: r["value"]
        for r in rows
        if all(r.get(k) == v for k, v in match.items())
    }


# --- the reported case and the measure families -----------------------------


def test_the_reported_hole_is_a_zero_for_total(con):
    rows = _chart(con, _form(start_date="2026-11-01", end_date="2026-11-03"))
    assert [(r["bucket"], r["value"]) for r in rows] == [
        ("2026-11-01", 3), ("2026-11-02", 0), ("2026-11-03", 2),
    ]


def test_first_and_last_periods_of_the_range_are_filled(con):
    assert _values(_chart(con, _form())) == dict(zip(FIVE_DAYS, [0, 3, 0, 2, 0]))


@pytest.mark.parametrize(
    ("measure", "expected"),
    [
        ("total", [0, 3, 0, 2, 0]),
        ("uniques", [0, 2, 0, 1, 0]),
    ],
)
def test_counts_read_zero_where_there_are_no_rows(con, measure, expected):
    assert _values(_chart(con, _form(measure=measure))) == dict(zip(FIVE_DAYS, expected))


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ({"measure": "sum", "of_column": "amount"}, [None, 60.0, None, 12.0, None]),
        ({"measure": "median", "of_column": "amount"}, [None, 20.0, None, 6.0, None]),
        ({"measure": "property_average", "of_column": "amount"}, [None, 20.0, None, 6.0, None]),
        # Events per account is a ratio: no accounts is no value, not 0.
        ({"measure": "average"}, [None, 1.5, None, 2.0, None]),
    ],
)
def test_property_and_ratio_measures_leave_a_gap(con, extra, expected):
    got = _values(_chart(con, _form(**extra)))
    assert list(got) == FIVE_DAYS
    for day, want in zip(FIVE_DAYS, expected):
        if want is None:
            assert got[day] is None, day
        else:
            assert got[day] == pytest.approx(want), day


def test_distinct_of_a_property_leaves_a_gap(con):
    got = _values(_chart(con, _form(measure="distinct", of_column="amount")))
    assert list(got) == FIVE_DAYS
    assert [got[d] is None for d in FIVE_DAYS] == [True, False, True, False, True]


def test_active_users_fill_the_days_their_grid_left_out_once(con):
    # Window 1: only the days with rows come back. Window 7: the grid already
    # carries 1-4 Nov, and filling must not add a second row for them.
    one = _chart(con, _form(measure="active", window_days=1))
    assert [(r["bucket"], r["value"]) for r in one] == list(zip(FIVE_DAYS, [0, 2, 0, 1, 0]))
    seven = _chart(con, _form(measure="active", window_days=7))
    assert [(r["bucket"], r["value"]) for r in seven] == list(zip(FIVE_DAYS, [0, 2, 2, 3, 3]))


# --- grains ------------------------------------------------------------------


def test_week_starting_sunday(con):
    form = _form(grain="week", week_start="sunday", start_date="2026-11-01", end_date="2026-11-21")
    assert _values(_chart(con, form)) == {"2026-11-01": 5, "2026-11-08": 0, "2026-11-15": 1}


def test_week_starting_monday_fills_the_last_week(con):
    # 15 Nov is a Sunday, so it closes the week of 9 Nov.
    form = _form(grain="week", week_start="monday", start_date="2026-11-01", end_date="2026-11-21")
    assert _values(_chart(con, form)) == {
        "2026-10-26": 3, "2026-11-02": 2, "2026-11-09": 1, "2026-11-16": 0,
    }


def test_month(con):
    form = _form(grain="month", start_date="2026-09-01", end_date="2026-11-30")
    assert _values(_chart(con, form)) == {"2026-09-01": 1, "2026-10-01": 0, "2026-11-01": 6}


def test_quarter_and_year_ranges_at_month_grain():
    # Quarter and year are range units, not chart grains: their months fill.
    now = datetime(2026, 11, 20, tzinfo=timezone.utc)
    rows = [{"bucket": "2026-10-01", "value": 4}]
    quarter = fill_periods(rows, {"grain": "month", "range_mode": "this", "range_unit": "quarter"}, now=now)
    assert [(r["bucket"], r["value"]) for r in quarter] == [("2026-10-01", 4), ("2026-11-01", 0)]
    year = fill_periods(rows, {"grain": "month", "range_mode": "this", "range_unit": "year"}, now=now)
    assert [r["bucket"] for r in year] == [f"2026-{m:02d}-01" for m in range(1, 12)]
    assert sum(r["value"] for r in year) == 4


def test_hour(con):
    rows = _chart(con, _form(grain="hour", start_date="2026-11-01", end_date="2026-11-01"))
    assert len(rows) == 24
    got = {r["bucket"][11:13]: r["value"] for r in rows}
    assert got == {f"{h:02d}": (1 if h in (9, 10, 11) else 0) for h in range(24)}


def test_hour_across_clock_changes_follows_the_wall_clock():
    london = ZoneInfo("Europe/London")
    form = {
        "grain": "hour", "reporting_timezone": "Europe/London", "range_mode": "custom",
        "custom_kind": "absolute", "start_date": "2026-03-29", "end_date": "2026-03-29",
    }
    now = datetime(2026, 4, 2, tzinfo=london)
    spring = fill_periods([{"bucket": "2026-03-29 00:00:00", "value": 1}], form, now=now)
    hours = [r["bucket"][11:13] for r in spring]
    assert len(hours) == 23 and "01" not in hours
    form.update(start_date="2026-10-25", end_date="2026-10-25")
    autumn = fill_periods([{"bucket": "2026-10-25 00:00:00", "value": 1}], form, now=now.replace(month=11))
    assert [r["bucket"][11:13] for r in autumn] == [f"{h:02d}" for h in range(24)]
    # The grid itself names the repeated hour once, for any other reader.
    assert len(_period_grid(form, "hour", now.replace(month=11))) == 24


def test_cyclic_grains_fill_every_slot_by_measure_family():
    dow = {"grain": "day_of_week", "week_start": "sunday", "measure": "sum", "of_column": "amount"}
    rows = fill_periods([{"bucket": "0", "value": 3.5}], dow)
    assert [r["bucket"] for r in rows] == ["6", "0", "1", "2", "3", "4", "5"]
    assert [r["value"] for r in rows] == [None, 3.5, None, None, None, None, None]
    hod = fill_periods([{"bucket": "9", "value": 2}], {"grain": "hour_of_day", "measure": "total"})
    assert [r["value"] for r in hod] == [2 if h == 9 else 0 for h in range(24)]


# --- lines: breakdowns and overlays -----------------------------------------


def test_breakdown_fills_each_group_present_and_invents_none(con):
    rows = _chart(con, _form(breakdown_column="country", include_other=False))
    assert {r["country"] for r in rows} == {"US", "UK"}
    assert _values(rows, country="US") == dict(zip(FIVE_DAYS, [0, 2, 0, 2, 0]))
    assert _values(rows, country="UK") == dict(zip(FIVE_DAYS, [0, 1, 0, 0, 0]))
    # Axis order: every line's 31 Oct comes before any line's 1 Nov.
    assert [r["bucket"] for r in rows] == sorted(r["bucket"] for r in rows)


def test_overlay_fills_each_series_by_its_own_measure(con):
    form = _form(event_column="event_name", series=[
        {"event": "signup"},
        {"event": "purchase", "measure": "sum", "of_column": "amount"},
    ])
    rows = _chart(con, form)
    assert _values(rows, series="signup") == dict(zip(FIVE_DAYS, [0, 2, 0, 1, 0]))
    assert _values(rows, series="purchase") == dict(zip(FIVE_DAYS, [None, 30.0, None, 7.0, None]))


def test_overlay_series_joined_with_groups_find_their_card():
    form = {
        "grain": "day_of_week", "event_column": "event_name",
        "series": [
            {"event": "signup"},
            {"event": "purchase", "measure": "sum", "of_column": "amount"},
        ],
    }
    rows = fill_periods(
        [
            {"bucket": "0", "series": "signup · US", "value": 1},
            {"bucket": "0", "series": "purchase · US", "value": 9.0},
        ],
        form,
    )
    tuesday = {r["series"]: r["value"] for r in rows if r["bucket"] == "1"}
    assert tuesday == {"signup · US": 0, "purchase · US": None}


def test_an_active_card_is_told_apart_from_a_card_on_the_same_event():
    form = {
        "grain": "day", "event_column": "event_name",
        "range_mode": "custom", "custom_kind": "absolute",
        "start_date": "2026-11-01", "end_date": "2026-11-02",
        "series": [
            {"event": "signup", "measure": "sum", "of_column": "amount"},
            {"event": "signup", "measure": "active", "window_days": 7},
        ],
    }
    active = "signup · Weekly active users (7 days)"
    rows = fill_periods(
        [
            {"bucket": "2026-11-01", "series": "signup", "value": 3.0},
            {"bucket": "2026-11-01", "series": active, "value": 2},
        ],
        form,
        now=LATER,
    )
    second = {r["series"]: r["value"] for r in rows if r["bucket"] == "2026-11-02"}
    assert second == {"signup": None, active: 0}


# --- the range's edges, the fuse, the partial period -------------------------


def test_under_the_fuse_nothing_before_the_earliest_period_is_filled():
    rows = [{"bucket": "2026-11-03", "value": 2}, {"bucket": "2026-11-04", "value": 1}]
    form = _form(start_date="2026-11-01", end_date="2026-11-06")
    got = fill_periods(rows, form, truncated=True, now=LATER)
    assert [(r["bucket"], r["value"]) for r in got] == [
        ("2026-11-03", 2), ("2026-11-04", 1), ("2026-11-05", 0), ("2026-11-06", 0),
    ]
    assert fill_periods([{"bucket": "1", "value": 1}], {"grain": "hour_of_day"}, truncated=True) == [
        {"bucket": "1", "value": 1}
    ]


@pytest.mark.parametrize(
    ("week_start", "want"),
    [("monday", ["0", "2", "3", "5", "6"]), ("sunday", ["6", "0", "2", "3", "5"])],
)
def test_truncated_weekdays_come_back_in_week_order(week_start, want):
    form = {"grain": "day_of_week", "week_start": week_start}
    rows = [{"bucket": b, "value": int(b) + 1} for b in ("3", "6", "0", "5", "2")]
    got = fill_periods(rows, form, truncated=True)
    assert [r["bucket"] for r in got] == want
    assert [r["value"] for r in got] == [int(b) + 1 for b in want]


def test_truncated_weekdays_are_placed_by_slot_not_by_their_text():
    # A warehouse may spell a slot "6.0": it is still Sunday, first in a Sunday week.
    form = {"grain": "day_of_week", "week_start": "sunday"}
    rows = [{"bucket": b, "value": 1} for b in ("3", "6.0", "0")]
    got = fill_periods(rows, form, truncated=True)
    assert [r["bucket"] for r in got] == ["6.0", "0", "3"]


def test_truncated_hours_of_day_come_back_in_clock_order():
    # As text "10" sorts before "2" and "9": the order is the slot's, not the string's.
    rows = [{"bucket": b, "value": int(b)} for b in ("23", "10", "9", "0", "2")]
    got = fill_periods(rows, {"grain": "hour_of_day"}, truncated=True)
    assert [r["bucket"] for r in got] == ["0", "2", "9", "10", "23"]
    assert [r["value"] for r in got] == [0, 2, 9, 10, 23]


def test_a_truncated_cyclic_chart_is_ordered_not_filled():
    form = {"grain": "day_of_week", "week_start": "sunday", "breakdown_column": "country"}
    rows = [
        {"bucket": "4", "country": "US", "value": 1},
        {"bucket": "6", "country": "UK", "value": 2},
        {"bucket": "0", "country": "US", "value": 3},
        {"bucket": "4", "country": "UK", "value": 4},
        {"bucket": "6", "country": "DE", "value": 5},
        {"bucket": "0", "country": "UK", "value": 6},
    ]
    before = [dict(r) for r in rows]
    got = fill_periods(rows, form, truncated=True)
    # Sunday leads, and lines sharing a day keep the order they arrived in.
    assert [(r["bucket"], r["country"]) for r in got] == [
        ("6", "UK"), ("6", "DE"), ("0", "US"), ("0", "UK"), ("4", "US"), ("4", "UK"),
    ]
    # The same rows, each once: no slot filled, no line invented, none dropped.
    assert sorted(got, key=repr) == sorted(before, key=repr)
    assert rows == before


def test_a_truncated_cyclic_bucket_that_is_no_slot_sorts_last():
    rows = [{"bucket": "9", "value": 1}, {"bucket": "5", "value": 2}, {"bucket": "6", "value": 3}]
    got = fill_periods(rows, {"grain": "day_of_week", "week_start": "sunday"}, truncated=True)
    assert [r["bucket"] for r in got] == ["6", "5", "9"]


def test_an_untruncated_cyclic_chart_is_still_filled_in_week_order():
    form = {"grain": "day_of_week", "week_start": "sunday", "measure": "total"}
    rows = [{"bucket": "3", "value": 4}, {"bucket": "6", "value": 1}]
    got = fill_periods(rows, form)
    assert [(r["bucket"], r["value"]) for r in got] == [
        ("6", 1), ("0", 0), ("1", 0), ("2", 0), ("3", 4), ("4", 0), ("5", 0),
    ]


def test_a_future_range_end_stops_at_today():
    now = datetime(2026, 11, 3, 15, tzinfo=timezone.utc)
    form = _form(start_date="2026-11-01", end_date="2026-11-30")
    got = fill_periods([{"bucket": "2026-11-01", "value": 1}], form, now=now)
    assert [r["bucket"] for r in got] == ["2026-11-01", "2026-11-02", "2026-11-03"]


def test_a_filled_current_period_is_still_marked_partial():
    now = datetime(2026, 11, 3, 15, tzinfo=timezone.utc)
    form = {"grain": "day", "range_mode": "last", "range_unit": "day", "range_n": 3}
    got = annotate_incomplete(
        fill_periods([{"bucket": "2026-11-01", "value": 4}], form, now=now),
        form,
        today=date(2026, 11, 3),
    )
    assert [(r["bucket"], r["value"], r["incomplete"]) for r in got] == [
        ("2026-10-31", 0, False),
        ("2026-11-01", 4, False),
        ("2026-11-02", 0, False),
        ("2026-11-03", 0, True),
    ]


def test_no_rows_stays_no_rows():
    # The empty state answers an empty result; no line is invented for it.
    assert fill_periods([], _form()) == []
    assert fill_periods([], {"grain": "day_of_week"}) == []


def test_run_endpoint_sends_the_filled_periods(monkeypatch, tmp_path):
    from datetime import timedelta
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    from factcat.warehouses import QueryResult
    from factcat_app.main import app

    today = datetime.now(timezone.utc).date()
    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[
        {"bucket": today - timedelta(days=3), "value": 5},
        {"bucket": today - timedelta(days=1), "value": 2},
    ])
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/run", json={
        "project": "p", "location": "EU", "table": "analytics.events",
        "entity": "account_id", "event_time": "occurred_at", "measure": "total",
        "grain": "day", "range_mode": "last", "range_unit": "day", "range_n": 3,
        "include_current": True, "credentials": "/tmp/sa.json",
    }).json()
    assert body["ok"] is True
    assert [(r["bucket"], r["value"], r["incomplete"]) for r in body["rows"]] == [
        ((today - timedelta(days=3)).isoformat(), 5, False),
        ((today - timedelta(days=2)).isoformat(), 0, False),
        ((today - timedelta(days=1)).isoformat(), 2, False),
        (today.isoformat(), 0, True),
    ]



def test_a_run_that_crosses_midnight_draws_the_periods_it_asked_for(monkeypatch, tmp_path):
    """The clock that frames the periods is read before the query runs. A run
    asked at 23:59 that returns at 00:01 draws up to the day it asked about,
    not the next day. Mutation: let fill_periods read the clock itself."""
    from datetime import timedelta
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    import factcat_app.query as query
    from factcat.warehouses import QueryResult
    from factcat_app.main import app

    asked = datetime(2026, 3, 10, 23, 59, tzinfo=timezone.utc)
    clock = iter([asked])
    # First read (in /api/run before the query) is 23:59; every later read is 00:01 the next day.
    monkeypatch.setattr(
        "factcat_app.main._now_in_zone", lambda form: next(clock, asked + timedelta(minutes=2))
    )
    monkeypatch.setattr(query, "_now_in_zone", lambda form: asked + timedelta(minutes=2))
    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[{"bucket": date(2026, 3, 9), "value": 4}])
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/run", json={
        "project": "p", "location": "EU", "table": "analytics.events",
        "entity": "account_id", "event_time": "occurred_at", "measure": "total",
        "grain": "day", "range_mode": "last", "range_unit": "day", "range_n": 2,
        "include_current": True, "credentials": "/tmp/sa.json",
    }).json()
    assert body["ok"] is True
    assert [(r["bucket"], r["value"], r["incomplete"]) for r in body["rows"]] == [
        ("2026-03-08", 0, False),
        ("2026-03-09", 4, False),
        ("2026-03-10", 0, True),
    ]

APP_TEMPLATES = Path(__file__).resolve().parents[1] / "factcat_app" / "templates"


def _page_function(source: str, name: str) -> str:
    start = source.index(f"function {name}(")
    depth = 0
    for i in range(source.index("{", start), len(source)):
        depth += {"{": 1, "}": -1}.get(source[i], 0)
        if depth == 0:
            return source[start : i + 1]
    raise AssertionError(name)


def test_a_gap_sorts_last_in_the_table_either_way():
    """A filled gap is no value, not 0: sorting by value puts it after every
    real number, ascending and descending. Mutation: drop the null check in
    rankedTableRows and the gaps mix in with the zeros."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = (APP_TEMPLATES / "index.html").read_text(encoding="utf-8")
    script = "\n".join(
        [
            'function resultGrain() { return "day"; }',
            _page_function(source, "rowSortValue"),
            _page_function(source, "rankedTableRows"),
            "const tableRows = [3, null, 0, 5, null, 0].map((v, i) => ({ bucketRaw: String(i), value: v }));",
            'let sortKey = "value";',
            "let sortDir = 1; const up = rankedTableRows().map((r) => r.value);",
            "sortDir = -1; const down = rankedTableRows().map((r) => r.value);",
            "console.log(JSON.stringify({ up, down }));",
        ]
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"up": [0, 0, 3, 5, None, None], "down": [5, 3, 0, 0, None, None]}


def test_the_chart_line_never_curves_past_a_point():
    """Beside a filled 0 a tension curve overshoots into values no row has."""
    source = (APP_TEMPLATES / "index.html").read_text(encoding="utf-8")
    assert 'cubicInterpolationMode: "monotone"' in _page_function(source, "drawChart")
