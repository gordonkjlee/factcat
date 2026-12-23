"""A week the range starts or ends inside is marked partial, with the days it covers.

Worked by hand. "Previous month" seen on Wednesday 23 Dec 2026 is November
2026: Sunday 1 Nov to Monday 30 Nov. Monday weeks put it in six points: the
week of 26 Oct covers only 1 Nov, the weeks of 2, 9, 16 and 23 Nov are whole,
and the week of 30 Nov covers only 30 Nov. "This month" is 1 to 23 Dec: the
week of 30 Nov covers 1 to 6 Dec, the week of 21 Dec is the current one.

Mutations that must fail:
- leave cut periods unmarked -> every count case
- mark a leading cut on Active -> test_active_marks_only_a_period_that_ends_short
- let a cut period's days run to the period's own end -> test_the_days_covered_are_sent
"""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from factcat_app.query import (
    active_caption,
    annotate_incomplete,
    cut_periods,
    series_labels,
)

NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
PREVIOUS = {"range_mode": "previous", "range_unit": "month"}
THIS = {"range_mode": "this", "range_unit": "month"}
NOV_WEEKS = ["2026-10-26", "2026-11-02", "2026-11-09", "2026-11-16", "2026-11-23", "2026-11-30"]
DEC_WEEKS = ["2026-11-30", "2026-12-07", "2026-12-14", "2026-12-21"]


def _form(measure: str, rng: dict, **extra) -> dict:
    return {"kind": "bigquery", "measure": measure, "grain": "week", "week_start": "monday",
            "reporting_timezone": "UTC", "window_days": 7, "series": [], **rng, **extra}


def _marked(form: dict, weeks: list[str], series: str | None = None) -> list[str]:
    rows = [{"bucket": w, "value": 1, **({"series": series} if series else {})} for w in weeks]
    return [r["bucket"] for r in annotate_incomplete(rows, form, now=NOW) if r["incomplete"]]


def test_the_days_covered_are_sent():
    assert cut_periods(_form("total", PREVIOUS), NOW) == {
        "2026-10-26": (date(2026, 11, 1), date(2026, 11, 1)),
        "2026-11-30": (date(2026, 11, 30), date(2026, 11, 30)),
    }
    # The current week is "through today", never a cut.
    assert cut_periods(_form("total", THIS), NOW) == {
        "2026-11-30": (date(2026, 12, 1), date(2026, 12, 6)),
    }


def test_a_sunday_week_cuts_where_its_own_weeks_fall():
    # Sunday weeks: 1 Nov opens a whole week, and 29 Nov's week covers 29 and 30 Nov.
    assert cut_periods(_form("total", PREVIOUS, week_start="sunday"), NOW) == {
        "2026-11-29": (date(2026, 11, 29), date(2026, 11, 30)),
    }


@pytest.mark.parametrize("measure", ["total", "uniques"])
def test_a_count_marks_both_ends(measure):
    assert _marked(_form(measure, PREVIOUS), NOV_WEEKS) == ["2026-10-26", "2026-11-30"]
    assert _marked(_form(measure, THIS), DEC_WEEKS) == ["2026-11-30", "2026-12-21"]


def test_active_marks_only_a_period_that_ends_short():
    # The leading week is read on 1 Nov with a look-back reaching before it: complete.
    assert _marked(_form("active", PREVIOUS), NOV_WEEKS) == ["2026-11-30"]
    assert _marked(_form("active", THIS), DEC_WEEKS) == ["2026-12-21"]


def test_each_series_follows_its_own_measure():
    form = _form("total", PREVIOUS, event_column="event_name", series=[
        {"event": "signup", "measure": "active", "window_days": 7},
        {"event": "purchase", "measure": "total"},
    ])
    active, total = series_labels(form)
    assert _marked(form, NOV_WEEKS, active) == ["2026-11-30"]
    assert _marked(form, NOV_WEEKS, total) == ["2026-10-26", "2026-11-30"]


def test_whole_periods_are_not_cut():
    form = _form("total", {"range_mode": "last", "range_unit": "week", "range_n": 4})
    assert cut_periods(form, NOW) == {}
    assert cut_periods({**form, "grain": "day"}, NOW) == {}


def test_the_active_caption_says_in_the_range():
    text = active_caption(_form("active", PREVIOUS), NOW)
    assert text.endswith("A week shows the value on its last day in the range.")


def test_the_volume_panel_counts_rows_so_both_ends_are_partial():
    """Mutation that must fail: judge volume rows by the chart's Active measure."""
    from factcat_app.query import volume_rows

    form = _form("active", PREVIOUS, event_column="event_name")
    rows = [{"bucket": w, "event": "signup", "rows": 5} for w in NOV_WEEKS]
    out = volume_rows(rows, form, ["signup"], NOW)
    assert [r["bucket"] for r in out if r["incomplete"]] == ["2026-10-26", "2026-11-30"]
