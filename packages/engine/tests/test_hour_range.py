"""A range of hours counts whole hours, and the hour in progress so far.

The table holds one event every ten minutes, so a whole hour is 6 and an hour
read up to 14:40 is 4 (14:00, :10, :20, :30). The emitted SQL runs on DuckDB
with its clock and the app's both pinned to 14:40.

Mutations that turn this file red:
- start the range at ``now`` minus n hours, not on the hour: the first hour is 2;
- end the earlier window at the chart's own start: the last pair is 6, not 4;
- cut to the hour before going through UTC, or not at all: the clock change cases.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import duckdb
import pytest

from factcat_app.query import (
    WAREHOUSE_KINDS,
    _period_grid,
    _window_instants,
    annotate_incomplete,
    events_sql_from_form,
    fill_periods,
    pair_compare,
    split_compare_rows,
)

NOW = datetime(2026, 11, 18, 14, 40, tzinfo=timezone.utc)
FORM = {
    "kind": "duckdb", "table": "memory.main.events", "entity": "account_id",
    "event_time": "occurred_at", "event_time_tz": "instant", "event_column": "event_name",
    "event_value": "ping", "measure": "total", "exact": True,
    "grain": "hour", "range_mode": "last", "range_unit": "hour", "range_n": 24,
}


@pytest.fixture()
def run(monkeypatch):
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    monkeypatch.setattr("factcat_app.query._now_in_zone", lambda form: NOW)
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.execute("CREATE TABLE main.events (account_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMPTZ)")
    con.execute(
        "INSERT INTO main.events SELECT 'a', 'ping', ts FROM range("
        "TIMESTAMPTZ '2026-11-14 00:00:00+00', TIMESTAMPTZ '2026-11-18 14:40:00+00', INTERVAL 10 MINUTE) t(ts)"
    )

    def rows(**extra) -> list[dict]:
        sql = events_sql_from_form({**FORM, **extra})
        assert "CURRENT_TIMESTAMP" in sql
        cur = con.execute(sql.replace("CURRENT_TIMESTAMP", "TIMESTAMPTZ '2026-11-18 14:40:00+00'"))
        names = [c[0] for c in cur.description]
        return [{**dict(zip(names, r)), "bucket": str(r[names.index("bucket")])} for r in cur.fetchall()]

    return rows


@pytest.mark.parametrize(("include", "values"), [(True, [6] * 24 + [4]), (False, [6] * 24)])
def test_every_past_hour_is_whole(run, include, values):
    form = {**FORM, "include_current": include}
    got = run(include_current=include)
    # Before any filling: the SQL's hours are the axis, no more and no fewer.
    assert [r["bucket"] for r in got] == [str(k) for k in _period_grid(form, "hour", NOW)]
    assert got[0]["bucket"] == "2026-11-17 14:00:00"
    assert [r["value"] for r in got] == values
    marked = [r["bucket"] for r in annotate_incomplete(got, form, now=NOW) if r["incomplete"]]
    assert marked == (["2026-11-18 14:00:00"] if include else [])


@pytest.mark.parametrize("include", [True, False])
def test_each_hour_is_compared_with_the_same_hour_a_day_earlier(run, include):
    form = {**FORM, "include_current": include, "compare": "previous"}
    now_rows, old_rows = split_compare_rows(run(include_current=include, compare="previous"))
    paired, _meta = pair_compare(fill_periods(now_rows, form, now=NOW), old_rows, form, now=NOW)
    for row in paired:
        day_before = datetime.fromisoformat(row["bucket"]) - timedelta(hours=24)
        assert row["fc_prev_bucket"] == str(day_before)
    # The hour in progress is read as far as the same minute, not as a whole hour.
    assert [r["fc_prev"] for r in paired] == [6] * 24 + ([4] if include else [])


@pytest.mark.parametrize(
    ("zone", "now", "start", "points"),
    [
        # The clock goes back at 02:00: 24 hours before 10:20 is 11:20, and the
        # repeated hour is one point.
        ("Europe/London", "2026-10-25T10:20+00:00", "2026-10-24T11:00+01:00", 24),
        ("Europe/London", "2026-03-29T10:20+00:00", "2026-03-28T10:00+00:00", 25),
        ("Asia/Kolkata", "2026-11-18T14:20+00:00", "2026-11-17T19:00+05:30", 25),
    ],
)
def test_the_start_is_24_elapsed_hours_back_then_on_the_reporting_hour(zone, now, start, points):
    at = datetime.fromisoformat(now).astimezone(ZoneInfo(zone))
    first, stop = _window_instants(FORM, at)
    assert (first.isoformat(timespec="minutes"), stop) == (start, None)
    assert len(_period_grid(FORM, "hour", at)) == points
