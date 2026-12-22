"""The Events chart's y scale: linear, log10, or asinh (a log that keeps zero).

/api/run is answered by hand with values that span orders of magnitude and a 0.

Mutations that must fail:
- draw a 0 on the log scale instead of leaving it out -> test_log10_leaves_out_a_zero_and_says_so
- label every log tick, not only the powers of ten -> test_log10_names_the_powers_of_ten
- place asinh values linearly -> test_asinh_draws_zero_and_spaces_like_a_log
"""

from __future__ import annotations

import pytest

from .test_volume_pane import DAYS, MAPPING, _open

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

VALUES = [3, 0, 40, 400, 7, 90, 1200, 15]
TICKS = "() => Chart.getChart('chart').scales.y.ticks.map((t) => t.label.replaceAll(',', ''))"


def _answer() -> dict:
    rows = [{"bucket": d, "value": v, "incomplete": False} for d, v in zip(DAYS, VALUES)]
    return {"ok": True, "sql": "SELECT 1", "rows": rows, "series_order": [], "truncated": False, "limit": 1000}


def _drawn(new_page, base_url, scale):
    ev = _open(new_page, base_url, mapping={**MAPPING, "chart_y_scale": scale}, run=_answer())
    ev.run_query()
    return ev


def test_log10_names_the_powers_of_ten(new_page, base_url):
    ev = _drawn(new_page, base_url, "log10")
    named = [t for t in ev.page.evaluate(TICKS) if t]
    assert named == ["1", "10", "100", "1000"], named
    assert ev.page.evaluate("() => Chart.getChart('chart').scales.y.type") == "logarithmic"
    assert ev.errors == []


def test_log10_leaves_out_a_zero_and_says_so(new_page, base_url):
    ev = _drawn(new_page, base_url, "log10")
    drawn = ev.page.evaluate("() => Chart.getChart('chart').data.datasets[0].data")
    assert drawn[1] is None and drawn[0] == 3
    assert ev.page.inner_text("#scale-note") == "1 point at 0 or below is not drawn on a log scale; Log, keeps zero draws them."
    # The table keeps the real number.
    assert "0" in ev.page.inner_text("#result-table")
    assert ev.errors == []


def test_asinh_draws_zero_and_spaces_like_a_log(new_page, base_url):
    ev = _drawn(new_page, base_url, "asinh")
    page = ev.page
    seen = page.evaluate("""() => { const y = Chart.getChart('chart').scales.y;
      return {type: y.type, ticks: y.ticks.map((t) => t.label.replaceAll(',', '')), p0: y.getPixelForValue(0), p10: y.getPixelForValue(10),
              p100: y.getPixelForValue(100), p1000: y.getPixelForValue(1000), data: Chart.getChart('chart').data.datasets[0].data}; }""")
    assert seen["type"] == "asinh"
    assert seen["ticks"][0] == "0" and "1000" in seen["ticks"] and "3000" in seen["ticks"], seen["ticks"]
    # Log-like: 10 to 100 and 100 to 1000 are near-equal steps, unlike a linear axis.
    a, b = seen["p10"] - seen["p100"], seen["p100"] - seen["p1000"]
    assert abs(a - b) < 0.1 * b, seen
    assert seen["data"] == VALUES
    assert page.is_hidden("#scale-note")
    assert ev.errors == []


def test_a_chart_without_a_scale_is_linear(new_page, base_url):
    ev = _open(new_page, base_url, run=_answer())
    ev.run_query()
    assert ev.page.input_value("#chart_y_scale") == "linear"
    assert ev.page.evaluate("() => Chart.getChart('chart').scales.y.type") == "linear"
    assert ev.errors == []
