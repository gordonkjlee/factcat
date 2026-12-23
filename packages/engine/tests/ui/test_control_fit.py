"""Controls keep to their panel and to one line; the chart's axis counts in whole numbers.

Names here are longer than the query panel: a select is as wide as its longest
option unless something caps it.

Mutations that must fail:
- no width cap on the query panel's controls -> test_a_long_name_stays_inside_the_query_panel
- an open list's names kept on one line -> test_an_open_list_of_long_names_wraps_inside_the_panel
- the filter column's field beside the operator -> test_the_filter_column_list_has_a_line_of_its_own
- a value pill wider than its box -> same test, at the narrowest panel
- no shared control height in the toolbar -> test_the_toolbar_controls_share_a_centre_line
- an even split of the axis for counts -> test_small_counts_get_whole_axis_ticks
- no live region round the date hint -> test_notes_that_appear_are_announced
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from .test_explain_controls import BASE, DAYS
from .test_report_layout import COLUMNS, MAPPING

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

LONG = "subscription_billing_account_identifier_from_source_system_v2"
EVENT = "checkout_subscription_payment_method_update_completed_successfully_v2"
FILTERS = [
    {"column": LONG, "type": "STRING", "op": "is_any_of", "value": ["GB", EVENT], "value_to": ""},
    {"column": LONG + "_at", "type": "TIMESTAMP", "op": "on_or_after", "value": "2026-01-01", "value_to": ""},
]
CARD = {"mode": "event", "event": EVENT, "filters": FILTERS, "sql": "", "label": ""}
WIDE = {
    **MAPPING,
    "columns": [*COLUMNS, {"name": LONG, "type": "STRING"}, {"name": LONG + "_at", "type": "TIMESTAMP"}],
    "event_names": [EVENT, "invoice_paid"],
    "series": [{"event": EVENT, "measure": "total", "filters": FILTERS}],
    "breakdown_column": LONG, "breakdowns": [{"breakdown_column": LONG}],
    "funnel_steps": [CARD, CARD], "retention_start": {**CARD, "entry_time": ""}, "retention_return": CARD,
}
PANEL = """() => {
  const panel = document.querySelector('.filters');
  const edge = panel.getBoundingClientRect().left + panel.clientWidth - parseFloat(getComputedStyle(panel).paddingRight);
  const seen = [...panel.querySelectorAll('select, input, .filter-pills, .filter-pill')].filter((el) => el.getBoundingClientRect().width);
  return {count: seen.length, long: seen.filter((el) => (el.value || '').startsWith('subscription_')).length,
    past: seen.filter((el) => el.getBoundingClientRect().right > edge + 0.5)
      .map((el) => (el.id || el.className) + ' ' + Math.round(el.getBoundingClientRect().right - edge))};
}"""
CENTRES = """() => {
  const centre = (el) => { const b = el.getBoundingClientRect(); return [el.id || el.className, Math.round(10 * (b.top + b.height / 2)) / 10]; };
  return [...document.querySelectorAll('.results-toolbar select, .results-toolbar input, .results-toolbar .seg, .results-toolbar #compare_choice')]
    .filter((el) => el.getBoundingClientRect().width && !el.closest('#run-row')).map(centre);
}"""


def _open(new_page, base_url, screen, mapping, width=1440):
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(mapping), encoding="utf-8")
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"vocab": "plain"}), encoding="utf-8")
    page = new_page(viewport={"width": width, "height": 1000})
    page.route("**/api/event_values", lambda r: r.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "values": mapping["event_names"]})))
    page.goto(f"{base_url}/{screen}")
    page.wait_for_load_state("load")
    page.wait_for_timeout(400)
    return page


@pytest.mark.parametrize("panel_px", [None, 256])
@pytest.mark.parametrize("screen", ["events", "funnel", "retention"])
def test_a_long_name_stays_inside_the_query_panel(new_page, base_url, screen, panel_px):
    page = _open(new_page, base_url, screen, WIDE)
    if panel_px:
        page.evaluate("(px) => document.getElementById('f').style.setProperty('--fc-config-col', px + 'px')", panel_px)
    if screen == "retention":
        # The date picker is offered behind a link; opened, it must fit too.
        page.click("#entry-time-open")
        assert page.is_visible("#entry-time + .fc-combo")
    found = page.evaluate(PANEL)
    assert found["count"] >= 6 and found["long"] >= 1
    assert found["past"] == []


def test_an_open_list_of_long_names_wraps_inside_the_panel(new_page, base_url):
    page = _open(new_page, base_url, "events", WIDE)
    page.evaluate("() => document.getElementById('f').style.setProperty('--fc-config-col', '256px')")
    page.click(".event-card .event-card-name + .fc-combo .fc-combo-input")
    got = page.evaluate("""() => {
      const panel = document.querySelector('.filters');
      const edge = panel.getBoundingClientRect().left + panel.clientWidth - parseFloat(getComputedStyle(panel).paddingRight);
      const pop = document.querySelector('.event-card .fc-combo-pop');
      const rows = [...pop.querySelectorAll('[role=option]')];
      const long = rows.find((li) => li.textContent.length >= 60);
      return {pop: pop.getBoundingClientRect().right - edge, wide: rows.filter((li) => li.scrollWidth > li.clientWidth).length,
              lines: long ? long.getBoundingClientRect().height / parseFloat(getComputedStyle(long).lineHeight) : 0};
    }""")
    assert len(EVENT) >= 60
    assert got["pop"] <= 0.5, got
    assert got["wide"] == 0, got
    assert got["lines"] >= 2, got


@pytest.mark.parametrize("panel_px", [None, 256])
def test_the_filter_column_list_has_a_line_of_its_own(new_page, base_url, panel_px):
    """Beside the operator the field was a third of the row, and a 60-character name took five lines."""
    page = _open(new_page, base_url, "events", WIDE)
    if panel_px:
        page.evaluate("(px) => document.getElementById('f').style.setProperty('--fc-config-col', px + 'px')", panel_px)
    page.click(".event-card .filter-line .filter-column + .fc-combo .fc-combo-input")
    got = page.evaluate("""() => {
      const line = document.querySelector('.event-card .filter-line');
      const combo = line.querySelector(':scope > .fc-combo');
      const list = combo.querySelector('[role=listbox]');
      const rows = [...list.querySelectorAll('[role=option]')];
      const long = rows.find((li) => li.textContent.startsWith('subscription_billing_account_identifier_from_source_system_v2 '));
      const lh = parseFloat(getComputedStyle(long).lineHeight);
      const avg = rows.reduce((s, li) => s + li.getBoundingClientRect().height, 0) / rows.length;
      return {share: combo.getBoundingClientRect().width / line.getBoundingClientRect().width,
              lines: Math.round((long.getBoundingClientRect().height - 9.6) / lh),
              visible: list.clientHeight / avg, wide: rows.filter((li) => li.scrollWidth > li.clientWidth).length};
    }""")
    assert got["share"] > 0.99, got
    # The name and its type are 69 characters: two or three lines at the default width (fonts differ by
    # platform), four at the floor. The readable-list guard is the rows still visible below.
    assert got["lines"] <= (4 if panel_px else 3), got
    assert got["visible"] >= 4.5, got
    assert got["wide"] == 0, got


@pytest.mark.parametrize("dates", ["preset", "custom"])
@pytest.mark.parametrize("screen", ["events", "funnel", "retention"])
def test_the_toolbar_controls_share_a_centre_line(new_page, base_url, screen, dates):
    # Wide enough for one row, so every control has the same line to sit on.
    page = _open(new_page, base_url, screen, {**MAPPING, "grain": "week"}, width=2400)
    if dates == "custom":
        page.select_option("#range_choice", "custom")
        page.select_option("#custom_kind", "absolute")
        page.fill("#start_date", "2026-11-11")
        page.fill("#end_date", "2026-11-29")
        page.focus("#start_date")
        page.keyboard.press("Escape")
        page.focus("#end_date")
        assert page.is_visible("#start_date")
        if screen == "events":
            assert page.inner_text("#custom-snap-hint").startswith("Snapped to weeks")
    centres = page.evaluate(CENTRES)
    assert len(centres) >= 3
    ys = [y for _, y in centres]
    assert max(ys) - min(ys) <= 1, centres


def _draw(page, values):
    rows = [{"bucket": d, "series": "", "value": v, "incomplete": False} for d, v in zip(DAYS, values)]
    return page.evaluate("""async (rows) => {
      tableRows = rows; drawChart();
      await new Promise((r) => setTimeout(r, 100));
      return chart.scales.y.ticks.map((t) => t.value);
    }""", rows)


def test_small_counts_get_whole_axis_ticks(new_page, base_url):
    page = _open(new_page, base_url, "events", BASE)
    for values in ([0] * 7, [0, 1, 2, 3, 1, 0, 2], [7, 6, 5, 4, 3, 2, 1]):
        ticks = _draw(page, values)
        assert len(ticks) >= 2 and all(float(t).is_integer() for t in ticks), (values, ticks)
    ticks = _draw(page, [0.2, 0.4, 0.6, 0.8, 0.5, 0.3, 0.1])
    assert any(not float(t).is_integer() for t in ticks), "an average keeps its fractions"


@pytest.mark.parametrize("screen", ["events", "funnel", "retention"])
def test_notes_that_appear_are_announced(new_page, base_url, screen):
    page = _open(new_page, base_url, screen, MAPPING)
    assert page.get_attribute("#error", "role") == "alert"
    # The region is there before the words are, or nothing is read out.
    assert page.evaluate("""() => { const hint = document.getElementById('custom-snap-hint');
      return hint.hidden && !!hint.parentElement.closest('[role=status]'); }""")
