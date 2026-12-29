"""Compare to an earlier period on the Events chart.

One statement carries the chart's window and the earlier one; the server
splits the rows, finishes each window on its own grid and pairs them by
position, or at Hour grain by the clock. Expected dates and values are worked by hand from a fixed clock
(Wednesday 2026-11-18, 10:30 in the reporting zone) or from fixed custom
ranges with ``now`` passed in.

Mutations that must fail:

- rank a pick over both windows (``now_specs + old_specs``, or the card's
  earlier spec beside its own): ``test_the_pick_reads_the_chart_window_only``;
- pair by a date offset instead of the grid position:
  ``test_months_pair_by_position_not_by_days``;
- pair hours by position: ``test_hours_pair_across_a_clock_change``;
- leave the earlier window open-ended (drop ``_closed_bounds``' end):
  ``test_earlier_window_at_a_fixed_clock`` and
  ``test_earlier_rows_stop_where_the_chart_window_starts``;
- put both windows under one row limit:
  ``test_the_row_limit_applies_to_each_window``;
- drop the ``fc_roll`` flag from a comparison's arms (``roll_flag=None``):
  ``test_a_volume_card_beside_an_active_card_keeps_its_weeks``;
- name the flag ``fc_roll`` whatever the group columns are called:
  ``test_callers_columns_called_like_the_active_flag_stay_groups``;
- reduce the earlier window's Active days on the chart's form instead of
  its own: ``test_active_weeks_of_a_month_stop_at_each_months_last_day``;
- pair the periods past the earlier grid with its last one:
  ``test_a_longer_month_has_nothing_under_its_last_days``.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import duckdb
import pytest
from fastapi.testclient import TestClient

from factcat.dialects import splice_placeholders
from factcat.warehouses import BytesCapError, QueryResult
from factcat_app import config
from factcat_app.main import app
from factcat_app.query import (
    COMPARE_CUT_NOTE,
    COMPARE_NAMES,
    COMPARE_RANGE_REASON,
    ROW_CAP_NOTE,
    WAREHOUSE_KINDS,
    _period_grid,
    _row_fused,
    _window_bounds,
    _window_instants,
    _window_recipes,
    _window_rhs,
    annotate_incomplete,
    collapse_active_rows,
    compare_options,
    compare_sentence,
    earlier_form,
    events_sql_from_form,
    fill_periods,
    pair_compare,
    split_compare_rows,
    window_days,
    year_earlier_offset,
)

NOW = datetime(2026, 11, 18, 10, 30, tzinfo=timezone.utc)


def d(iso: str) -> date:
    return date.fromisoformat(iso)


def _previous(form: dict) -> dict:
    return {**form, "compare": "previous"}


def _year(form: dict) -> dict:
    n, unit = year_earlier_offset(form)
    return {**form, "compare": "offset", "compare_n": n, "compare_unit": unit}


# ---- the earlier window ------------------------------------------------------

# form, previous period (first, last), a year earlier (count, unit, first, last)
WINDOWS = [
    # last N days: an open end counts today as a whole day
    ({"range_mode": "last", "range_unit": "day", "range_n": 30, "include_current": True},
     ("2026-09-18", "2026-10-18"), (52, "week", "2025-10-20", "2025-11-19")),
    ({"range_mode": "last", "range_unit": "day", "range_n": 30, "include_current": False},
     ("2026-09-19", "2026-10-18"), (52, "week", "2025-10-20", "2025-11-18")),
    # last N weeks, Monday and Sunday weeks
    ({"grain": "week", "range_mode": "last", "range_unit": "week", "range_n": 4,
      "include_current": False},
     ("2026-09-21", "2026-10-18"), (52, "week", "2025-10-20", "2025-11-16")),
    ({"week_start": "sunday", "grain": "week", "range_mode": "last", "range_unit": "week",
      "range_n": 4, "include_current": False},
     ("2026-09-20", "2026-10-17"), (52, "week", "2025-10-19", "2025-11-15")),
    # last N months running to now: the current month counts whole
    ({"grain": "month", "range_mode": "last", "range_unit": "month", "range_n": 3,
      "include_current": True},
     ("2026-06-01", "2026-08-31"), (12, "month", "2025-09-01", "2025-11-30")),
    # calendar units
    ({"range_mode": "this", "range_unit": "month"},
     ("2026-10-01", "2026-10-31"), (12, "month", "2025-11-01", "2025-11-30")),
    ({"week_start": "sunday", "range_mode": "this", "range_unit": "week"},
     ("2026-11-08", "2026-11-14"), (52, "week", "2025-11-16", "2025-11-22")),
    ({"grain": "month", "range_mode": "previous", "range_unit": "quarter"},
     ("2026-04-01", "2026-06-30"), (4, "quarter", "2025-07-01", "2025-09-30")),
    ({"grain": "month", "range_mode": "this", "range_unit": "year"},
     ("2025-01-01", "2025-12-31"), (1, "year", "2025-01-01", "2025-12-31")),
    # custom relative
    ({"range_mode": "custom", "custom_kind": "relative", "range_unit": "day",
      "rel_start_n": 10, "rel_end_n": 3},
     ("2026-10-31", "2026-11-07"), (52, "week", "2025-11-09", "2025-11-16")),
    # custom absolute: days before at day and week grain, months at month grain
    ({"range_mode": "custom", "custom_kind": "absolute",
      "start_date": "2026-03-01", "end_date": "2026-03-10"},
     ("2026-02-19", "2026-02-28"), (52, "week", "2025-03-02", "2025-03-11")),
    ({"grain": "week", "range_mode": "custom", "custom_kind": "absolute",
      "start_date": "2026-10-07", "end_date": "2026-10-20"},
     ("2026-09-14", "2026-10-04"), (52, "week", "2025-10-06", "2025-10-26")),
    ({"grain": "month", "range_mode": "custom", "custom_kind": "absolute",
      "start_date": "2024-02-10", "end_date": "2024-03-20"},
     ("2023-12-01", "2024-01-31"), (12, "month", "2023-02-01", "2023-03-31")),
    # hours: the days containing the bounds
    ({"grain": "hour", "range_mode": "last", "range_unit": "hour", "range_n": 24,
      "include_current": True},
     ("2026-11-16", "2026-11-17"), (52, "week", "2025-11-18", "2025-11-19")),
    ({"grain": "hour", "range_mode": "last", "range_unit": "hour", "range_n": 3,
      "include_current": False},
     ("2026-11-18", "2026-11-18"), (52, "week", "2025-11-19", "2025-11-19")),
]


@pytest.mark.parametrize(("form", "previous", "year"), WINDOWS)
def test_earlier_window_at_a_fixed_clock(form, previous, year):
    assert window_days(earlier_form(_previous(form)), NOW) == (d(previous[0]), d(previous[1]))
    n, unit, first, last = year
    assert year_earlier_offset(form) == (n, unit)
    assert window_days(earlier_form(_year(form)), NOW) == (d(first), d(last))


@pytest.mark.parametrize(("form", "_previous_days", "_year_days"), WINDOWS)
def test_an_earlier_window_is_always_closed(form, _previous_days, _year_days):
    for compared in (_previous(form), _year(form)):
        assert _window_bounds(earlier_form(compared))[1] is not None
        # The chart's own window is not moved by asking for a comparison.
        assert _window_bounds(compared) == _window_bounds(form)


def test_hour_windows_move_by_elapsed_hours():
    """The earlier window starts on the hour and stops as far into its last hour
    as the chart does; without the hour in progress both ends are on the hour.

    Mutation: end the earlier window at the chart's own start -> red."""
    form = {"grain": "hour", "range_mode": "last", "range_unit": "hour", "range_n": 24}
    now = NOW.replace(minute=40)
    top = NOW.replace(minute=0)
    for compared, back in ((_previous(form), 24), (_year(form), 8736)):
        assert _window_instants(earlier_form(compared), now) == (
            top - timedelta(hours=24 + back),
            now - timedelta(hours=back),
        )
        assert _window_instants(earlier_form({**compared, "include_current": False}), now) == (
            top - timedelta(hours=24 + back),
            top - timedelta(hours=back),
        )


def test_today_is_the_reporting_zones_day():
    """23:30 UTC on the 18th is the morning of the 19th in Tokyo."""
    tokyo = datetime(2026, 11, 18, 23, 30, tzinfo=timezone.utc).astimezone(ZoneInfo("Asia/Tokyo"))
    form = {"reporting_timezone": "Asia/Tokyo", "range_mode": "last", "range_unit": "day",
            "range_n": 7, "include_current": True}
    assert window_days(form, tokyo) == (d("2026-11-12"), None)
    assert window_days(earlier_form(_previous(form)), tokyo) == (d("2026-11-04"), d("2026-11-11"))
    assert window_days(earlier_form(_year(form)), tokyo) == (d("2025-11-13"), d("2025-11-20"))


@pytest.mark.parametrize("zone", ["UTC", "Asia/Tokyo", "America/Los_Angeles"])
@pytest.mark.parametrize(
    "form",
    [form for form, _p, _y in WINDOWS if form.get("range_unit") != "hour"],
)
@pytest.mark.parametrize("compared", [_previous, _year], ids=["previous", "year"])
def test_earlier_days_agree_with_the_sql_bounds_on_duckdb(form, compared, zone):
    """The dates in the sentence and the WHERE clause come from one set of
    boundaries: the SQL bounds a warehouse evaluates land on the same days."""
    old = earlier_form(compared({**form, "reporting_timezone": zone}))
    start, end = _window_recipes(old)
    con = duckdb.connect()
    con.execute(f"SET TimeZone = '{zone}'")
    got = con.execute(
        splice_placeholders(f"SELECT {start[1]}, {end[1]}", "duckdb")
    ).fetchone()
    first, last = window_days(old, datetime.now(ZoneInfo(zone)))
    assert (got[0], got[1] - timedelta(days=1)) == (first, last)


def test_earlier_hours_agree_with_the_sql_bounds_on_duckdb():
    form = {"grain": "hour", "range_mode": "last", "range_unit": "hour", "range_n": 6,
            "event_time_tz": "utc"}
    old = earlier_form(_previous(form))
    start, end = _window_recipes(old)
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    got = con.execute(
        splice_placeholders(
            f"SELECT {_window_rhs(start, old)}, {_window_rhs(end, old)}", "duckdb"
        )
    ).fetchone()
    want = _window_instants(old, datetime.now(timezone.utc))
    for sql_at, py_at in zip(got, want):
        if sql_at.tzinfo is None:
            sql_at = sql_at.replace(tzinfo=timezone.utc)
        assert abs(sql_at - py_at) < timedelta(minutes=1)


@pytest.mark.parametrize(
    ("form", "n", "unit"),
    [
        # months do not divide into days, weeks or hours
        ({"range_mode": "last", "range_unit": "day", "range_n": 30}, 1, "month"),
        ({"grain": "week", "range_mode": "last", "range_unit": "week", "range_n": 4}, 1, "year"),
        ({"grain": "hour", "range_mode": "last", "range_unit": "hour", "range_n": 24}, 1, "quarter"),
        # a week range moves by whole weeks, a quarter by whole quarters
        ({"grain": "week", "range_mode": "last", "range_unit": "week", "range_n": 4}, 10, "day"),
        ({"grain": "month", "range_mode": "previous", "range_unit": "quarter"}, 2, "month"),
        ({"grain": "month", "range_mode": "this", "range_unit": "month"}, 3, "week"),
        ({"grain": "week", "range_mode": "custom", "custom_kind": "absolute",
          "start_date": "2026-10-07", "end_date": "2026-10-20"}, 1, "month"),
        # custom days a calendar year back would put 1 March over 29 February
        ({"range_mode": "custom", "custom_kind": "absolute",
          "start_date": "2025-02-27", "end_date": "2025-03-03"}, 1, "year"),
        ({"range_mode": "custom", "custom_kind": "absolute",
          "start_date": "2024-03-15", "end_date": "2024-03-30"}, 1, "month"),
    ],
)
def test_an_offset_the_window_cannot_take_is_refused_in_a_sentence(form, n, unit):
    compared = {**form, "compare": "offset", "compare_n": n, "compare_unit": unit}
    with pytest.raises(ValueError, match=r"^A range counted in \w+s cannot be compared .* back\.$"):
        _window_bounds(earlier_form(compared))


def test_a_general_offset_moves_the_window_by_whole_units():
    days = {"range_mode": "last", "range_unit": "day", "range_n": 7, "include_current": False}
    two_weeks = {**days, "compare": "offset", "compare_n": 2, "compare_unit": "week"}
    assert window_days(days, NOW) == (d("2026-11-11"), d("2026-11-17"))
    assert window_days(earlier_form(two_weeks), NOW) == (d("2026-10-28"), d("2026-11-03"))
    months = {"grain": "month", "range_mode": "this", "range_unit": "month",
              "compare": "offset", "compare_n": 1, "compare_unit": "quarter"}
    assert window_days(earlier_form(months), NOW) == (d("2026-08-01"), d("2026-08-31"))
    # Custom whole months move by months, whatever their lengths.
    custom = {"grain": "month", "range_mode": "custom", "custom_kind": "absolute",
              "start_date": "2024-03-01", "end_date": "2024-05-31",
              "compare": "offset", "compare_n": 1, "compare_unit": "quarter"}
    assert window_days(earlier_form(custom), NOW) == (d("2023-12-01"), d("2024-02-29"))


@pytest.mark.parametrize(
    "form",
    [
        # the days before the first date there is
        {"range_mode": "custom", "custom_kind": "absolute", "start_date": "0001-01-01",
         "end_date": "0001-01-05", "compare": "previous"},
        {"range_mode": "custom", "custom_kind": "absolute", "start_date": "0001-01-01",
         "end_date": "0001-01-05", "compare": "offset", "compare_n": 52, "compare_unit": "week"},
        {"grain": "month", "range_mode": "custom", "custom_kind": "absolute",
         "start_date": "0001-01-01", "end_date": "0001-03-31", "compare": "previous"},
        # further back than any year
        {"grain": "month", "range_mode": "this", "range_unit": "year",
         "compare": "offset", "compare_n": 3650, "compare_unit": "year"},
    ],
)
def test_an_earlier_window_no_date_can_hold_is_refused_before_any_job(api, con, form):
    client, warehouse = api
    with pytest.raises(ValueError) as caught:
        events_sql_from_form(_form(**form))
    assert str(caught.value) == COMPARE_RANGE_REASON
    for path in ("/api/run", "/api/sql", "/api/estimate"):
        res = client.post(path, json={**BODY, **form})
        assert res.status_code == 400, path
        assert res.json()["error"] == COMPARE_RANGE_REASON, path
    if form["compare"] == "previous":
        # The menu dates its own two choices, whatever offset is posted, and
        # carries the refusal on the choice it belongs to.
        menu = client.post("/api/compare_options", json={**BODY, **form}).json()
        assert menu["ok"] is True
        assert menu["options"][1]["disabled"] is True
        assert menu["options"][1]["reason"] == COMPARE_RANGE_REASON
        assert menu["options"][1]["label"] == "Previous period"
    assert not warehouse.run.called


@pytest.mark.parametrize(
    ("keys", "message"),
    [
        ({"compare": "yesterday"}, 'Compare must be "previous", "offset" or empty.'),
        ({"compare": "offset", "compare_n": 1, "compare_unit": "fortnight"},
         "Compare unit must be day, week, month, quarter or year."),
        ({"compare": "offset", "compare_n": 1, "compare_unit": "hour"},
         "Compare unit must be day, week, month, quarter or year."),
        ({"compare": "offset", "compare_n": "many", "compare_unit": "week"},
         "Compare count must be a whole number."),
        ({"compare": "offset", "compare_n": 1.5, "compare_unit": "week"},
         "Compare count must be a whole number."),
        ({"compare": "offset", "compare_n": 0, "compare_unit": "week"},
         "Compare count must be between 1 and 3650."),
    ],
)
def test_unknown_compare_values_are_refused_in_a_sentence(con, keys, message):
    with pytest.raises(ValueError) as caught:
        events_sql_from_form(_form(**keys))
    assert str(caught.value) == message


def test_a_posted_form_cannot_claim_to_be_the_earlier_window():
    """The marker is a tuple; JSON can only deliver a list or a string."""
    form = _previous({"range_mode": "last", "range_unit": "day", "range_n": 7})
    for posted in ("earlier", ["earlier"], True):
        assert _window_bounds({**form, "fc_window": posted}) == _window_bounds(form)


# ---- the sentence and the menu -----------------------------------------------


@pytest.mark.parametrize(
    ("form", "sentence"),
    [
        (_previous({"range_mode": "last", "range_unit": "day", "range_n": 30,
                    "include_current": True}),
         "Compared with 18 Sep to 18 Oct, the 31 days before."),
        (_previous({"range_mode": "this", "range_unit": "month"}),
         "Compared with 1 Oct to 31 Oct, the month before."),
        (_previous({"grain": "month", "range_mode": "custom", "custom_kind": "absolute",
                    "start_date": "2024-02-10", "end_date": "2024-03-20"}),
         "Compared with 1 Dec 2023 to 31 Jan 2024, the 2 months before."),
        (_previous({"range_mode": "previous", "range_unit": "day"}),
         "Compared with 16 Nov, the day before."),
        (_previous({"grain": "hour", "range_mode": "last", "range_unit": "hour", "range_n": 24}),
         "Compared with 16 Nov to 17 Nov, the 24 hours before."),
        (_year({"range_mode": "last", "range_unit": "day", "range_n": 30,
                "include_current": True}),
         "Compared with 20 Oct to 19 Nov 2025, 52 weeks earlier."),
        (_year({"grain": "month", "range_mode": "this", "range_unit": "year"}),
         "Compared with 1 Jan to 31 Dec 2025, 1 year earlier."),
    ],
)
def test_the_sentence_names_the_dates_and_the_distance(form, sentence):
    assert compare_sentence(form, NOW) == sentence


def test_no_comparison_has_no_sentence():
    assert compare_sentence({"range_mode": "last", "range_n": 7}, NOW) is None
    assert compare_sentence({"compare": "", "range_mode": "last", "range_n": 7}, NOW) is None


def test_the_menu_carries_each_choices_dates_and_the_keys_it_posts():
    form = {"range_mode": "last", "range_unit": "day", "range_n": 30, "include_current": True}
    assert compare_options(form, NOW) == [
        {"value": "", "name": "No comparison", "label": "No comparison", "compare": ""},
        {"value": "previous", "name": "Previous period",
         "label": "Previous period: 18 Sep to 18 Oct", "compare": "previous",
         "dates": "18 Sep to 18 Oct"},
        {"value": "year", "name": "A year earlier", "label": "A year earlier: 20 Oct to 19 Nov 2025",
         "compare": "offset", "compare_n": 52, "compare_unit": "week",
         "dates": "20 Oct to 19 Nov 2025"},
    ]
    months = {"grain": "month", "range_mode": "last", "range_unit": "month", "range_n": 3,
              "include_current": True}
    assert compare_options(months, NOW)[2] == {
        "value": "year", "name": "A year earlier", "label": "A year earlier: 1 Sep to 30 Nov 2025",
        "compare": "offset", "compare_n": 12, "compare_unit": "month",
        "dates": "1 Sep to 30 Nov 2025",
    }
    # The menu does not depend on which choice is already saved.
    assert compare_options(_year(form), NOW) == compare_options(form, NOW)


def test_a_choice_no_date_can_hold_is_refused_on_its_own():
    """Mutation: let one choice's refusal escape ``compare_options`` -> red
    (the other choice is lost with it, and a run that compares with it fails)."""
    # Previous period has ten days to fall back on; a year earlier does not.
    form = _custom("0001-06-01", "0001-06-10")
    none, previous, year = compare_options(form, NOW)
    assert previous == {"value": "previous", "name": "Previous period",
                        "label": "Previous period: 22 May to 31 May 1", "compare": "previous",
                        "dates": "22 May to 31 May 1"}
    assert year == {
        "value": "year", "name": "A year earlier", "label": "A year earlier",
        "compare": "offset", "compare_n": 52, "compare_unit": "week",
        "disabled": True, "reason": COMPARE_RANGE_REASON,
    }
    current = [{"bucket": "0001-06-01", "value": 4}]
    rows, meta = _paired({**form, "compare": "previous"}, current, [{"bucket": "0001-05-22", "value": 3}], NOW)
    assert _cells(rows)[0] == ("0001-06-01", 4, 3, "0001-05-22")
    assert meta["options"] == [none, previous, year]


# ---- pairing: by position, worked by hand ------------------------------------


def _paired(form, current, earlier, now):
    """What /api/run does with the two windows' rows."""
    rows = annotate_incomplete(
        fill_periods(collapse_active_rows(current, form, now=now), form, now=now),
        form,
        now=now,
    )
    return pair_compare(rows, earlier, form, now=now)


def _cells(rows, *keys):
    keys = keys or ("bucket", "value", "fc_prev", "fc_prev_bucket")
    return [tuple(row.get(k) for k in keys) for row in rows]


def _custom(first: str, last: str, **extra) -> dict:
    return {"measure": "total", "range_mode": "custom", "custom_kind": "absolute",
            "start_date": first, "end_date": last, **extra}


def test_days_pair_across_a_leap_day():
    form = _previous(_custom("2024-03-01", "2024-03-03"))
    rows, meta = _paired(
        form,
        [{"bucket": "2024-03-01", "value": 5}, {"bucket": "2024-03-03", "value": 7}],
        [{"bucket": "2024-02-29", "value": 4}],
        datetime(2024, 6, 1, tzinfo=timezone.utc),
    )
    assert _cells(rows) == [
        ("2024-03-01", 5, 0, "2024-02-27"),
        ("2024-03-02", 0, 0, "2024-02-28"),
        ("2024-03-03", 7, 4, "2024-02-29"),
    ]
    assert not any(row["incomplete"] for row in rows)
    assert meta["sentence"] == "Compared with 27 Feb to 29 Feb, the 3 days before."
    assert (meta["mode"], meta["first"], meta["last"]) == ("previous", "2024-02-27", "2024-02-29")
    assert (meta["shown"], meta["truncated"]) == (True, False)
    assert "note" not in meta


def test_a_year_earlier_keeps_the_weekday_over_a_leap_day():
    """Monday 26 Feb 2024 sits over Monday 27 Feb 2023; the leap day over 2 Mar."""
    form = _year(_custom("2024-02-26", "2024-03-01"))
    rows, _meta = _paired(
        form,
        [{"bucket": "2024-02-29", "value": 1}],
        [{"bucket": "2023-03-02", "value": 9}],
        datetime(2024, 6, 1, tzinfo=timezone.utc),
    )
    assert _cells(rows) == [
        ("2024-02-26", 0, 0, "2023-02-27"),
        ("2024-02-27", 0, 0, "2023-02-28"),
        ("2024-02-28", 0, 0, "2023-03-01"),
        ("2024-02-29", 1, 9, "2023-03-02"),
        ("2024-03-01", 0, 0, "2023-03-03"),
    ]


def test_months_pair_by_position_not_by_days():
    """March, April, May over December, January, February of a leap year: no
    fixed number of days carries May to February."""
    form = _previous(_custom("2024-03-01", "2024-05-31", grain="month"))
    rows, _meta = _paired(
        form,
        [{"bucket": "2024-03-01", "value": 1}, {"bucket": "2024-04-01", "value": 2},
         {"bucket": "2024-05-01", "value": 3}],
        [{"bucket": "2023-12-01", "value": 10}, {"bucket": "2024-01-01", "value": 20},
         {"bucket": "2024-02-01", "value": 30}],
        datetime(2024, 8, 1, tzinfo=timezone.utc),
    )
    assert _cells(rows) == [
        ("2024-03-01", 1, 10, "2023-12-01"),
        ("2024-04-01", 2, 20, "2024-01-01"),
        ("2024-05-01", 3, 30, "2024-02-01"),
    ]


@pytest.mark.parametrize(
    ("week_start", "now_weeks", "old_weeks"),
    [
        ("monday", ("2026-11-02", "2026-11-09"), ("2026-10-19", "2026-10-26")),
        ("sunday", ("2026-11-01", "2026-11-08"), ("2026-10-18", "2026-10-25")),
    ],
)
def test_weeks_pair_on_either_week_start(week_start, now_weeks, old_weeks):
    form = _previous({"measure": "total", "week_start": week_start, "grain": "week",
                      "range_mode": "last", "range_unit": "week", "range_n": 2,
                      "include_current": False})
    rows, _meta = _paired(
        form,
        [{"bucket": now_weeks[0], "value": 1}, {"bucket": now_weeks[1], "value": 2}],
        [{"bucket": old_weeks[0], "value": 3}, {"bucket": old_weeks[1], "value": 4}],
        NOW,
    )
    assert _cells(rows) == [
        (now_weeks[0], 1, 3, old_weeks[0]),
        (now_weeks[1], 2, 4, old_weeks[1]),
    ]


def test_hours_pair_and_only_the_current_hour_is_partial():
    form = _previous({"measure": "total", "grain": "hour", "range_mode": "last",
                      "range_unit": "hour", "range_n": 3, "include_current": True})
    rows, _meta = _paired(
        form,
        [{"bucket": "2026-11-18 07:00:00", "value": 5}, {"bucket": "2026-11-18 10:00:00", "value": 6}],
        [{"bucket": "2026-11-18 04:00:00", "value": 1}, {"bucket": "2026-11-18 07:00:00", "value": 2}],
        NOW,
    )
    assert _cells(rows, "bucket", "value", "fc_prev", "fc_prev_bucket", "incomplete") == [
        ("2026-11-18 07:00:00", 5, 1, "2026-11-18 04:00:00", False),
        ("2026-11-18 08:00:00", 0, 0, "2026-11-18 05:00:00", False),
        ("2026-11-18 09:00:00", 0, 0, "2026-11-18 06:00:00", False),
        ("2026-11-18 10:00:00", 6, 2, "2026-11-18 07:00:00", True),
    ]


def test_hours_pair_across_a_clock_change():
    """London, 29 March 2026: 01:00 does not happen, so the day has 23 hours
    and the day before's 01:00 is not compared with anything."""
    london = ZoneInfo("Europe/London")
    form = _previous(_custom("2026-03-29", "2026-03-29", grain="hour",
                             reporting_timezone="Europe/London"))
    now = datetime(2026, 4, 2, 12, tzinfo=london)
    assert len(_period_grid(form, "hour", now)) == 23
    assert len(_period_grid(earlier_form(form), "hour", now)) == 24
    rows, _meta = _paired(
        form,
        [{"bucket": "2026-03-29 02:00:00", "value": 3}],
        [{"bucket": "2026-03-28 01:00:00", "value": 99}, {"bucket": "2026-03-28 02:00:00", "value": 8},
         {"bucket": "2026-03-28 23:00:00", "value": 7}],
        now,
    )
    cells = _cells(rows)
    assert len(cells) == 23
    assert cells[0] == ("2026-03-29 00:00:00", 0, 0, "2026-03-28 00:00:00")
    assert cells[1] == ("2026-03-29 02:00:00", 3, 8, "2026-03-28 02:00:00")
    assert cells[-1] == ("2026-03-29 23:00:00", 0, 7, "2026-03-28 23:00:00")
    assert 99 not in [row["fc_prev"] for row in rows]


@pytest.mark.parametrize(
    ("week_start", "order"),
    [("monday", "0123456"), ("sunday", "6012345")],
)
def test_weekdays_pair_slot_with_slot(week_start, order):
    form = _previous({"measure": "total", "week_start": week_start, "grain": "day_of_week",
                      "range_mode": "last", "range_unit": "day", "range_n": 14})
    rows, _meta = _paired(
        form,
        [{"bucket": "0", "value": 3}, {"bucket": "6", "value": 1}],
        [{"bucket": "6", "value": 8}],
        NOW,
    )
    want = {"0": (3, 0), "6": (1, 8)}
    assert _cells(rows) == [
        (slot, *want.get(slot, (0, 0)), slot) for slot in order
    ]


def test_hours_of_the_day_pair_slot_with_slot():
    form = _previous({"measure": "total", "grain": "hour_of_day", "range_mode": "last",
                      "range_unit": "day", "range_n": 7})
    rows, _meta = _paired(
        form,
        [{"bucket": "9", "value": 2}],
        [{"bucket": "9", "value": 5}, {"bucket": "23", "value": 1}],
        NOW,
    )
    assert len(rows) == 24
    assert _cells(rows)[9] == ("9", 2, 5, "9")
    assert _cells(rows)[23] == ("23", 0, 1, "23")
    assert _cells(rows)[0] == ("0", 0, 0, "0")


def test_a_range_in_progress_is_compared_point_for_point():
    """18 days into November the chart has 18 points; October's other 13
    days are not returned."""
    form = _previous({"measure": "total", "range_mode": "this", "range_unit": "month"})
    rows, _meta = _paired(
        form,
        [{"bucket": "2026-11-18", "value": 2}],
        [{"bucket": "2026-10-18", "value": 7}, {"bucket": "2026-10-31", "value": 9}],
        NOW,
    )
    assert len(rows) == 18
    assert _cells(rows, "bucket", "value", "fc_prev", "fc_prev_bucket", "incomplete")[-1] == (
        "2026-11-18", 2, 7, "2026-10-18", True,
    )
    assert 9 not in [row["fc_prev"] for row in rows]


def test_a_line_with_no_earlier_rows_has_no_earlier_value():
    form = _previous(_custom("2024-03-01", "2024-03-02"))
    rows, _meta = _paired(
        form,
        [{"bucket": "2024-03-01", "country": "UK", "value": 5},
         {"bucket": "2024-03-01", "country": "US", "value": 6}],
        [{"bucket": "2024-02-28", "country": "UK", "value": 4},
         # A group the chart does not draw is not given a line.
         {"bucket": "2024-02-28", "country": "DE", "value": 50}],
        datetime(2024, 6, 1, tzinfo=timezone.utc),
    )
    assert _cells(rows, "bucket", "country", "value", "fc_prev", "fc_prev_bucket") == [
        ("2024-03-01", "UK", 5, 4, "2024-02-28"),
        ("2024-03-01", "US", 6, None, "2024-02-28"),
        ("2024-03-02", "UK", 0, 0, "2024-02-29"),
        ("2024-03-02", "US", 0, None, "2024-02-29"),
    ]


def test_a_property_measure_leaves_a_missing_earlier_period_as_a_gap():
    form = _previous(_custom("2024-03-01", "2024-03-02", measure="sum", of_column="amount"))
    rows, _meta = _paired(
        form,
        [{"bucket": "2024-03-01", "value": 5.0}, {"bucket": "2024-03-02", "value": 6.0}],
        [{"bucket": "2024-02-28", "value": 4.0}],
        datetime(2024, 6, 1, tzinfo=timezone.utc),
    )
    assert _cells(rows) == [
        ("2024-03-01", 5.0, 4.0, "2024-02-28"),
        ("2024-03-02", 6.0, None, "2024-02-29"),
    ]


def test_an_empty_earlier_window_still_names_its_dates():
    form = _previous(_custom("2024-03-01", "2024-03-02"))
    rows, meta = _paired(
        form, [{"bucket": "2024-03-01", "value": 5}], [], datetime(2024, 6, 1, tzinfo=timezone.utc)
    )
    assert _cells(rows) == [
        ("2024-03-01", 5, None, "2024-02-28"),
        ("2024-03-02", 0, None, "2024-02-29"),
    ]
    assert meta["sentence"] == "Compared with 28 Feb to 29 Feb, the 2 days before."


def test_a_longer_month_has_nothing_under_its_last_days():
    """March over February: 31 points over 28. The last three have no
    earlier period at all, which is not the same as an earlier 0."""
    form = _previous({"measure": "total", "range_mode": "previous", "range_unit": "month"})
    rows, meta = _paired(
        form,
        [{"bucket": "2026-03-01", "value": 1}, {"bucket": "2026-03-31", "value": 2}],
        [{"bucket": "2026-02-01", "value": 5}, {"bucket": "2026-02-28", "value": 6}],
        datetime(2026, 4, 10, 9, tzinfo=timezone.utc),
    )
    cells = _cells(rows)
    assert len(cells) == 31
    assert cells[0] == ("2026-03-01", 1, 5, "2026-02-01")
    assert cells[27] == ("2026-03-28", 0, 6, "2026-02-28")
    assert cells[28:] == [
        ("2026-03-29", 0, None, None),
        ("2026-03-30", 0, None, None),
        ("2026-03-31", 2, None, None),
    ]
    assert meta["sentence"] == "Compared with 1 Feb to 28 Feb, the month before."


def test_a_cut_earlier_window_is_not_shown():
    form = _previous(_custom("2024-03-01", "2024-03-03", query_row_limit_run="2"))
    now = datetime(2024, 6, 1, tzinfo=timezone.utc)
    current = [{"bucket": "2024-03-01", "value": 5, "incomplete": False}]
    rows, meta = pair_compare(
        current,
        [{"bucket": "2024-02-28", "value": 4}, {"bucket": "2024-02-29", "value": 4}],
        form,
        now=now,
    )
    assert rows == current
    assert (meta["shown"], meta["truncated"], meta["note"]) == (False, True, COMPARE_CUT_NOTE)
    assert meta["sentence"] == "Compared with 27 Feb to 29 Feb, the 3 days before."
    rows, meta = pair_compare(current, [{"bucket": "2024-02-28", "value": 4}], form, now=now)
    assert (meta["shown"], meta["truncated"]) == (True, False)
    assert rows[0]["fc_prev_bucket"] == "2024-02-27"


def test_the_flag_column_is_split_off_and_dropped():
    rows = [
        {"bucket": "a", "value": 1, "fc_cmp": 0},
        {"bucket": "b", "value": 2, "fc_cmp": 1},
        {"bucket": "c", "value": 3, "fc_cmp": "1"},
        {"bucket": "d", "value": 4},
    ]
    assert split_compare_rows(rows) == (
        [{"bucket": "a", "value": 1}, {"bucket": "d", "value": 4}],
        [{"bucket": "b", "value": 2}, {"bucket": "c", "value": 3}],
    )


# ---- one statement, executed on DuckDB ---------------------------------------

# The chart is 1 to 4 November 2026; the previous period is 28 to 31 October.
ROWS = [
    # account, event, at, amount, country
    ("a9", "signup", "2026-10-20 12:00:00", 1.0, "FR"),
    ("a1", "signup", "2026-10-28 09:00:00", 1.0, "DE"),
    ("a2", "signup", "2026-10-28 10:00:00", 1.0, "DE"),
    ("a5", "signup", "2026-10-28 11:00:00", 1.0, "DE"),
    ("a7", "signup", "2026-10-28 12:00:00", 1.0, "DE"),
    ("a6", "signup", "2026-10-29 09:00:00", 1.0, "DE"),
    ("a8", "signup", "2026-10-29 10:00:00", 1.0, "DE"),
    ("a1", "signup", "2026-10-30 09:00:00", 1.0, "UK"),
    ("a1", "purchase", "2026-10-31 09:00:00", 8.0, "US"),
    ("a1", "signup", "2026-11-01 09:00:00", 1.0, "UK"),
    ("a2", "signup", "2026-11-01 10:00:00", 1.0, "UK"),
    ("a1", "purchase", "2026-11-01 11:00:00", 30.0, "US"),
    ("a2", "signup", "2026-11-02 09:00:00", 1.0, "UK"),
    ("a3", "signup", "2026-11-03 09:00:00", 1.0, "US"),
    ("a3", "purchase", "2026-11-03 13:00:00", 7.0, "US"),
    ("a4", "signup", "2026-11-04 12:00:00", 1.0, "UK"),
]
LATER = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
NOV = ["2026-11-01", "2026-11-02", "2026-11-03", "2026-11-04"]
OCT = ["2026-10-28", "2026-10-29", "2026-10-30", "2026-10-31"]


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
        "start_date": "2026-11-01",
        "end_date": "2026-11-04",
        "exact": True,
    }
    if "series" in extra:
        base["event_column"] = "event_name"
    base.update(extra)
    return base


def _fetch(con, form) -> list[dict]:
    """Warehouse rows as /api/run reads them: every bucket a string."""
    cur = con.execute(events_sql_from_form(form))
    names = [c[0] for c in cur.description]
    rows = []
    for raw in cur.fetchall():
        row = dict(zip(names, raw))
        row["bucket"] = str(row["bucket"])
        rows.append(row)
    return rows


def _chart(con, form, now=LATER):
    """The rows and the compare object /api/run returns for ``form``."""
    current, earlier = split_compare_rows(_fetch(con, form))
    limit = int(form.get("query_row_limit_run") or 10**6)
    rows = annotate_incomplete(
        fill_periods(
            collapse_active_rows(current, form, now=now), form,
            truncated=len(current) >= limit, now=now,
        ),
        form,
        now=now,
    )
    if not form.get("compare"):
        return rows, None
    return pair_compare(rows, earlier, form, now=now)


def _own(rows) -> list[dict]:
    """The chart's own cells, in an order that does not depend on arrival."""
    own = [{k: v for k, v in r.items() if k not in ("fc_prev", "fc_prev_bucket")} for r in rows]
    return sorted(own, key=lambda r: sorted((k, str(v)) for k, v in r.items()))


def _line(rows, key="value", **match) -> list:
    return [r[key] for r in rows if all(r.get(k) == v for k, v in match.items())]


def test_one_card_gains_the_earlier_value_and_no_series_column(con):
    form = _form(compare="previous")
    sql = events_sql_from_form(form)
    assert sql.count(" AS fc_cmp") == 2
    assert " AS series" not in sql
    rows, meta = _chart(con, form)
    assert _cells(rows) == [
        ("2026-11-01", 3, 4, "2026-10-28"),
        ("2026-11-02", 1, 2, "2026-10-29"),
        ("2026-11-03", 2, 1, "2026-10-30"),
        ("2026-11-04", 1, 1, "2026-10-31"),
    ]
    assert all(set(row) == {"bucket", "value", "incomplete", "fc_prev", "fc_prev_bucket"} for row in rows)
    assert meta["sentence"] == "Compared with 28 Oct to 31 Oct, the 4 days before."


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"measure": "uniques"},
        {"measure": "sum", "of_column": "amount"},
        {"series": [{"event": "signup"}]},
        {"series": [{"event": "signup", "measure": "total"},
                    {"event": "purchase", "measure": "sum", "of_column": "amount"}]},
        {"grain": "day_of_week"},
        {"measure": "active", "window_days": 2},
    ],
    ids=["total", "uniques", "sum", "one_card", "overlay", "weekday", "active"],
)
def test_the_earlier_values_are_that_windows_own_chart(con, extra):
    """Asking for a comparison changes nothing on the chart, and what sits
    under it is what the same chart over the earlier dates returns."""
    plain = _form(**extra)
    rows, _meta = _chart(con, _form(compare="previous", **extra))
    assert _own(rows) == _own(_chart(con, plain)[0])
    # A weekday chart reads whole weeks, so its earlier dates are not OCT.
    first, last = window_days(earlier_form(_previous(plain)), LATER)
    if plain["grain"] == "day":
        assert [first.isoformat(), last.isoformat()] == [OCT[0], OCT[-1]]
    before, _none = _chart(
        con, {**plain, "start_date": first.isoformat(), "end_date": last.isoformat()}
    )
    assert before, "the earlier window has rows in this fixture"
    for series in {r.get("series") for r in rows}:
        assert _line(rows, "fc_prev", series=series) == _line(before, series=series)
        if plain.get("grain") != "day_of_week":
            assert _line(rows, "fc_prev_bucket", series=series) == _line(before, "bucket", series=series)


def test_the_pick_reads_the_chart_window_only(con):
    """UK leads November; DE leads the two windows together. The chart keeps
    UK, and October's DE rows fold into (other) under it."""
    shared = _form(
        compare="previous", breakdowns=[{"breakdown_column": "country"}], top_n=1,
        series=[{"event": "signup"}, {"event": "purchase"}],
    )
    sql = events_sql_from_form(shared)
    assert sql.count("SELECT * FROM fc_shared_top") == 4
    rows, _meta = _chart(con, shared)
    assert {r["country"] for r in rows} == {"UK", "(other)"}
    assert _line(rows, series="signup", country="UK") == [2, 1, 0, 1]
    assert _line(rows, "fc_prev", series="signup", country="UK") == [0, 0, 1, 0]
    assert _line(rows, "fc_prev", series="signup", country="(other)") == [4, 2, 0, 0]
    assert _line(rows, "fc_prev", series="purchase", country="(other)") == [0, 0, 0, 1]

    one_card = _form(
        compare="previous", breakdowns=[{"breakdown_column": "country"}], top_n=1,
        series=[{"event": "signup"}],
    )
    assert events_sql_from_form(one_card).count("SELECT * FROM fc_pick_0") == 2
    rows, _meta = _chart(con, one_card)
    assert "series" not in rows[0]
    assert _line(rows, country="UK") == [2, 1, 0, 1]
    assert _line(rows, "fc_prev", country="UK") == [0, 0, 1, 0]
    assert _line(rows, country="(other)") == [0, 0, 1, 0]
    assert _line(rows, "fc_prev", country="(other)") == [4, 2, 0, 0]

    per_card = _form(
        compare="previous", top_n=1, breakdown_by_series=True,
        series=[{"event": "signup", "breakdown_column": "country"},
                {"event": "purchase", "breakdown_column": "country"}],
    )
    sql = events_sql_from_form(per_card)
    assert (sql.count("SELECT * FROM fc_pick_0"), sql.count("SELECT * FROM fc_pick_1")) == (2, 2)
    assert "fc_shared_top" not in sql
    rows, _meta = _chart(con, per_card)
    assert {r["country"] for r in rows if r["series"] == "signup"} == {"UK", "(other)"}
    assert _line(rows, "fc_prev", series="signup", country="UK") == [0, 0, 1, 0]
    assert _line(rows, "fc_prev", series="signup", country="(other)") == [4, 2, 0, 0]
    assert _line(rows, series="purchase", country="US") == [1, 0, 1, 0]
    assert _line(rows, "fc_prev", series="purchase", country="US") == [0, 0, 0, 1]


@pytest.mark.parametrize(
    "extra",
    [
        {"breakdowns": [{"breakdown_column": "country"}], "series": [{"event": "signup"}]},
        {"breakdowns": [{"breakdown_column": "country"}]},
        {"breakdowns": [{"breakdown_column": "country"}], "measure": "sum", "of_column": "amount"},
        {"breakdowns": [{"breakdown_column": "country"}], "measure": "active", "window_days": 2},
        {"breakdown_by_series": True,
         "series": [{"event": "signup", "breakdown_column": "country"},
                    {"event": "purchase", "breakdown_column": "country",
                     "measure": "sum", "of_column": "amount"}]},
    ],
    ids=["one_card", "no_card", "ranked_by_sum", "active", "per_card"],
)
def test_a_named_pick_is_the_cards_own_pick(con, extra):
    """With a comparison each card's pick moves into a named relation both
    windows read; the chart's own lines and values must not move with it."""
    plain = _form(top_n=1, **extra)
    rows, _meta = _chart(con, {**plain, "compare": "previous"})
    assert _own(rows) == _own(_chart(con, plain)[0])


def test_earlier_rows_stop_where_the_chart_window_starts(con):
    for form in (_form(compare="previous"),
                 _form(compare="offset", compare_n=1, compare_unit="week")):
        current, earlier = split_compare_rows(_fetch(con, form))
        assert sorted(r["bucket"][:10] for r in current) == NOV
        assert earlier and max(r["bucket"][:10] for r in earlier) < NOV[0]
    # A week back is 25 to 28 October: one day of rows, 28 October's four.
    assert [(r["bucket"][:10], r["value"]) for r in earlier] == [("2026-10-28", 4)]


def test_the_row_limit_applies_to_each_window(con):
    """Three rows each: October cannot push November out, nor the reverse."""
    form = _form(compare="previous", query_row_limit_run="3")
    assert events_sql_from_form(form).count(f"LIMIT 3 {ROW_CAP_NOTE}") == 2
    current, earlier = split_compare_rows(_fetch(con, form))
    assert [r["bucket"][:10] for r in current] == NOV[1:]
    assert [r["bucket"][:10] for r in earlier] == OCT[1:]
    rows, meta = _chart(con, form)
    assert (meta["shown"], meta["truncated"], meta["note"]) == (False, True, COMPARE_CUT_NOTE)
    assert all("fc_prev" not in row for row in rows)
    # A limit only the chart's window reaches cuts the chart, not the comparison.
    form = _form(compare="offset", compare_n=1, compare_unit="week", query_row_limit_run="4")
    rows, meta = _chart(con, form)
    assert (meta["shown"], meta["truncated"]) == (True, False)
    assert _cells(rows)[-1] == ("2026-11-04", 1, 4, "2026-10-28")


def test_the_fuse_without_a_comparison_is_spelled_as_before(con):
    form = _form(query_row_limit_run="5")
    assert _row_fused("SELECT 1", form, "day") == (
        "SELECT * FROM (\n"
        "  SELECT * FROM (\n"
        "    SELECT 1\n"
        "  ) AS _fc_inner\n"
        "  ORDER BY CAST(bucket AS DATE) DESC\n"
        f"  LIMIT 5 {ROW_CAP_NOTE}\n"
        ") AS _fc_recent\n"
        "ORDER BY CAST(bucket AS DATE)"
    )
    assert _row_fused("SELECT 1", form, "hour_of_day") == (
        "SELECT * FROM (\n"
        "  SELECT * FROM (\n"
        "    SELECT 1\n"
        "  ) AS _fc_inner\n"
        f"  LIMIT 5 {ROW_CAP_NOTE}\n"
        ") AS _fc_recent\n"
        "ORDER BY bucket"
    )
    for extra in ({}, {"series": [{"event": "signup"}, {"event": "purchase"}]},
                  {"breakdowns": [{"breakdown_column": "country"}]}):
        plain = events_sql_from_form(_form(**extra))
        assert "fc_cmp" not in plain
        assert events_sql_from_form(_form(compare="", compare_n=3, compare_unit="week", **extra)) == plain


def _prev_table(con) -> dict:
    """A table whose own column is called ``prev``: 1 November over 31 October."""
    con.execute("CREATE TABLE main.steps (account_id VARCHAR, occurred_at TIMESTAMP, prev VARCHAR)")
    con.executemany(
        "INSERT INTO main.steps VALUES (?, ?, ?)",
        [("a1", "2026-10-31 09:00:00", "cart"),
         ("a1", "2026-11-01 09:00:00", "cart"),
         ("a2", "2026-11-01 10:00:00", "cart"),
         ("a3", "2026-11-01 11:00:00", "home")],
    )
    return _form(table="memory.main.steps", start_date="2026-11-01", end_date="2026-11-01",
                 breakdowns=[{"breakdown_column": "prev"}])


def test_a_callers_column_called_prev_stays_a_group(con):
    """The earlier value travels under our own prefix, so a group column a
    caller named ``prev`` is two lines with or without a comparison."""
    plain = _prev_table(con)
    want = [{"bucket": "2026-11-01", "prev": "cart", "value": 2, "incomplete": False},
            {"bucket": "2026-11-01", "prev": "home", "value": 1, "incomplete": False}]
    assert _own(_chart(con, plain)[0]) == want
    rows, _meta = _chart(con, {**plain, "compare": "previous"})
    assert sorted(rows, key=lambda r: r["prev"]) == [
        {**want[0], "fc_prev": 1, "fc_prev_bucket": "2026-10-31"},
        {**want[1], "fc_prev": None, "fc_prev_bucket": "2026-10-31"},
    ]


@pytest.mark.parametrize(
    "name", ["fc_prev", "fc_prev_bucket", "fc_cmp", "fc_change", "FC_PREV"]
)
def test_a_group_column_with_a_name_the_comparison_uses_is_refused(con, name):
    grouped = _form(breakdowns=[{"breakdown_column": name}])
    assert f"AS {name}" in events_sql_from_form(grouped)
    with pytest.raises(ValueError) as caught:
        events_sql_from_form({**grouped, "compare": "previous"})
    assert str(caught.value) == (
        f'A chart grouped by a column named "{name}" cannot carry a comparison: '
        "the comparison uses that name."
    )
    per_card = _form(compare="previous", breakdown_by_series=True,
                     series=[{"event": "signup"}, {"event": "purchase", "breakdown_column": name}])
    with pytest.raises(ValueError, match="cannot carry a comparison"):
        events_sql_from_form(per_card)


def test_a_volume_card_beside_an_active_card_keeps_its_weeks(con):
    """Two weeks from 26 October over the two from 12 October. Signups are
    counted per week (9 and 3, over 0 and 1); only the Active card's days
    are reduced to a week's last day."""
    form = _form(
        grain="week", start_date="2026-10-26", end_date="2026-11-08", compare="previous",
        series=[{"event": "purchase", "measure": "active", "window_days": 7},
                {"event": "signup", "measure": "total"}],
    )
    assert events_sql_from_form(form).count(" AS fc_roll") == 4
    rows, meta = _chart(con, form)
    assert meta["sentence"] == "Compared with 12 Oct to 25 Oct, the 14 days before."
    assert all("fc_roll" not in row and "fc_cmp" not in row for row in rows)
    assert _cells([r for r in rows if r["series"] == "signup"]) == [
        ("2026-10-26", 9, 0, "2026-10-12"),
        ("2026-11-02", 3, 1, "2026-10-19"),
    ]
    # Purchasers in the 7 days to each Sunday: a1 to 1 November, a3 to the 8th.
    active = "purchase · Weekly active account_id (7 days)"
    assert _line(rows, series=active) == [1, 1]
    # No purchase in the earlier weeks or the 6 days before them: no earlier line.
    assert _line(rows, "fc_prev", series=active) == [None, None]


@pytest.mark.parametrize("compare", ["", "previous"])
@pytest.mark.parametrize("grain", ["day", "week"])
@pytest.mark.parametrize("cards", [1, 2])
@pytest.mark.parametrize("names", [("fc_roll",), ("FC_ROLL",), ("fc_roll", "fc_roll_")])
def test_callers_columns_called_like_the_active_flag_stay_groups(con, names, cards, grain, compare):
    """An Active overlay adds a flag column. It gives way to a group column of
    that name: the chart is the one drawn when the column is called ``country``."""
    con.execute("CREATE TABLE main.plain AS SELECT *, country AS country_2 FROM main.events")
    renamed = dict(zip(("country", "country_2"), names))
    con.execute("CREATE TABLE main.named AS SELECT account_id, event_name, occurred_at, "
                + ", ".join(f"{old} AS {new}" for old, new in renamed.items()) + " FROM main.plain")

    def form(table: str, columns) -> dict:
        return _form(
            table=f"memory.main.{table}", grain=grain, compare=compare,
            start_date="2026-10-26", end_date="2026-11-08",
            breakdowns=[{"breakdown_column": column} for column in columns],
            series=[{"event": "signup", "measure": "active", "window_days": 7},
                    {"event": "purchase", "measure": "total"}][:cards],
        )

    want, _ = _chart(con, form("plain", renamed))
    assert len({row["country"] for row in want}) > 1
    got, _ = _chart(con, form("named", renamed.values()))
    want = [{renamed.get(k, k): v for k, v in row.items()} for row in want]

    def cells(rows):
        return sorted(sorted((k, str(v)) for k, v in row.items()) for row in rows)

    assert cells(got) == cells(want)


def test_the_event_volume_panel_keeps_to_the_chart_window(con):
    from factcat_app.query import volume_sql_from_form

    form = _form(series=[{"event": "signup"}])
    assert volume_sql_from_form({**form, "compare": "previous"}) == volume_sql_from_form(form)


# ---- Active users at Week grain, both windows, against brute force -----------

TODAY = datetime.now(timezone.utc).date()


def _active_rows() -> list[tuple[str, date]]:
    rng = random.Random(57)
    return [
        (f"u{i}", TODAY - timedelta(days=rng.randint(0, 70)))
        for i in range(16)
        for _ in range(rng.randint(1, 6))
    ]


ACTIVE = _active_rows()


def _active_truth(day: date, window: int) -> int:
    first = day - timedelta(days=window - 1)
    return len({u for u, at in ACTIVE if first <= at <= day})


@pytest.mark.parametrize("window", [1, 7, 30])
@pytest.mark.parametrize("week_start", ["monday", "sunday"])
def test_active_weeks_match_brute_force_in_both_windows(monkeypatch, window, week_start):
    """Each earlier week reads the value on its own last day; the current
    week reads today's. Nothing of one window's look-back leaks into the other."""
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    con = duckdb.connect()
    con.execute("CREATE TABLE main.events (user_id VARCHAR, occurred_at TIMESTAMP)")
    con.executemany(
        "INSERT INTO main.events VALUES (?, ?)", [(u, f"{at} 12:00:00") for u, at in ACTIVE]
    )
    form = {
        "kind": "duckdb", "table": "memory.main.events", "entity": "user_id",
        "event_time": "occurred_at", "event_time_tz": "reporting", "measure": "active",
        "window_days": window, "grain": "week", "week_start": week_start,
        "range_mode": "last", "range_unit": "week", "range_n": 3, "include_current": True,
        "exact": True, "compare": "previous",
    }
    now = datetime.combine(TODAY, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=12)
    rows, meta = _chart(con, form, now=now)
    back = (TODAY.weekday() + 1) % 7 if week_start == "sunday" else TODAY.weekday()
    this_week = TODAY - timedelta(days=back)
    weeks = [this_week + timedelta(days=7 * k) for k in (-2, -1, 0)]
    assert _cells(rows) == [
        (
            week.isoformat(),
            _active_truth(min(week + timedelta(days=6), TODAY), window),
            _active_truth(week - timedelta(days=15), window),
            (week - timedelta(days=21)).isoformat(),
        )
        for week in weeks
    ]
    assert meta["first"] == (weeks[0] - timedelta(days=21)).isoformat()
    assert meta["last"] == (weeks[0] - timedelta(days=1)).isoformat()


def _month_before(first: date) -> tuple[date, date]:
    last = first - timedelta(days=1)
    return last.replace(day=1), last


@pytest.mark.parametrize("window", [1, 7])
@pytest.mark.parametrize("week_start", ["monday", "sunday"])
def test_active_weeks_of_a_month_stop_at_each_months_last_day(monkeypatch, window, week_start):
    """Last month by week over the month before it. A month rarely ends on a
    week's last day, so each month's final week reads the value on that
    month's own last day, never on a day of the next month."""
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    rng = random.Random(58)
    seen = [
        (f"u{i}", TODAY - timedelta(days=rng.randint(0, 110)))
        for i in range(12)
        for _ in range(rng.randint(2, 9))
    ]
    con = duckdb.connect()
    con.execute("CREATE TABLE main.events (user_id VARCHAR, occurred_at TIMESTAMP)")
    con.executemany(
        "INSERT INTO main.events VALUES (?, ?)", [(u, f"{at} 12:00:00") for u, at in seen]
    )

    def truth(day: date) -> int:
        return len({u for u, at in seen if day - timedelta(days=window - 1) <= at <= day})

    def week_of(day: date) -> date:
        back = (day.weekday() + 1) % 7 if week_start == "sunday" else day.weekday()
        return day - timedelta(days=back)

    def points(first: date, last: date) -> list[tuple[str, int]]:
        out, week = [], week_of(first)
        while week <= last:
            out.append((week.isoformat(), truth(min(week + timedelta(days=6), last))))
            week += timedelta(days=7)
        return out

    form = {
        "kind": "duckdb", "table": "memory.main.events", "entity": "user_id",
        "event_time": "occurred_at", "event_time_tz": "reporting", "measure": "active",
        "window_days": window, "grain": "week", "week_start": week_start,
        "range_mode": "previous", "range_unit": "month", "exact": True, "compare": "previous",
    }
    now = datetime.combine(TODAY, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=12)
    rows, meta = _chart(con, form, now=now)
    this = _month_before(TODAY.replace(day=1))
    before = _month_before(this[0])
    assert (meta["first"], meta["last"]) == (before[0].isoformat(), before[1].isoformat())
    now_points, old_points = points(*this), points(*before)
    under = old_points + [(None, None)] * len(now_points)
    assert _cells(rows) == [
        (week, value, under[i][1], under[i][0]) for i, (week, value) in enumerate(now_points)
    ]


# ---- the endpoints -----------------------------------------------------------

BODY = {
    "project": "p", "location": "EU", "table": "analytics.events", "entity": "account_id",
    "event_time": "occurred_at", "measure": "total", "grain": "day", "range_mode": "custom",
    "custom_kind": "absolute", "start_date": "2026-11-01", "end_date": "2026-11-02",
    "credentials": "/tmp/sa.json",
}
PLAIN_ROWS = [{"bucket": "2026-11-01", "value": 3}, {"bucket": "2026-11-02", "value": 1}]
BOTH_ROWS = [
    {"bucket": "2026-11-01", "value": 3, "fc_cmp": 0},
    {"bucket": "2026-11-02", "value": 1, "fc_cmp": 0},
    {"bucket": "2026-10-30", "value": 7, "fc_cmp": 1},
    {"bucket": "2026-10-31", "value": 9, "fc_cmp": 1},
]


@pytest.fixture()
def api(monkeypatch):
    """A client over a mocked warehouse, with the clock held at ``LATER``."""
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[], bytes_processed=10)
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    monkeypatch.setattr("factcat_app.main._now_in_zone", lambda form: LATER)
    monkeypatch.setattr("factcat_app.query._now_in_zone", lambda form: LATER)
    return TestClient(app), warehouse


def test_run_pairs_the_windows_and_says_what_it_compared(api):
    client, warehouse = api
    warehouse.run.return_value = QueryResult(rows=BOTH_ROWS)
    form = {**BODY, "compare": "previous"}
    body = client.post("/api/run", json=form).json()
    assert body["ok"] is True
    assert body["rows"] == [
        {"bucket": "2026-11-01", "value": 3, "incomplete": False, "fc_prev": 7,
         "fc_prev_bucket": "2026-10-30"},
        {"bucket": "2026-11-02", "value": 1, "incomplete": False, "fc_prev": 9,
         "fc_prev_bucket": "2026-10-31"},
    ]
    assert "fc_cmp" not in str(body["rows"])
    assert body["series_order"] == []
    assert (body["truncated"], body["limit"]) == (False, 1_000_000)
    sentence = "Compared with 30 Oct to 31 Oct, the 2 days before."
    assert body["compare"] == {
        "mode": "previous", "sentence": sentence, "first": "2026-10-30", "last": "2026-10-31",
        "shown": True, "truncated": False, "options": compare_options(form, LATER),
    }
    # One job, and the header is the pane's: the warehouse gets the bare statement.
    (call,) = warehouse.run.call_args_list
    assert call.args[0] == events_sql_from_form(form)
    assert body["sql"] == f"-- {sentence}\n{call.args[0]}"


def test_run_keeps_an_overlays_series_and_strips_the_flags(api):
    client, warehouse = api
    series = [{"event": "signup", "measure": "active", "window_days": 1},
              {"event": "purchase", "measure": "total"}]
    name = "signup · Daily active account_id (1 day)"
    warehouse.run.return_value = QueryResult(rows=[
        {"bucket": "2026-11-01", "series": name, "fc_cmp": 0, "fc_roll": 1, "value": 2},
        {"bucket": "2026-11-01", "series": "purchase", "fc_cmp": 0, "fc_roll": 0, "value": 5},
        {"bucket": "2026-10-30", "series": name, "fc_cmp": 1, "fc_roll": 1, "value": 4},
    ])
    body = client.post(
        "/api/run", json={**BODY, "event_column": "event_name", "series": series,
                          "compare": "previous"},
    ).json()
    assert body["ok"] is True, body
    assert body["series_order"] == [name, "purchase"]
    assert [(r["bucket"], r["series"], r["value"], r["fc_prev"]) for r in body["rows"]] == [
        ("2026-11-01", name, 2, 4),
        ("2026-11-01", "purchase", 5, None),
        ("2026-11-02", name, 0, 0),
        ("2026-11-02", "purchase", 0, None),
    ]
    assert all(set(r) == {"bucket", "series", "value", "incomplete", "fc_prev", "fc_prev_bucket"}
               for r in body["rows"])
    # The pane names both captions; each is one comment line.
    head = body["sql"].split("\n")[:2]
    assert head[0].startswith("-- Daily active account_id (DAU):")
    assert head[1] == "-- Compared with 30 Oct to 31 Oct, the 2 days before."


def test_run_does_not_show_a_comparison_the_row_limit_cut(api):
    client, warehouse = api
    warehouse.run.return_value = QueryResult(rows=BOTH_ROWS)
    body = client.post(
        "/api/run", json={**BODY, "compare": "previous", "query_row_limit_run": "2"}
    ).json()
    assert body["truncated"] is True
    assert (body["compare"]["shown"], body["compare"]["truncated"]) == (False, True)
    assert body["compare"]["note"] == COMPARE_CUT_NOTE
    assert all(set(r) == {"bucket", "value", "incomplete"} for r in body["rows"])


def test_without_a_comparison_the_run_is_what_it_was(api):
    """No comparison, no trace of one: the same keys, rows, statement and pane
    text whether the compare keys are absent, empty or left over from an offset."""
    client, warehouse = api
    warehouse.run.return_value = QueryResult(rows=PLAIN_ROWS)
    plain = client.post("/api/run", json=BODY).json()
    sent = warehouse.run.call_args.args[0]
    assert plain == {
        "ok": True,
        "sql": sent,
        "active_note": None,
        "rows": [dict(row, incomplete=False) for row in PLAIN_ROWS],
        "partial_days": {},
        "series_order": [],
        "series_names": [],
        "subtitle": [],
        "footnotes": [],
        "truncated": False,
        "limit": 1_000_000,
    }
    assert "fc_cmp" not in sent and "_fc_windows" not in sent
    for keys in ({"compare": ""}, {"compare": "", "compare_n": 52, "compare_unit": "week"}):
        assert client.post("/api/run", json={**BODY, **keys}).json() == plain
        assert warehouse.run.call_args.args[0] == sent
        assert client.post("/api/sql", json={**BODY, **keys}).json() == (
            client.post("/api/sql", json=BODY).json()
        )
    assert set(client.post("/api/sql", json=BODY).json()) == {"ok", "sql", "active_note"}


def test_the_estimate_and_the_pane_work_on_the_one_statement(api):
    client, warehouse = api
    form = {**BODY, "compare": "offset", "compare_n": 52, "compare_unit": "week"}
    sql = events_sql_from_form(form)
    est = client.post("/api/estimate", json=form).json()
    assert (est["ok"], est["bytes"], est["over_cap"]) == (True, 10, False)
    (call,) = warehouse.run.call_args_list
    assert call.kwargs == {"dry_run": True}
    assert call.args[0] == sql and sql.count(" AS fc_cmp") == 2
    pane = client.post("/api/sql", json=form).json()
    sentence = "Compared with 2 Nov to 3 Nov 2025, 52 weeks earlier."
    assert pane == {
        "ok": True, "sql": f"-- {sentence}\n{sql}", "active_note": None, "compare_note": sentence,
    }


def test_the_cap_refuses_the_one_statement(api):
    client, warehouse = api
    warehouse.run.side_effect = BytesCapError("too big", bytes_processed=99, maximum_bytes_billed=1)
    form = {**BODY, "compare": "previous"}
    est = client.post("/api/estimate", json=form).json()
    assert (est["ok"], est["over_cap"], est["bytes"], est["cap"]) == (True, True, 99, 1)
    res = client.post("/api/run", json=form)
    assert res.status_code == 400
    body = res.json()
    assert (body["over_cap"], body["bytes"], body["cap"]) == (True, 99, 1)
    assert body["sql"] == events_sql_from_form(form)
    assert "rows" not in body and "compare" not in body


@pytest.mark.parametrize("path", ["/api/run", "/api/sql", "/api/estimate"])
def test_an_unknown_compare_value_is_refused_before_any_job(api, path):
    client, warehouse = api
    res = client.post(path, json={**BODY, "compare": "last_year"})
    assert res.status_code == 400
    assert res.json()["error"] == 'Compare must be "previous", "offset" or empty.'
    assert not warehouse.run.called


def test_the_menu_endpoint_dates_each_choice_without_a_warehouse(api):
    client, warehouse = api
    form = {"range_mode": "last", "range_unit": "day", "range_n": 7, "include_current": True,
            "reporting_timezone": "Asia/Tokyo"}
    res = client.post("/api/compare_options", json=form).json()
    assert res == {"ok": True, "options": compare_options(form, LATER)}
    assert [o["label"] for o in res["options"]] == [
        "No comparison",
        "Previous period: 16 Nov to 23 Nov",
        "A year earlier: 25 Nov to 2 Dec 2025",
    ]
    assert not warehouse.run.called
    bad = client.post("/api/compare_options", json={"range_mode": "custom", "start_date": "x"})
    assert bad.status_code == 400 and bad.json()["ok"] is False


def test_the_compare_keys_save_and_load(api):
    client, warehouse = api
    assert (config.DEFAULTS["compare"], config.load()["compare"]) == ("", "")
    form = {**BODY, "compare": "offset", "compare_n": 12, "compare_unit": "month", "grain": "month"}
    assert client.post("/api/run", json=form).json()["ok"] is True
    saved = config.load()
    assert (saved["compare"], saved["compare_n"], saved["compare_unit"]) == ("offset", 12, "month")
    # A run that does not send the keys leaves the saved choice alone.
    client.post("/api/run", json=BODY)
    assert config.load()["compare"] == "offset"
    client.post("/api/run", json={**BODY, "compare": ""})
    assert config.load()["compare"] == ""


def _between(html: str, start: str, end: str) -> str:
    return html.split(start, 1)[1].split(end, 1)[0]


def test_a_saved_comparison_comes_back_on_the_page(api):
    """Mutation: drop ``compareKeyPart(body)`` from either key -> red."""
    client, _warehouse = api
    config.save({**BODY, "compare": "offset", "compare_n": 52, "compare_unit": "week"})
    html = client.get("/events").text
    assert '<input type="hidden" name="compare" id="compare" value="offset">' in html
    assert '<input type="hidden" name="compare_n" id="compare_n" value="52">' in html
    assert '<input type="hidden" name="compare_unit" id="compare_unit" value="week">' in html
    # First paint carries the server's names and the saved choice; the dates arrive with the menu.
    button = _between(html, '<button type="button" id="compare_choice"', "</button>")
    assert 'aria-haspopup="listbox"' in button and 'aria-expanded="false"' in button
    assert f'<span id="compare-chosen">{COMPARE_NAMES["year"]}</span>' in button
    menu = _between(html, '<ul id="compare-list" role="listbox"', "</ul>")
    options = [line.strip() for line in menu.splitlines() if "<li" in line]
    for line, (value, name), chosen in zip(options, COMPARE_NAMES.items(), ("false", "false", "true")):
        assert f'role="option"' in line and f'data-value="{value}"' in line
        assert f'aria-selected="{chosen}"' in line
        assert f'<span class="compare-name">{name}</span><span class="compare-dates"></span>' in line
    assert len(options) == 3 and "<select id=\"compare_choice\"" not in html
    assert [o["name"] for o in compare_options(BODY, LATER)] == list(COMPARE_NAMES.values())
    # The stale note and the estimate chip follow the choice.
    for fn in ("estimateKey", "resultKey"):
        assert "compareKeyPart(body)," in _between(html, f"function {fn}(body) {{", "}")
    # The compared columns' headings have one definition, in the page script.
    assert html.count('"Compared "') == 1 and html.count('"Before"') == 1
    # Its sentences are the server's: the page holds no copy of either.
    assert '"Compared with ' not in html and COMPARE_CUT_NOTE not in html
    # The estimate chip is the only cost statement, and it promises no multiple.
    assert "Both periods are in this one query." in html
    lowered = html.lower()
    assert not any(word in lowered for word in ("doubles", "twice the", "two times", "2x the"))


def test_the_page_skips_the_comparisons_keys_only_on_a_run_that_carries_one(api):
    client, _warehouse = api
    html = client.get("/events").text
    # The two keys are skipped only on a run that carries a comparison, so a
    # column of that name is still a group without one.
    assert 'compareKeys = data.compare ? ["fc_prev", "fc_prev_bucket"] : [];' in html
    assert 'new Set(["bucket", "value", "incomplete", ...compareKeys])' in html
    assert "!compareKeys.includes(k)" in html
    assert html.count('"fc_prev"') == 1
    # A caller's own column called prev is a group to the page, as it always was.
    assert '"prev"' not in html and '"prev_bucket"' not in html


def test_without_a_comparison_a_column_called_prev_reaches_the_page(api):
    client, warehouse = api
    rows = [{"bucket": "2026-11-01", "prev": "cart", "prev_bucket": "x", "value": 2}]
    warehouse.run.return_value = QueryResult(rows=rows)
    form = {**BODY, "breakdowns": [{"breakdown_column": "prev"}, {"breakdown_column": "prev_bucket"}]}
    body = client.post("/api/run", json=form).json()
    assert body["rows"][0] == {**rows[0], "incomplete": False}
    assert "compare" not in body
