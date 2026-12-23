"""Breakdown help, description lines, the chart subtitle, series names and the
exported picture on Events, in a real browser.

The run goes through the app's own /api/run over a fake warehouse (the module
is patched in this process), so the subtitle and the series names on screen are
the server's. Nothing reaches a real warehouse.

Mutations that must fail:
- hover opens a tip, or opening one leaves another open (``closeInfoTips``) ->
  test_a_tip_opens_on_click_and_keyboard_one_at_a_time
- Esc closes without giving focus back -> same test
- a description line not rewritten on change (``setDesc`` dropped from
  ``syncValueControls`` or ``syncExplainLines``) -> test_the_lines_follow_the_choice
- the subtitle not set from the run (``setChartSubtitle`` dropped) ->
  test_the_subtitle_says_what_the_run_counted
- two series on one event named by the event only -> test_two_series_on_one_event_get_their_own_names
- the export draws the canvas only -> test_the_exported_picture_carries_title_subtitle_and_footnotes
- the section tip ahead of the first row without its owner rule ->
  test_the_each_series_row_sits_flush_under_the_section_head
- the tip's Esc acting outside its block -> test_esc_in_another_menu_keeps_its_focus
- no fold, or no refit on width change -> test_a_long_subtitle_folds_to_two_lines_and_refits
- one tip id shared by every card -> test_per_series_tips_are_per_card_and_ever_hides_if_missing
- display names ignored (``seriesDisplay`` returns the label) ->
  test_series_names_follow_the_users_wording_and_the_sql_does_not
"""

from __future__ import annotations

import json
import os
import struct
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from factcat_app.filters import explain_copy

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

COPY = explain_copy("plain")
DAYS = [(date.today() - timedelta(days=6 - i)).isoformat() for i in range(7)]
BASE = {
    "kind": "bigquery", "project": "proj-a", "location": "EU", "table": "proj-a.analytics.events",
    "entity": "account_id", "event_time": "occurred_at", "event_column": "event_name",
    "entity_label": "account", "entity_label_plural": "accounts",
    "event_names": ["page_view", "plan_changed"],
    "event_name_cache": {"names": ["page_view", "plan_changed"]},
    "grain": "day", "range_mode": "last", "range_n": 7, "range_unit": "day", "include_current": True,
    "exact": True, "top_n": 2, "include_other": True, "chart_type": "line",
    "pane_volume_open": False, "pane_table_open": False, "pane_sql_open": False, "pane_chart_open": True,
    "managed_mode": "off",
    "catalog_lists": {"_columns": {"scope": "", "items": ["country", "platform", "plan"]}},
}
IOS = {"column": "platform", "op": "is", "value": "iOS"}
ANDROID = {"column": "platform", "op": "is", "value": "Android"}
BROKEN_DOWN = {
    **BASE,
    "series": [{"event": "page_view", "measure": "uniques", "filters": [IOS]}],
    "breakdown_column": "country",
    "breakdowns": [{"breakdown_column": "country", "value_at": "range_start", "if_missing": "fill",
                    "fill_from_event": "plan_changed"}],
}
TWO = {
    **BASE,
    "series": [{"event": "page_view", "measure": "uniques", "filters": [IOS]},
               {"event": "page_view", "measure": "uniques", "filters": [ANDROID]}],
    "breakdown_column": "", "breakdowns": [],
}


class FakeWarehouse:
    """Rows shaped like the SQL asked: one line per arm's series literal, or per country."""

    def __init__(self, kind):
        self.dialect = kind

    def run(self, sql, dry_run=False, **kw):
        import re

        if dry_run:
            return SimpleNamespace(rows=[], bytes_processed=1, bytes_billed=0, job_id=None)
        labels = [m.replace("''", "'") for m in re.findall(r"'((?:[^']|'')*)' AS series", sql)]
        groups = ["GB", "US", None] + (["(other)"] if "'(other)'" in sql else [])
        rows = []
        for i, day in enumerate(DAYS):
            if labels:
                rows += [{"bucket": day, "series": lab, "value": 10 + i + 5 * k} for k, lab in enumerate(labels)]
            else:
                rows += [{"bucket": day, "country": g, "value": 10 + i + 3 * k} for k, g in enumerate(groups)]
        return SimpleNamespace(rows=rows, bytes_processed=1, bytes_billed=1, job_id=None)


@pytest.fixture()
def events(new_page, base_url, monkeypatch):
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: FakeWarehouse(kind))

    def json_route(body):
        return lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    def open_page(mapping, prefs=None):
        Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(mapping), encoding="utf-8")
        Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps(prefs or {"vocab": "plain"}), encoding="utf-8")
        page = new_page(viewport={"width": 1440, "height": 1000})
        page.errors = []
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.route("**/api/estimate", json_route({"ok": True, "bytes": None, "cap": None, "over_cap": False,
                                                  "supported": False}))
        page.route("**/api/save", json_route({"ok": True}))
        page.route("**/api/event_values", json_route({"ok": True, "values": ["page_view", "plan_changed"]}))
        page.route("**/api/columns", json_route({"ok": True, "columns": []}))
        page.goto(base_url + "/events")
        page.wait_for_load_state("load")
        page.wait_for_timeout(300)
        return page

    yield open_page


def _run(page):
    page.click("#run")
    page.wait_for_function("() => !runInFlight && document.getElementById('run').textContent === 'Run'")
    page.wait_for_timeout(200)


def _line(key, **words):
    text = COPY[key].replace("`", "")
    for name, value in {"entity": "account", "an_entity": "an account", "An_entity": "An account", **words}.items():
        text = text.replace("{" + name + "}", str(value))
    return text


TIP_STATE = """() => [...document.querySelectorAll('.info-tip-btn')].filter((b) => b.offsetParent)
  .map((b) => ({id: b.getAttribute('aria-controls'), open: b.getAttribute('aria-expanded') === 'true',
    shown: !document.getElementById(b.getAttribute('aria-controls')).hidden}))"""


def test_a_tip_opens_on_click_and_keyboard_one_at_a_time(events):
    page = events(BROKEN_DOWN)
    section = page.locator('[aria-controls="tip-bd-section"]')
    value_at = page.locator("#breakdown-chart .bd-value-pair").nth(0).locator(".info-tip-btn")
    value_tip = page.locator("#breakdown-chart .bd-value-pair").nth(0).locator(".info-tip")
    section.hover()
    page.wait_for_timeout(150)
    assert not any(s["open"] or s["shown"] for s in page.evaluate(TIP_STATE)), "hover opened a tip"
    section.click()
    assert page.locator("#tip-bd-section").is_visible()
    assert page.inner_text("#tip-bd-section").startswith(COPY["tip_section"][0])
    value_at.click()
    state = page.evaluate(TIP_STATE)
    assert [s["id"] for s in state if s["open"]] == [value_at.get_attribute("aria-controls")]
    assert [s["id"] for s in state if s["shown"]] == [value_at.get_attribute("aria-controls")]
    # The tip opens in flow, directly under the control it explains.
    assert value_tip.is_visible()
    assert "This picks which of an account's values decides its group." in value_tip.inner_text()
    # Focus moves on (to the select); Esc closes the tip and brings focus back.
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.tagName") == "SELECT"
    page.keyboard.press("Escape")
    assert not value_tip.is_visible()
    assert value_at.get_attribute("aria-expanded") == "false"
    assert page.evaluate("document.activeElement === document.querySelector('#breakdown-chart .bd-value-pair .info-tip-btn')")
    # Keyboard: Enter opens, Space closes, without a pointer.
    other = page.locator('[aria-controls="tip-bd-other"]')
    other.focus()
    page.keyboard.press("Enter")
    assert page.locator("#tip-bd-other").is_visible()
    assert other.get_attribute("aria-expanded") == "true"
    page.keyboard.press("Space")
    assert not page.locator("#tip-bd-other").is_visible()
    # A second click closes the tip it opened.
    section.click()
    section.click()
    assert not page.locator("#tip-bd-section").is_visible()
    assert page.errors == []


def test_the_lines_follow_the_choice(events):
    page = events(BROKEN_DOWN)
    pair = page.locator("#breakdown-chart .bd-value-pair")
    desc_at = pair.nth(0).locator(".bd-desc-at")
    desc_missing = pair.nth(1).locator(".bd-desc-missing")
    desc_fill = page.locator("#breakdown-chart .bd-desc-fill")
    assert desc_at.inner_text() == _line("desc_at_range_start")
    assert desc_missing.inner_text() == _line("desc_missing_fill")
    assert desc_fill.inner_text() == _line("desc_fill_named", event="plan_changed")
    pair.nth(0).locator("select").select_option("latest_record")
    assert desc_at.inner_text() == _line("desc_at_latest_record")
    pair.nth(0).locator("select").select_option("event")
    assert desc_at.inner_text() == _line("desc_at_event")
    pair.nth(1).locator("select").select_option("null")
    assert desc_missing.inner_text() == _line("desc_missing_null")
    pair.nth(1).locator("select").select_option("fill")
    page.locator("#breakdown-chart .bd-fill-event").select_option("__charted__")
    assert desc_fill.inner_text() == _line("desc_fill_charted")
    page.locator("#breakdown-chart .bd-fill-event").select_option("")
    assert desc_fill.inner_text() == _line("desc_fill_any")
    # No option carries a native title: the line and the (i) are the explanation.
    assert page.evaluate("document.querySelectorAll('.bd-value-controls option[title]').length") == 0
    assert page.inner_text("#desc-top") == _line("desc_top", n=2)
    page.fill("#top_n", "5")
    assert page.inner_text("#desc-top") == _line("desc_top", n=5)
    page.click("#include_other")
    assert page.inner_text("#desc-top") == _line("desc_top_no_other", n=5)
    assert page.inner_text("#desc-each") == _line("desc_each_off")
    page.click("#breakdown_by_series")
    assert page.inner_text("#desc-each") == _line("desc_each_on")
    assert page.errors == []


def test_the_lines_and_labels_speak_sql(events):
    page = events(BROKEN_DOWN, {"vocab": "sql"})
    sql = explain_copy("sql")
    pair = page.locator("#breakdown-chart .bd-value-pair")
    assert pair.nth(0).locator("label").inner_text() == "value as of"
    assert page.locator("#breakdown-chart .bd-fill-wrap label").first.inner_text() == "take value from"
    assert page.locator('label[for="breakdown_by_series"]').inner_text() == "GROUP BY per series"
    assert pair.nth(1).locator(".bd-desc-missing").inner_text() == sql["desc_missing_fill"].replace(
        "`", "").replace("{entity}", "account")
    assert pair.nth(1).locator(".bd-desc-missing code.fc-sql").inner_text() == "NULL"


def test_the_subtitle_says_what_the_run_counted(events):
    page = events(BROKEN_DOWN)
    assert page.locator("#chart-subtitle").is_hidden()
    _run(page)
    sub = page.locator("#chart-subtitle")
    assert sub.is_visible()
    assert sub.inner_text() == (
        "platform is iOS · Top 2 country values; the rest in (other)"
        " · country as of range start, filled from plan_changed"
    )
    # Show (other) off: the rest is dropped unseen, so the subtitle names the Top N only.
    page.click("#include_other")
    assert "the rest in (other)" in sub.inner_text(), "the subtitle followed an unsaved edit"
    _run(page)
    assert sub.inner_text().startswith("platform is iOS · Top 2 country values · country as of")
    assert page.errors == []


def test_no_subtitle_when_nothing_applies(events):
    page = events({**BASE, "series": [{"event": "page_view", "measure": "uniques", "filters": []}],
                   "breakdown_column": "", "breakdowns": []})
    _run(page)
    assert page.locator("#chart").is_visible()
    assert page.locator("#chart-subtitle").is_hidden()
    assert page.locator("#chart-footnote").is_hidden()


def test_the_subtitle_speaks_sql_and_the_footnote_names_approximate_uniques(events):
    page = events({**BROKEN_DOWN, "exact": False}, {"vocab": "sql"})
    _run(page)
    assert page.locator("#chart-subtitle code.fc-sql").first.inner_text() == "WHERE platform = 'iOS'"
    assert page.inner_text("#chart-footnote") == COPY["foot_approx"]


def test_two_series_on_one_event_get_their_own_names(events):
    page = events(TWO)
    _run(page)
    legend = page.evaluate("() => chart.legend.legendItems.map((i) => i.text)")
    assert legend == ["page_view · platform is iOS", "page_view · platform is Android"]
    assert page.locator("#chart-subtitle").is_hidden()


def test_series_names_follow_the_users_wording_and_the_sql_does_not(events):
    page = events({**TWO, "pane_table_open": True}, {"vocab": "sql", "sql_case": "lower"})
    _run(page)
    legend = page.evaluate("() => chart.legend.legendItems.map((i) => i.text)")
    assert legend == ["page_view · platform = 'iOS'", "page_view · platform = 'Android'"]
    cells = page.evaluate("() => tableRows.slice(0, 2).map((r) => r.seriesCell)")
    assert set(cells) <= set(legend) and cells
    # The rows still carry the plain label the SQL emitted.
    assert page.evaluate("() => seriesOrder") == ["page_view · platform is iOS", "page_view · platform is Android"]


def test_the_each_series_row_sits_flush_under_the_section_head(events):
    page = events(BROKEN_DOWN)
    gap = page.evaluate("""() => {
      const body = document.querySelector("#breakdown-band .cfg-section-body").getBoundingClientRect();
      const row = document.querySelector("#breakdown-band .cfg-section-body > .row");
      return {margin: getComputedStyle(row).marginTop, top: row.getBoundingClientRect().top - body.top};
    }""")
    assert gap["margin"] == "0px", gap


def test_esc_in_another_menu_keeps_its_focus(events):
    page = events(BROKEN_DOWN)
    tip_btn = page.locator("#breakdown-chart .bd-value-pair").nth(0).locator(".info-tip-btn")
    tip_btn.click()
    page.click("#compare_choice")
    assert page.locator("#compare-list").is_visible()
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.id") == "compare_choice"
    assert tip_btn.get_attribute("aria-expanded") == "true"
    # A field that does not handle Esc itself keeps its focus too.
    page.click("#chart-title")
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.id") == "chart-title"
    assert tip_btn.get_attribute("aria-expanded") == "true"
    assert page.errors == []


LONG = [{"column": c, "op": "is_any_of", "values": ["alpha_long_value", "beta_long_value", "gamma_long_value"]}
        for c in ("platform", "plan", "campaign_source", "region", "browser_family")]
FOLDING = {**BROKEN_DOWN, "series": [{"event": "page_view", "measure": "uniques", "filters": LONG}],
           "layout_config_px": 420}
SUB_STATE = """() => { const s = document.getElementById("chart-subtitle");
  return {lines: s.getBoundingClientRect().height / parseFloat(getComputedStyle(s).lineHeight),
          text: s.innerText}; }"""


def test_a_long_subtitle_folds_to_two_lines_and_refits(events):
    page = events(FOLDING)
    page.set_viewport_size({"width": 1300, "height": 1000})
    _run(page)
    narrow = page.evaluate(SUB_STATE)
    assert narrow["lines"] <= 2.05, narrow
    assert " more filter" in narrow["text"], narrow
    assert narrow["text"].startswith("platform is any of"), narrow
    folded = int(narrow["text"].split("+")[1].split(" ")[0])
    # Closed, the pane keeps what it had; reopened wider, the fold is measured again.
    page.click('.pane-toggle[data-pane="chart"]')
    page.set_viewport_size({"width": 1900, "height": 1000})
    page.click('.pane-toggle[data-pane="chart"]')
    page.wait_for_timeout(300)
    wide = page.evaluate(SUB_STATE)
    assert wide["lines"] <= 2.05, wide
    assert (int(wide["text"].split("+")[1].split(" ")[0]) if "+" in wide["text"] else 0) < folded, wide
    # A plain window resize refits too.
    page.set_viewport_size({"width": 1300, "height": 1000})
    page.wait_for_timeout(300)
    again = page.evaluate(SUB_STATE)
    assert again["lines"] <= 2.05 and " more filter" in again["text"], again
    # The export folds the same way: two subtitle lines at most, the fold named.
    page.evaluate("""() => {
      window.drawn = [];
      const fill = CanvasRenderingContext2D.prototype.fillText;
      CanvasRenderingContext2D.prototype.fillText = function (text, x, y) {
        if (this.canvas !== chart.canvas) window.drawn.push({text: String(text), font: this.font});
        return fill.apply(this, arguments);
      };
      chartExportCanvas(1, false);
      CanvasRenderingContext2D.prototype.fillText = fill;
    }""")
    sub = [d["text"] for d in page.evaluate("window.drawn") if d["font"].startswith("12px")]
    assert 1 <= len(sub) <= 2 and " more filter" in " ".join(sub), sub
    assert page.errors == []


PER_SERIES = {
    **BASE, "breakdown_by_series": True, "breakdown_column": "", "breakdowns": [],
    "series": [
        {"event": "page_view", "measure": "uniques", "filters": [],
         "breakdowns": [{"breakdown_column": "country", "value_at": "range_start"}]},
        {"event": "plan_changed", "measure": "uniques", "filters": [],
         "breakdowns": [{"breakdown_column": "plan", "value_at": "range_start"}]},
    ],
}


def test_per_series_tips_are_per_card_and_ever_hides_if_missing(events):
    page = events(PER_SERIES)
    cards = page.locator("#event-cards > .event-series")
    one, two = (cards.nth(i).locator(".bd-value-controls").first for i in (0, 1))
    two.locator(".bd-value-pair .info-tip-btn").first.click()
    assert two.locator(".info-tip").first.is_visible()
    assert one.locator(".bd-value-pair .info-tip-btn").first.get_attribute("aria-expanded") == "false"
    assert one.locator(".info-tip").first.is_hidden()
    ids = page.evaluate("() => [...document.querySelectorAll('.info-tip')].map((t) => t.id)")
    assert len(ids) == len(set(ids)), ids
    # An ever anchor has no If missing: its line and (i) go with the pair.
    one.locator(".bd-value-at").select_option("first_record")
    missing = one.locator(".bd-value-pair").nth(1)
    assert missing.is_hidden()
    assert missing.locator(".bd-desc-missing").is_hidden()
    assert missing.locator(".info-tip-btn").is_hidden()
    assert one.locator(".bd-desc-at").inner_text() == _line("desc_at_first_record")
    assert page.errors == []


def _png_size(path) -> tuple[int, int]:
    head = Path(path).read_bytes()[:24]
    return struct.unpack(">II", head[16:24])


def test_the_exported_picture_carries_title_subtitle_and_footnotes(events, tmp_path):
    page = events({**BROKEN_DOWN, "exact": False})
    _run(page)
    page.evaluate("""() => {
      window.drawn = [];
      const fill = CanvasRenderingContext2D.prototype.fillText;
      CanvasRenderingContext2D.prototype.fillText = function (text, ...rest) {
        if (this.canvas !== chart.canvas) window.drawn.push(String(text));
        return fill.call(this, text, ...rest);
      };
    }""")
    page.click("#chart-export > summary")
    with page.expect_download() as got:
        page.click('[data-chart-export="png2x"]')
    path = tmp_path / "chart.png"
    got.value.save_as(path)
    width, height = _png_size(path)
    canvas = page.evaluate("() => [chart.canvas.clientWidth, chart.canvas.clientHeight]")
    assert width == canvas[0] * 2
    assert height > canvas[1] * 2 + 60, (height, canvas)
    drawn = " ".join(page.evaluate("window.drawn"))
    assert page.input_value("#chart-title") in drawn
    assert "platform is iOS" in drawn and "country as of range start" in drawn
    assert COPY["foot_approx"] in drawn
    # The partial last period, which on screen only its tooltip explains.
    today = page.evaluate(f"shortDay('{DAYS[-1]}')")
    assert COPY["foot_partial"].replace("{period}", "day").replace("{at}", today) in drawn
    # The transparent variant still paints no background.
    corners = page.evaluate("""() => [false, true].map((t) => {
      const c = chartExportCanvas(2, t);
      return c.getContext("2d").getImageData(1, 1, 1, 1).data[3];
    })""")
    assert corners == [255, 0]
    assert page.errors == []
