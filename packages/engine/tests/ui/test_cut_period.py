"""A week the range cuts short says which days it covers, in the tooltip and the PNG footnote.

/api/run is answered by hand with the server's shape (``partial_days``); the
server's side is held by the unit tests of ``cut_periods``.

Mutations that must fail:
- ignore ``partial_days`` in the tooltip (every partial point "through today"):
  ``test_a_cut_week_names_its_days_and_the_current_week_says_through_today``;
- drop the cut points from the footnotes, or write a footnote's period as a raw
  date: ``test_the_png_footnote_names_each_cut_week``;
- the volume tooltip ignores ``partial_days``:
  ``test_the_volume_tooltip_names_the_days_a_cut_week_covers``;
- dash only a segment that ends at a partial point:
  ``test_a_cut_week_names_its_days_and_the_current_week_says_through_today``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from .test_compare import _tooltip
from .test_volume_pane import MAPPING, _open, _volume_answer

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

WEEKLY = {**MAPPING, "grain": "week", "range_mode": "last", "range_unit": "week", "range_n": 6,
          "chart_type": "line", "pane_volume_open": False}
# Previous month (November 2026) by Monday weeks: the first and last weeks are cut.
NOV = ["2026-10-26", "2026-11-02", "2026-11-09", "2026-11-16", "2026-11-23", "2026-11-30"]
PREVIOUS = {"2026-10-26": ["2026-11-01", "2026-11-01"], "2026-11-30": ["2026-11-30", "2026-11-30"]}
# This month seen on 23 Dec: the first week is cut, the last is the current one.
DEC = ["2026-11-30", "2026-12-07", "2026-12-14", "2026-12-21"]
THIS = {"2026-11-30": ["2026-12-01", "2026-12-06"]}


def _answer(weeks, partial, marked) -> dict:
    rows = [{"bucket": w, "value": 10 + i, "incomplete": w in marked} for i, w in enumerate(weeks)]
    return {"ok": True, "sql": "SELECT 1", "rows": rows, "series_order": [], "truncated": False,
            "limit": 1000, "partial_days": partial}


def test_a_cut_week_names_its_days_and_the_current_week_says_through_today(new_page, base_url):
    ev = _open(new_page, base_url, WEEKLY, run=_answer(NOV, PREVIOUS, set(PREVIOUS)))
    ev.run_query()
    assert ev.errors == []
    assert _tooltip(ev.page, 0, 0)["lines"] == ["10 — partial, 1 Nov"]
    assert _tooltip(ev.page, 0, 1)["lines"] == ["11"]
    assert _tooltip(ev.page, 0, 5)["lines"] == ["15 — partial, 30 Nov"]
    dashed = ev.page.evaluate("""() => { const d = chart.data.datasets[0];
      return [0, 1, 2, 3, 4].map((k) => !!d.segment.borderDash({p0DataIndex: k, p1DataIndex: k + 1})); }""")
    assert dashed == [True, False, False, False, True]

    ev = _open(new_page, base_url, WEEKLY, run=_answer(DEC, THIS, {"2026-11-30", "2026-12-21"}))
    ev.run_query()
    assert _tooltip(ev.page, 0, 0)["lines"] == ["10 — partial, 1\u20136 Dec"]
    assert _tooltip(ev.page, 0, 3)["lines"] == ["13 — partial, through today"]


def test_the_png_footnote_names_each_cut_week(new_page, base_url):
    ev = _open(new_page, base_url, WEEKLY, run=_answer(NOV, PREVIOUS, set(PREVIOUS)))
    ev.run_query()
    assert ev.page.evaluate("exportFootnotes()")[-2:] == [
        "The week of 26 Oct covers only 1 Nov.",
        "The week of 30 Nov covers only 30 Nov.",
    ]
    ev = _open(new_page, base_url, WEEKLY, run=_answer(DEC, THIS, {"2026-11-30", "2026-12-21"}))
    ev.run_query()
    # One family, in the order of the axis: each names its week the same way.
    assert ev.page.evaluate("exportFootnotes()")[-2:] == [
        "The week of 30 Nov covers only 1\u20136 Dec.",
        "The week of 21 Dec is still in progress, up to today.",
    ]


def _volume(weeks, partial, marked) -> dict:
    rows = [{"bucket": w, "event": "signup_completed", "rows": 20 + i, "incomplete": w in marked,
             "flag": None, "typical": None, "same_weekday": False} for i, w in enumerate(weeks)]
    return _volume_answer(grain="week", rows=rows, note=[], unusual=0, partial_days=partial)


def test_the_volume_tooltip_names_the_days_a_cut_week_covers(new_page, base_url):
    ev = _open(new_page, base_url, {**WEEKLY, "pane_volume_open": True},
               run=_answer(NOV, PREVIOUS, set(PREVIOUS)), volume=_volume(NOV, PREVIOUS, set(PREVIOUS)))
    ev.run_query()
    ev.page.wait_for_function("volumeData && volumeData.rows.length === 6")
    tips = ev.page.evaluate("volumeData.rows.map((r) => volumeTooltip(r, 'week'))")
    assert tips[0].endswith("partial, 1 Nov"), tips[0]
    assert "partial" not in tips[1]
    assert tips[5].endswith("partial, 30 Nov"), tips[5]


@pytest.mark.parametrize("grain,buckets,partial,named", [
    ("day", ["2026-12-22", "2026-12-23"], {}, "23 Dec is still in progress."),
    ("month", ["2026-11-01", "2026-12-01"], {}, "December 2026 is still in progress, up to today."),
    ("month", ["2026-10-01", "2026-11-01"], {"2026-10-01": ["2026-10-15", "2026-10-31"]},
     "October 2026 covers only 15\u201331 Oct."),
])
def test_a_day_or_a_month_is_named_by_its_date(new_page, base_url, grain, buckets, partial, named):
    """Mutation: pass the raw bucket as {at}, or give a month its first day -> red."""
    mapping = {**WEEKLY, "grain": grain, "range_unit": "day", "range_n": 2}
    ev = _open(new_page, base_url, mapping, run=_answer(buckets, partial, set(partial) or {buckets[-1]}))
    ev.run_query()
    assert ev.page.evaluate("exportFootnotes()")[-1:] == [named]
    assert ev.errors == []


@pytest.mark.parametrize("style,hour,label,named", [
    ("3", 9, "9", "9:00"), ("3h", 9, "9h", "9h"), ("3pm", 22, "10pm", "10pm"), ("03:00", 14, "14:00", "14:00"),
])
def test_the_hour_in_progress_is_named_from_the_raw_bucket(new_page, base_url, style, hour, label, named):
    """Mutation: name the hour from the display label (r.bucket) -> red: style 3 drops a
    one-digit hour, and 3pm reads 22:00 as 10. Or leave the bare "9" of style 3 -> red."""
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"hour_style": style}), encoding="utf-8")
    try:
        buckets = [f"2026-12-23 {hour - 1:02d}:00:00", f"2026-12-23 {hour:02d}:00:00"]
        mapping = {**WEEKLY, "grain": "hour", "range_unit": "hour", "range_n": 2}
        ev = _open(new_page, base_url, mapping, run=_answer(buckets, {}, {buckets[-1]}))
        ev.run_query()
        assert ev.page.evaluate(f"formatHourLabel({hour})") == label
        assert ev.page.evaluate("exportFootnotes()")[-1:] == [
            f"{named} on 23 Dec is still in progress."
        ]
        assert ev.errors == []
    finally:
        Path(os.environ["FACTCAT_PREFS"]).write_text("{}", encoding="utf-8")
