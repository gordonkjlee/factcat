"""The y axis has its own number format; Values formats labels, tooltips and the table.

/api/run is answered by hand with fractional values (an average), so the two
formats differ visibly.

Mutations that must fail:
- format the ticks with the Values kind -> test_the_axis_and_the_values_format_apart
- drop the whole-number stepping for an Integer axis -> test_the_axis_and_the_values_format_apart
- render the Axis select without falling back to Values -> test_a_chart_saved_before_the_axis_format_draws_its_axis_like_its_values
- step an Integer axis in whole numbers whatever the data -> test_an_integer_axis_on_values_below_one_keeps_its_scale
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from .test_volume_pane import DAYS, MAPPING, _open

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

AVERAGES = [2.39, 2.67, 2.37, 2.21, 2.46, 2.56, 2.06, 2.18]
TICKS = "() => Chart.getChart('chart').scales.y.ticks.map((t) => t.label)"


def _answer() -> dict:
    rows = [{"bucket": d, "value": v, "incomplete": False} for d, v in zip(DAYS, AVERAGES)]
    return {"ok": True, "sql": "SELECT 1", "rows": rows, "series_order": [], "truncated": False, "limit": 1000}


def _drawn(new_page, base_url, **fmt):
    ev = _open(new_page, base_url, mapping={**MAPPING, **fmt, "chart_labels": True}, run=_answer())
    ev.run_query()
    return ev


def test_the_axis_and_the_values_format_apart(new_page, base_url):
    ev = _drawn(new_page, base_url, chart_value_format="dp2", chart_axis_format="int")
    page = ev.page
    ticks = page.evaluate(TICKS)
    assert ticks and all(t.isdigit() for t in ticks), ticks
    # Whole-number steps: every grid line has a label, none is a repeat of a rounded fraction.
    assert len(set(ticks)) == len(ticks), ticks
    assert page.inner_text("#result-table tbody tr:first-child td:last-child").strip() in {"2.39", "2.18"}
    tip = page.evaluate("""() => { const c = Chart.getChart('chart');
      return c.options.plugins.tooltip.callbacks.label({dataset: c.data.datasets[0], parsed: {y: 2.39}, raw: 2.39,
        dataIndex: 0, datasetIndex: 0, chart: c}); }""")
    assert "2.39" in str(tip), tip
    assert ev.errors == []


def test_changing_the_axis_format_redraws_the_axis_only(new_page, base_url):
    ev = _drawn(new_page, base_url, chart_value_format="dp2", chart_axis_format="dp2")
    page = ev.page
    assert all("." in t for t in page.evaluate(TICKS))
    page.click("#format-pop > summary")
    page.select_option("#chart_axis_format", "int")
    page.wait_for_timeout(200)
    assert all(t.isdigit() for t in page.evaluate(TICKS))
    assert page.input_value("#chart_value_format") == "dp2"
    assert ev.errors == []


def test_a_chart_saved_before_the_axis_format_draws_its_axis_like_its_values(new_page, base_url):
    mapping = {k: v for k, v in MAPPING.items() if k != "chart_axis_format"}
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps({**mapping, "chart_value_format": "dp1"}), encoding="utf-8")
    ev = _drawn(new_page, base_url, chart_value_format="dp1")
    assert ev.page.input_value("#chart_axis_format") == "dp1"
    assert all(t.count(".") == 1 and len(t.split(".")[1]) == 1 for t in ev.page.evaluate(TICKS))
    assert ev.errors == []


def test_an_integer_axis_on_values_below_one_keeps_its_scale(new_page, base_url):
    """A rate of 0.02 to 0.08 on an Integer axis must still fill the plot, not sit under a 0 to 1 scale."""
    small = {"ok": True, "sql": "SELECT 1", "series_order": [], "truncated": False, "limit": 1000,
             "rows": [{"bucket": d, "value": v, "incomplete": False}
                      for d, v in zip(DAYS, [0.02, 0.05, 0.08, 0.04, 0.06, 0.03, 0.07, 0.05])]}
    ev = _open(new_page, base_url, mapping={**MAPPING, "chart_value_format": "dp2", "chart_axis_format": "int"}, run=small)
    ev.run_query()
    top = ev.page.evaluate("() => Chart.getChart('chart').scales.y.max")
    assert top < 0.2, top
    assert ev.errors == []
