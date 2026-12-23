"""The Events chart's legend: show, position and order, chosen in the format menu.

/api/run is answered by hand with lines that arrive in no useful order, so what is
asserted is the page: the legend, the drawing order and the table follow the chosen
order, each card's lines stay together, "(other)" closes its card, and no colour moves.

Mutations that must fail:
- drop the "(other)"-last pin in orderedNames -> test_each_order_sorts_the_legend_the_lines_and_the_table
- rank lines across cards (drop the card key) -> test_each_cards_lines_stay_together
- colour by place in the chosen order -> test_each_order_sorts_the_legend_the_lines_and_the_table
- ignore Position -> test_right_puts_the_legend_beside_the_plot
- stop cutting long names -> test_a_long_name_is_cut_and_shown_whole_on_hover
- hide Order with the legend -> test_order_stays_under_hide_and_still_orders_the_table

test_the_right_legend_keeps_its_cap_when_the_chart_is_resized checks an outcome Chart.js's layout
provides (side boxes share half the width); no code of ours owns it, so it has no mutation.
"""

from __future__ import annotations

import pytest

from .test_volume_pane import DAYS, MAPPING, _open

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

# Totals: business 303, (other) 300, team 180, (null) 150, free 30. Arrival is none of the orders.
PLANS = {"team": 60, "(other)": 100, "free": 10, None: 50, "business": 100}
DAYS3 = DAYS[-3:]


def _rows(plans=PLANS, days=DAYS3, series=None):
    rows = []
    for i, d in enumerate(days):
        for plan, v in plans.items():
            head = {"series": series} if series else {}
            rows.append({"bucket": d, "value": v + (i if plan == "business" else 0), "incomplete": False, **head, "plan": plan})
    return rows


def _answer(rows, order=()):
    return {"ok": True, "sql": "SELECT 1", "rows": rows, "series_order": list(order), "truncated": False, "limit": 1000}


def _drawn(new_page, base_url, rows=None, order=(), **mapping):
    ev = _open(new_page, base_url, mapping={**MAPPING, **mapping}, run=_answer(rows or _rows(), order))
    ev.run_query()
    return ev


def _choose(page, select, value):
    if page.is_hidden("#format-pop .format-body"):
        page.click("#format-pop > summary")
    page.select_option(select, value)
    page.wait_for_timeout(150)


SEEN = """() => { const c = Chart.getChart('chart');
  return {legend: c.legend.legendItems.map((i) => i.text),
          lines: c.data.datasets.map((d) => d.label),
          colours: Object.fromEntries(c.data.datasets.map((d) => [d.label, d.borderColor])),
          table: [...document.querySelectorAll('#rows tr')].slice(0, 5).map((tr) => tr.children[1].textContent)}; }"""


def test_each_order_sorts_the_legend_the_lines_and_the_table(new_page, base_url):
    ev = _drawn(new_page, base_url)
    page = ev.page
    first = page.evaluate(SEEN)
    assert first["legend"] == ["business", "team", "(null)", "free", "(other)"], first
    expected = {
        "largest": ["business", "team", "(null)", "free", "(other)"],
        "smallest": ["free", "(null)", "team", "business", "(other)"],
        "az": ["(null)", "business", "free", "team", "(other)"],
        "za": ["team", "free", "business", "(null)", "(other)"],
    }
    for order in ("smallest", "az", "za", "largest"):
        _choose(page, "#chart_legend_order", order)
        seen = page.evaluate(SEEN)
        assert seen["legend"] == expected[order], (order, seen)
        assert seen["lines"] == expected[order], (order, seen)
        assert seen["table"] == expected[order], (order, seen)
        assert seen["colours"] == first["colours"], (order, seen)
    assert first["colours"]["(other)"].upper() == "#8A8178"
    assert ev.errors == []


def test_each_cards_lines_stay_together(new_page, base_url):
    small = {"free": 5, "team": 70}
    rows = _rows(small, series="Signed up") + _rows({"free": 90, "team": 1}, series="Paid")
    ev = _drawn(new_page, base_url, rows=rows, order=("Signed up", "Paid"))
    page = ev.page
    assert page.evaluate(SEEN)["legend"] == ["Signed up · team", "Signed up · free", "Paid · free", "Paid · team"]
    _choose(page, "#chart_legend_order", "za")
    assert page.evaluate(SEEN)["legend"] == ["Signed up · team", "Signed up · free", "Paid · team", "Paid · free"]
    assert ev.errors == []


def test_right_puts_the_legend_beside_the_plot(new_page, base_url):
    ev = _drawn(new_page, base_url)
    page = ev.page
    box = "() => { const c = Chart.getChart('chart'); const l = c.legend; return {left: l.left, top: l.top, width: l.width, bottom: l.bottom, plotRight: c.chartArea.right, plotTop: c.chartArea.top, plotBottom: c.chartArea.bottom, canvas: c.width}; }"
    top = page.evaluate(box)
    assert top["bottom"] <= top["plotTop"], top
    _choose(page, "#chart_legend_position", "right")
    right = page.evaluate(box)
    assert right["left"] >= right["plotRight"], right
    assert right["width"] <= right["canvas"] / 4 + 1, right
    assert right["top"] <= right["plotTop"] + 1, right
    _choose(page, "#chart_legend_position", "bottom")
    bottom = page.evaluate(box)
    assert bottom["top"] >= bottom["plotBottom"], bottom
    assert ev.errors == []


def test_the_png_draws_the_legend_where_the_chart_shows_it(new_page, base_url):
    ev = _drawn(new_page, base_url, chart_legend_position="right")
    page = ev.page
    # Every line's swatch is in the export, right of the plot, where only the legend is drawn.
    found = page.evaluate("""() => { const c = Chart.getChart('chart'); const off = chartExportCanvas(1, false);
      const g = off.getContext('2d'); const x0 = Math.ceil(c.chartArea.right) + 2;
      const px = g.getImageData(x0, 0, off.width - x0, off.height).data;
      const near = (hex) => { const n = parseInt(hex.slice(1), 16); const want = [n >> 16, (n >> 8) & 255, n & 255];
        for (let i = 0; i < px.length; i += 4) {
          if (Math.abs(px[i] - want[0]) < 10 && Math.abs(px[i + 1] - want[1]) < 10 && Math.abs(px[i + 2] - want[2]) < 10) return true;
        } return false; };
      return c.data.datasets.map((d) => [d.label, near(d.borderColor)]); }""")
    assert all(hit for _, hit in found), found
    assert ev.errors == []


def test_a_long_name_is_cut_and_shown_whole_on_hover(new_page, base_url):
    long = "enterprise-annual-prepaid-with-custom-sso-and-audit-log-v2"
    assert len(long) > 32
    ev = _drawn(new_page, base_url, rows=_rows({long: 40, "team": 10}))
    page = ev.page
    texts = page.evaluate("() => Chart.getChart('chart').legend.legendItems.map((i) => i.text)")
    assert texts[0] == long[:31] + "\u2026" and len(texts[0]) == 32, texts
    hit = page.evaluate("""() => { const c = Chart.getChart('chart'); const b = c.legend.legendHitBoxes[0];
      const r = c.canvas.getBoundingClientRect(); return {x: r.left + b.left + b.width / 2, y: r.top + b.top + b.height / 2}; }""")
    page.mouse.move(hit["x"], hit["y"])
    page.wait_for_timeout(100)
    assert page.get_attribute("#chart", "title") == long
    assert ev.errors == []


def test_hide_takes_the_legend_and_where_it_sits_away(new_page, base_url):
    ev = _drawn(new_page, base_url)
    page = ev.page
    page.click("#format-pop > summary")
    assert page.inner_text("#desc-legend") == "The legend shows when the chart has more than one line or compares an earlier period."
    assert page.inner_text("#desc-order") == "Lines with the biggest total come first."
    page.select_option("#chart_legend", "hide")
    page.wait_for_timeout(150)
    assert page.is_hidden("#legend-position-row") and page.is_visible("#legend-order-row")
    assert page.evaluate("() => Chart.getChart('chart').legend.options.display") is False
    page.select_option("#chart_legend", "show")
    page.wait_for_timeout(150)
    assert page.is_visible("#legend-position-row") and page.is_visible("#legend-order-row")
    assert ev.errors == []


def test_order_stays_under_hide_and_still_orders_the_table(new_page, base_url):
    ev = _drawn(new_page, base_url)
    page = ev.page
    _choose(page, "#chart_legend", "hide")
    assert page.is_visible("#legend-order-row")
    _choose(page, "#chart_legend_order", "za")
    assert page.inner_text("#desc-order") == ""
    seen = page.evaluate(SEEN)
    assert seen["table"] == ["team", "free", "business", "(null)", "(other)"], seen
    assert seen["lines"] == seen["table"], seen
    assert ev.errors == []


def test_the_right_legend_keeps_its_cap_when_the_chart_is_resized(new_page, base_url):
    long = {f"enterprise-plan-number-{i}-with-a-long-name": 10 + i for i in range(4)}
    ev = _drawn(new_page, base_url, rows=_rows(long), chart_legend_position="right")
    page = ev.page
    cap = "() => { const c = Chart.getChart('chart'); return [c.legend.width, c.width]; }"
    width, canvas = page.evaluate(cap)
    assert width <= canvas / 4 + 1, (width, canvas)
    page.set_viewport_size({"width": 900, "height": 1000})
    page.wait_for_timeout(500)
    width, narrow = page.evaluate(cap)
    assert narrow < canvas, (narrow, canvas)
    assert width <= narrow / 4 + 1, (width, narrow)
    assert ev.errors == []


def test_show_names_a_single_line(new_page, base_url):
    rows = [{"bucket": d, "value": 3, "incomplete": False} for d in DAYS3]
    auto = _drawn(new_page, base_url, rows=rows)
    assert auto.page.evaluate("() => Chart.getChart('chart').legend.options.display") is False
    shown = _drawn(new_page, base_url, rows=rows, chart_legend="show")
    assert shown.page.evaluate("() => Chart.getChart('chart').legend.options.display") is True
    assert shown.page.evaluate("() => Chart.getChart('chart').legend.legendItems.length") == 1
