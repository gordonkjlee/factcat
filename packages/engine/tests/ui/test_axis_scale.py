"""The Events chart's y scale: linear, log10, or asinh (a log that keeps zero).

/api/run is answered by hand with values that span orders of magnitude and a 0.

Mutations that must fail:
- draw a 0 on the log scale instead of leaving it out -> test_log10_leaves_out_a_zero_and_says_so
- label every log tick, not only the powers of ten -> test_log10_names_the_powers_of_ten
- place asinh values linearly -> test_asinh_draws_zero_and_spaces_like_a_log
- alternate grid lines by index on a log scale -> test_the_powers_of_ten_are_the_major_grid_on_log10
- hide asinh's labelled 3s lines -> test_every_labelled_asinh_line_is_drawn_and_minor_adds_guides
- let the empty Linear description keep its margins -> test_the_scale_row_keeps_the_menu_spacing_on_every_choice
- leave scale-note out of the PNG footnotes -> test_log10_leaves_out_a_zero_and_says_so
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
    assert ev.page.inner_text("#scale-note") == (
        "1 day at 0 or below is left out, because a log scale has no place for it. "
        "To show it, choose Scale \u201cLog, keeps zero\u201d under Format.")
    # The PNG export draws the same line.
    assert any(n.startswith("1 day at 0 or below") for n in ev.page.evaluate("() => exportFootnotes()"))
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


TOOLTIP = """() => { const c = Chart.getChart('chart'); return c.data.datasets[0].data.map((v, i) =>
  v == null ? null : c.options.plugins.tooltip.callbacks.label({dataset: c.data.datasets[0], parsed: {y: v}, raw: v,
    dataIndex: i, datasetIndex: 0, chart: c})); }"""


@pytest.mark.parametrize("scale", ["log10", "asinh"])
def test_the_tooltip_shows_the_real_value(new_page, base_url, scale):
    ev = _drawn(new_page, base_url, scale)
    tips = [t for t in ev.page.evaluate(TOOLTIP) if t is not None]
    assert any("1,200" in t or "1200" in t for t in tips), tips
    assert ev.errors == []


GRID = """() => { const ch = Chart.getChart('chart'); const y = ch.scales.y; const c = ch.config.options.scales.y.grid.color;
  return y.ticks.map((t, i) => [t.value, c({tick: t, index: i, scale: y})]); }"""


def test_every_labelled_asinh_line_is_drawn_and_minor_adds_guides(new_page, base_url):
    """Mutations: draw only the powers of ten on asinh, or add no guides under minor -> red."""
    seen = {}
    for grid in ("major", "minor"):
        ev = _open(new_page, base_url, mapping={**MAPPING, "chart_y_scale": "asinh", "chart_grid": grid}, run=_answer())
        ev.run_query()
        lines = ev.page.evaluate(GRID_LABELLED)
        named = [c for _, label, c in lines if label]
        guides = [c for _, label, c in lines if not label]
        assert named and len(set(named)) == 1 and "transparent" not in named, (grid, lines)
        seen[grid] = (len(lines), set(guides), named[0])
        new_page.close_all()
    assert seen["major"][1] == set(), seen
    assert seen["minor"][0] > seen["major"][0] and seen["minor"][1] and seen["minor"][2] not in seen["minor"][1], seen


GRID_LABELLED = """() => { const ch = Chart.getChart('chart'); const y = ch.scales.y; const c = ch.config.options.scales.y.grid.color;
  return y.ticks.map((t, i) => [t.value, t.label, c({tick: t, index: i, scale: y})]); }"""


def test_the_powers_of_ten_are_the_major_grid_on_log10(new_page, base_url):
    scale = "log10"
    for grid in ("major", "minor"):
        ev = _open(new_page, base_url, mapping={**MAPPING, "chart_y_scale": scale, "chart_grid": grid}, run=_answer())
        ev.run_query()
        lines = ev.page.evaluate(GRID)
        named = {round(v, 6) for v, _ in lines if v == 0 or abs(__import__("math").log10(abs(v)) % 1) < 1e-9}
        line_colour = {c for v, c in lines if round(v, 6) in named}
        other_colour = {c for v, c in lines if round(v, 6) not in named}
        assert len(line_colour) == 1, (scale, grid, lines)
        if grid == "major":
            assert other_colour <= {"transparent"}, (scale, grid, lines)
        else:
            assert other_colour and "transparent" not in other_colour and not (other_colour & line_colour), (scale, grid, lines)
        new_page.close_all()


def test_asinh_gives_values_below_one_their_own_lines(new_page, base_url):
    small = {**_answer(), "rows": [{"bucket": d, "value": v, "incomplete": False}
                                   for d, v in zip(DAYS, [0.02, 0.05, 0.08, 0.04, 0.06, 0.03, 0.07, 0.05])]}
    ev = _open(new_page, base_url, mapping={**MAPPING, "chart_y_scale": "asinh"}, run=small)
    ev.run_query()
    top = ev.page.evaluate("() => Chart.getChart('chart').scales.y.max")
    assert top <= 0.1, top
    lines = ev.page.evaluate("() => Chart.getChart('chart').scales.y.ticks.map((t) => t.value)")
    assert [v for v in lines if 0 < v < 1] == [0.01, 0.03, 0.1], lines
    assert ev.errors == []


def test_the_scale_line_in_the_menu_follows_the_choice(new_page, base_url):
    ev = _open(new_page, base_url, run=_answer())
    page = ev.page
    page.click("#format-pop > summary")
    assert page.inner_text("#desc-scale").strip() == ""
    page.select_option("#chart_y_scale", "asinh")
    assert "0 and negative values still have a place" in page.inner_text("#desc-scale")
    page.select_option("#chart_y_scale", "log10")
    assert page.inner_text("#desc-scale").startswith("Each labelled line is ten times")
    assert ev.errors == []


def test_an_empty_run_takes_the_log_note_down(new_page, base_url):
    ev = _drawn(new_page, base_url, "log10")
    assert ev.page.is_visible("#scale-note")
    ev.run = {**_answer(), "rows": []}
    ev.run_query()
    assert ev.page.is_hidden("#scale-note")


def test_asinh_on_counts_draws_no_line_below_one(new_page, base_url):
    """Mutation: let whole-number data take the fractional lines -> red.

    Counts that peak near 100 are where a 0.3 line would otherwise stand clear of 0.
    """
    counts = {**_answer(), "rows": [{"bucket": d, "value": v, "incomplete": False}
                                    for d, v in zip(DAYS, [3, 0, 40, 90, 7, 9, 60, 15])]}
    ev = _open(new_page, base_url, mapping={**MAPPING, "chart_y_scale": "asinh"}, run=counts)
    ev.run_query()
    lines = ev.page.evaluate("() => Chart.getChart('chart').scales.y.ticks.map((t) => t.value)")
    assert not [v for v in lines if 0 < abs(v) < 1], lines


MENU_GAP = """() => { const r = (el) => el.getBoundingClientRect();
  const s = document.getElementById('chart_y_scale').closest('label'); const n = document.getElementById('chart_labels').closest('label');
  const v = document.getElementById('chart_value_format').closest('label'); const a = document.getElementById('chart_axis_format').closest('label');
  return {scale_to_labels: r(n).top - r(s).bottom, axis_to_values: r(v).top - r(a).bottom}; }"""


def test_the_scale_row_keeps_the_menu_spacing_on_every_choice(new_page, base_url):
    ev = _open(new_page, base_url, run=_answer())
    page = ev.page
    page.click("#format-pop > summary")
    gaps = {}
    for scale in ("linear", "log10", "asinh"):
        page.select_option("#chart_y_scale", scale)
        gaps[scale] = page.evaluate(MENU_GAP)
    # Linear has no description: Scale sits the same row gap above Data labels as Axis above Values.
    assert abs(gaps["linear"]["scale_to_labels"] - gaps["linear"]["axis_to_values"]) < 0.5, gaps
    assert gaps["log10"]["scale_to_labels"] > gaps["linear"]["scale_to_labels"], gaps
    assert ev.errors == []
