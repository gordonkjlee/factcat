"""The chart window as calendar days, for captions that must name the days
the query bounds.

Expected days are worked by hand from a fixed clock: Wednesday
2026-11-18, 10:30 in the reporting zone.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import duckdb
import pytest

from factcat.dialects import splice_placeholders
from factcat_app.query import _window_recipes, window_days

NOW = datetime(2026, 11, 18, 10, 30, tzinfo=timezone.utc)


def d(iso: str | None) -> date | None:
    return None if iso is None else date.fromisoformat(iso)


CASES = [
    # last N days: today included runs to now; excluded stops yesterday
    ({"range_mode": "last", "range_unit": "day", "range_n": 30, "include_current": True},
     "2026-10-19", None),
    ({"range_mode": "last", "range_unit": "day", "range_n": 7, "include_current": False},
     "2026-11-11", "2026-11-17"),
    # last N weeks / months at their own grain (Monday weeks)
    ({"grain": "week", "range_mode": "last", "range_unit": "week", "range_n": 2,
      "include_current": True}, "2026-11-09", None),
    ({"grain": "week", "range_mode": "last", "range_unit": "week", "range_n": 2,
      "include_current": False}, "2026-11-02", "2026-11-15"),
    ({"grain": "month", "range_mode": "last", "range_unit": "month", "range_n": 3,
      "include_current": True}, "2026-09-01", None),
    ({"grain": "month", "range_mode": "last", "range_unit": "month", "range_n": 3,
      "include_current": False}, "2026-08-01", "2026-10-31"),
    # this / previous
    ({"range_mode": "this", "range_unit": "week"}, "2026-11-16", None),
    ({"range_mode": "this", "range_unit": "month"}, "2026-11-01", None),
    ({"range_mode": "previous", "range_unit": "day"}, "2026-11-17", "2026-11-17"),
    ({"range_mode": "previous", "range_unit": "week"}, "2026-11-09", "2026-11-15"),
    ({"range_mode": "previous", "range_unit": "month"}, "2026-10-01", "2026-10-31"),
    ({"range_mode": "previous", "range_unit": "quarter"}, "2026-07-01", "2026-09-30"),
    ({"range_mode": "this", "range_unit": "year"}, "2026-01-01", None),
    # Sunday weeks
    ({"week_start": "sunday", "range_mode": "this", "range_unit": "week"},
     "2026-11-15", None),
    ({"week_start": "sunday", "range_mode": "previous", "range_unit": "week"},
     "2026-11-08", "2026-11-14"),
    ({"week_start": "sunday", "grain": "week", "range_mode": "last", "range_unit": "week",
      "range_n": 1, "include_current": False}, "2026-11-08", "2026-11-14"),
    # custom absolute: as typed at day grain, snapped to whole weeks at week grain
    ({"range_mode": "custom", "custom_kind": "absolute",
      "start_date": "2026-10-05", "end_date": "2026-10-20"}, "2026-10-05", "2026-10-20"),
    ({"grain": "week", "range_mode": "custom", "custom_kind": "absolute",
      "start_date": "2026-10-07", "end_date": "2026-10-20"}, "2026-10-05", "2026-10-25"),
    # custom relative: "to N ago" is inclusive; "to 0" runs to now
    ({"range_mode": "custom", "custom_kind": "relative", "range_unit": "day",
      "rel_start_n": 10, "rel_end_n": 3}, "2026-11-08", "2026-11-15"),
    ({"range_mode": "custom", "custom_kind": "relative", "range_unit": "day",
      "rel_start_n": 10, "rel_end_n": 0}, "2026-11-08", None),
    ({"grain": "week", "range_mode": "custom", "custom_kind": "relative",
      "range_unit": "week", "rel_start_n": 2, "rel_end_n": 1}, "2026-11-02", "2026-11-15"),
    # hours: the days containing the bounds
    ({"grain": "hour", "range_mode": "last", "range_unit": "hour", "range_n": 12,
      "include_current": True}, "2026-11-17", None),
    ({"grain": "hour", "range_mode": "last", "range_unit": "hour", "range_n": 3,
      "include_current": False}, "2026-11-18", "2026-11-18"),
]


@pytest.mark.parametrize(("form", "first", "last"), CASES)
def test_window_days_at_a_fixed_clock(form, first, last):
    assert window_days(form, NOW) == (d(first), d(last))


def test_current_hour_excluded_just_after_midnight_ends_yesterday():
    form = {"grain": "hour", "range_mode": "last", "range_unit": "hour", "range_n": 3,
            "include_current": False}
    just_after = datetime(2026, 11, 18, 0, 30, tzinfo=timezone.utc)
    assert window_days(form, just_after) == (date(2026, 11, 17), date(2026, 11, 17))


def test_today_is_the_reporting_zones_day():
    """23:30 UTC on the 18th is the morning of the 19th in Tokyo."""
    late = datetime(2026, 11, 18, 23, 30, tzinfo=timezone.utc)
    from zoneinfo import ZoneInfo

    form = {"reporting_timezone": "Asia/Tokyo", "range_mode": "this", "range_unit": "week"}
    assert window_days(form, late.astimezone(ZoneInfo("Asia/Tokyo")))[0] == date(2026, 11, 16)
    form["range_mode"], form["range_unit"] = "previous", "day"
    assert window_days(form, late.astimezone(ZoneInfo("Asia/Tokyo"))) == (
        date(2026, 11, 18),
        date(2026, 11, 18),
    )


@pytest.mark.parametrize(
    "form",
    [form for form, _f, _l in CASES
     if form.get("range_unit") in {"day", "week"}
     and form.get("custom_kind") != "absolute"],
)
def test_days_agree_with_the_sql_bounds_on_duckdb(form):
    """The dates and the WHERE clause come from one set of boundaries: the
    SQL bounds evaluated by a warehouse land on the same days. Day and week
    only: DuckDB's emitter cannot parse a negative month interval."""
    start, end = _window_recipes(form)
    exprs = [start[1]] + ([] if end is None else [end[1]])
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    got = con.execute(splice_placeholders("SELECT " + ", ".join(exprs), "duckdb")).fetchone()
    first, last = window_days(form, datetime.now(timezone.utc))
    assert got[0] == first
    if end is None:
        assert last is None
    else:
        assert got[1] - timedelta(days=1) == last
