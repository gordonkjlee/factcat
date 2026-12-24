"""The components gallery: every shared part, in its main states, light and dark.

One case per component in ``templates/components/`` (``@case``), each opening a
real page over the fakes the other ui tests already use. Pictures and a
manifest land in ``test-results/ui/gallery/``; ``index.html`` is written there
after the cases. Components that draw nothing are in ``gallery.TEXT_ONLY``.
``tests/test_gallery_coverage.py`` holds the two lists to the folder.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from . import gallery
from .gallery import OUT, THEMES
from .test_explain_controls import BROKEN_DOWN, FOLDING, events  # noqa: F401 - fixture
from .test_filter_row import CHIPS, _mapping as filter_mapping
from .test_filter_row import Screen as FilterScreen
from .test_report_layout import MAPPING as LAYOUT_MAPPING
from .test_report_layout import _Fake
from .test_volume_pane import MAPPING, _open, _volume_answer

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

CASES = {}


def case(name):
    def register(fn):
        CASES[name] = fn
        return fn
    return register


class Shots:
    """One component's pictures in one theme; states are listed once, in the order shot."""

    def __init__(self, name, theme, states):
        self.name, self.theme, self.states = name, theme, states

    def __call__(self, page, state, caption, *targets, pad=8, pad_top=None, max_height=760):
        """Picture the union of ``targets`` (CSS, first visible match each), ``pad`` px around it."""
        page.wait_for_timeout(150)
        box = page.evaluate("""([sels, pad]) => {
          const seen = sels.map((s) => [...document.querySelectorAll(s)].find((e) => e.getClientRects().length));
          if (seen.some((e) => !e)) return {missing: sels.filter((_, i) => !seen[i])};
          seen[0].scrollIntoView({block: "nearest"});
          const rs = seen.map((e) => e.getBoundingClientRect());
          const x = Math.max(0, Math.min(...rs.map((r) => r.left)) - pad);
          const y = Math.max(0, Math.min(...rs.map((r) => r.top)) - pad);
          return {x, y, width: Math.min(innerWidth, Math.max(...rs.map((r) => r.right)) + pad) - x,
                  height: Math.min(innerHeight, Math.max(...rs.map((r) => r.bottom)) + pad) - y};
        }""", [list(targets), pad])
        if pad_top is not None and "missing" not in box:
            box["y"] += pad - pad_top
            box["height"] -= pad - pad_top
        assert "missing" not in box, (self.name, state, box)
        box["height"] = min(box["height"], max_height)
        page.screenshot(path=str(OUT / gallery.picture(self.name, state, self.theme)), clip=box)
        if self.theme == THEMES[0]:
            self.states.append({"state": state, "caption": caption})


def _prefs(theme, **extra):
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"vocab": "plain", "theme": theme, **extra}),
                                                 encoding="utf-8")


def _still(new_page):
    """Pages with motion off, so a pose or a fade is the same picture every run."""
    return lambda **o: new_page(**{**o, "reduced_motion": "reduce"})


def _events_page(g, theme, mapping=None, **kw):
    g.new_page.close_all()
    _prefs(theme)
    ev = _open(_still(g.new_page), g.base_url, mapping or MAPPING, **kw)
    return ev


def _json(body):
    return lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(body))


def _hold(page, pattern):
    """Leave every request to ``pattern`` unanswered, so the page shows its in-flight state."""
    page.route(pattern, lambda route: None)


def _no_errors(errors):
    assert errors == [], errors


# --- pictures, in the README's order -----------------------------------------------


@case("mascot")
def _mascot(g, theme, shot):
    ev = _events_page(g, theme)
    for kind, caption in [("wait", "Waiting: nothing run yet"), ("running", "Running"),
                          ("empty", "Empty: the run returned no rows"), ("fail", "Failed")]:
        ev.page.evaluate("(k) => setChartEmpty(k)", kind)
        ev.page.wait_for_function("() => { const i = document.getElementById('waiting-cat');"
                                  " return i.complete && i.naturalWidth > 0; }")
        shot(ev.page, kind, caption, "#waiting-cat", "#empty-copy", pad=24)
    _no_errors(ev.errors)


@case("estimate-chip")
def _estimate_chip(g, theme, shot):
    ev = _events_page(g, theme)
    page = ev.page
    gb = 1024 ** 3
    answer = {}

    def estimate(route):
        if answer:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(answer))

    page.route("**/api/estimate", estimate)
    states = [
        ("estimating", "Estimating: the dry run has not answered", None),
        ("within-cap", "Within the cap", {"bytes": 1.2 * gb, "cap": 100 * gb, "over_cap": False}),
        ("warn", "A twentieth of the cap or more", {"bytes": 8 * gb, "cap": 100 * gb, "over_cap": False}),
        ("hot", "A quarter of the cap or more", {"bytes": 40 * gb, "cap": 100 * gb, "over_cap": False}),
        ("over-cap", "Over the limit: Run waits for Run over the limit",
         {"bytes": 150 * gb, "cap": 100 * gb, "over_cap": True}),
    ]
    for state, caption, body in states:
        answer.clear()
        if body:
            answer.update({"ok": True, "supported": True, **body})
        page.evaluate("() => { lastEstimateKey = ''; runEstimate(); }")
        if body:
            page.wait_for_function("() => !estimatePending")
        else:
            page.wait_for_function("() => document.getElementById('run-estimate').textContent === 'Estimating…'")
        shot(page, state, caption, "#run-row")
    _no_errors(ev.errors)


@case("filter-row")
def _filter_row(g, theme, shot):
    filters = [*CHIPS[:4], {"expr": "amount > 100 AND plan <> 'free'"}]
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(filter_mapping("funnel", filters)), encoding="utf-8")
    _prefs(theme)
    page = _still(g.new_page)(viewport={"width": 1440, "height": 1000})
    s = FilterScreen(page, "funnel")
    page.goto(f"{g.base_url}/funnel")
    page.wait_for_load_state("load")
    page.wait_for_timeout(300)
    row = f"{s.host} .filter-line"
    shot(page, "all", "Every kind on one card, with the add control under them",
         f"{s.host}")
    shot(page, "number", "A number column: operator for numbers, a number box",
         f"{row}:nth-child(1)", pad_top=2)
    shot(page, "date", "A date column: date part, operator, a date box", f"{row}:nth-child(2)", pad_top=2)
    s.row(1).locator(".filter-part").select_option("month")
    s.row(1).locator(".filter-month").fill("2026-05")
    page.evaluate("() => document.activeElement.blur()")
    shot(page, "date-part", "A date part (month) with its month picker", f"{row}:nth-child(2)", pad_top=2)
    shot(page, "pills", "A list operator: values as pills", f"{row}:nth-child(3)", pad_top=2)
    shot(page, "text", "A text column: operator, value, Case sensitive", f"{row}:nth-child(4)", pad_top=2)
    shot(page, "sql", "A SQL condition in place of a column", f"{row}:nth-child(5)", pad_top=2)
    _no_errors(s.errors)


@case("report-strip")
def _report_strip(g, theme, shot):
    ev = _events_page(g, theme)
    page = ev.page
    page.wait_for_timeout(900)
    strip = "#report-strip"
    shot(page, "not-saved", "Not saved yet: a name to type, Save", strip)
    page.fill("#report-name", "Weekly signups")
    page.click("#report-save")
    page.wait_for_function("() => document.getElementById('report-state').textContent.startsWith('Saved ')")
    shot(page, "saved", "Saved", strip)
    page.select_option("#chart_type", "bar")
    page.wait_for_function("() => document.getElementById('report-state').textContent.startsWith('Unsaved')")
    shot(page, "changed", "Unsaved changes", strip)
    page.click("#report-menu-btn")
    shot(page, "menu", "The actions menu", strip, "#report-menu")
    page.keyboard.press("Escape")
    _no_errors(ev.errors)
    page, errors = _funnel_page(g, theme)
    page.click("#report-save")
    page.wait_for_function("() => document.getElementById('report-state').textContent.startsWith('Saved ')")
    shot(page, "funnel-saved", "On Funnel: the same strip, named after the chart title", strip)
    _no_errors(errors)


def _funnel_page(g, theme):
    """Funnel over the fake warehouse, settled past the strip's first check."""
    g.new_page.close_all()
    g.monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _Fake(kind))
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(LAYOUT_MAPPING), encoding="utf-8")
    _prefs(theme)
    page = _still(g.new_page)(viewport={"width": 1440, "height": 1000})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{g.base_url}/funnel")
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(900)
    return page, errors


@case("chart-title")
def _chart_title(g, theme, shot):
    page, errors = _funnel_page(g, theme)
    head = ".pane-chart .pane-head"
    shot(page, "automatic", "Automatic: follows the form until it is typed over", head)
    page.click("#chart-title", click_count=3)
    page.keyboard.type("Trial to paid, web")
    page.evaluate("() => document.activeElement.blur()")
    shot(page, "typed", "Typed: kept through edits, and the name exports are saved under", head)
    page.hover("#reset-title")
    shot(page, "reset", "Reset title, under the pointer, gives the automatic one back", head)
    page.click("#reset-title")
    page.mouse.move(700, 900)
    assert page.input_value("#chart-title") == "Funnel signup_completed to invoice_paid"
    _no_errors(errors)


FLYOUT_OPACITY = "getComputedStyle(document.querySelector('.col-flyout')).opacity"


@case("query-panel")
def _query_panel(g, theme, shot):
    ev = _events_page(g, theme)
    page = ev.page
    shot(page, "open", "Open, with the divider that resizes it", ".filters", "#col-divider", max_height=520)
    page.hover("#config-toggle")
    page.wait_for_function(FLYOUT_OPACITY + " === '1'")
    shot(page, "flyout", "The handle's flyout: collapse, default width, wide", "#config-toggle", ".col-flyout",
         pad=16)
    page.mouse.move(1200, 900)
    page.click("#config-toggle")
    page.wait_for_selector(".filters", state="hidden")
    page.mouse.move(1200, 900)
    page.wait_for_function(FLYOUT_OPACITY + " === '0'")
    shot(page, "collapsed", "Collapsed to a tab on the rail's edge", "#config-toggle", pad=24)
    _no_errors(ev.errors)


@case("run-toolbar")
def _run_toolbar(g, theme, shot):
    ev = _events_page(g, theme)
    page = ev.page
    shot(page, "idle", "Ready: fields, the estimate's row and Run", ".results-toolbar")
    _hold(page, "**/api/run")
    page.click("#run")
    page.wait_for_selector("#run .run-dots")
    shot(page, "running", "Running: Run shows its dots", ".results-toolbar")
    _no_errors(ev.errors)


@case("range-control")
def _range_control(g, theme, shot):
    ev = _events_page(g, theme)
    page = ev.page
    field = ".toolbar-field:has(#range_choice)"
    shot(page, "preset", "A preset, with Include today", field, "#range-include")
    page.select_option("#range_choice", "last:n")
    page.fill("#range_n", "12")
    shot(page, "last-n", "Last N", field, "#range-last", "#range-include")
    page.select_option("#range_choice", "custom")
    page.fill("#start_date", "2026-11-02")
    page.fill("#end_date", "2026-11-29")
    page.evaluate("() => document.activeElement.blur()")
    shot(page, "custom-dates", "Custom: specific dates", field, "#custom-range")
    page.select_option("#custom_kind", "relative")
    shot(page, "custom-relative", "Custom: relative", field, "#custom-range")
    _no_errors(ev.errors)


@case("report-pane")
def _report_pane(g, theme, shot):
    ev = _events_page(g, theme, {**MAPPING, "pane_sql_open": True})
    page = ev.page
    ev.run_query()
    shot(page, "open", "Open: the chart pane with its actions", ".pane-chart", max_height=560)
    page.click("#chart-export summary")
    shot(page, "export-menu", "The download menu", ".pane-chart .pane-head", "#chart-export .export-body")
    page.keyboard.press("Escape")
    page.click("#chart-export summary")
    shot(page, "sql", "The SQL pane", ".pane-sql", max_height=360)
    page.click('.pane-toggle[data-pane="chart"]')
    shot(page, "collapsed", "Collapsed to its head", ".pane-chart")
    _no_errors(ev.errors)


@case("cfg-section")
def _cfg_section(g, theme, shot):
    ev = _events_page(g, theme)
    shot(ev.page, "with-actions", "A section with actions in its head (Refresh)", "#events-band")
    shot(ev.page, "head", "A section head with help", "#breakdown-band .cfg-section-head")
    _no_errors(ev.errors)


@case("event-card")
def _event_card(g, theme, shot):
    ev = _events_page(g, theme, {**MAPPING, "series": [
        {"event": "signup_completed", "measure": "uniques",
         "filters": [{"column": "plan", "type": "STRING", "op": "is", "value": "pro"}]}]})
    shot(ev.page, "series", "An Events series card with a filter", ".event-card")
    shot(ev.page, "add", "The labelled add control", ".fc-plus-labeled")
    _no_errors(ev.errors)
    g.new_page.close_all()
    g.monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _Fake(kind))
    steps = [{"mode": "event", "event": "signup_completed", "filters": [], "sql": "", "label": ""},
             {"mode": "sql", "event": "", "filters": [], "sql": "event_name = 'invoice_paid' AND amount > 0",
              "label": ""}]
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps({**LAYOUT_MAPPING, "funnel_steps": steps}),
                                                  encoding="utf-8")
    _prefs(theme)
    page = _still(g.new_page)(viewport={"width": 1440, "height": 1000})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/api/funnel/save", _json({"ok": True}))
    page.goto(f"{g.base_url}/funnel")
    page.wait_for_load_state("networkidle")
    shot(page, "steps", "Funnel steps: number, order arrows, a SQL condition", ".step:nth-child(1)",
         ".step:nth-child(2)")
    _no_errors(errors)


@case("combobox")
def _combobox(g, theme, shot):
    names = ["report_created", "report_deleted", "report_shared", "signup_completed", "invoice_paid"]
    ev = _events_page(g, theme, {**MAPPING, "event_names": names})
    page = ev.page
    field = ".event-card .event-card-name + .fc-combo .fc-combo-input"
    shot(page, "closed", "The event field, closed", ".event-card-head")
    page.click(field)
    shot(page, "open", "Open: every event, the current one in bold, a count under the list", ".event-card-head")
    page.keyboard.type("report")
    shot(page, "typed", "Typing narrows the list; the match is bold and Enter picks the first", ".event-card-head")
    page.keyboard.press("Control+A")
    page.keyboard.type("xyz")
    shot(page, "none", "Nothing matches: the list says so and the value stays", ".event-card-head")
    page.keyboard.press("Escape")
    _no_errors(ev.errors)


@case("volume-pane")
def _volume_pane(g, theme, shot):
    ev = _events_page(g, theme, {**MAPPING, "pane_volume_open": True})
    page = ev.page
    ev.run_query()
    page.wait_for_function("() => document.getElementById('volume-summary').textContent !== ''")
    shot(page, "drawn", "Drawn: rows per period, the unusual one named", ".pane-volume", max_height=520)
    page.click('.pane-toggle[data-pane="volume"]')
    shot(page, "collapsed", "Collapsed, its summary kept in the head", ".pane-volume")
    _no_errors(ev.errors)
    ev = _events_page(g, theme, {**MAPPING, "pane_volume_open": True},
                      volume={"ok": False, "error": "Access Denied: table analytics.events"})
    ev.run_query()
    shot(ev.page, "failed", "Failed: the chart stays, the pane says why", ".pane-volume", max_height=520)


@case("info-tip")
def _info_tip(g, theme, shot):
    page = g.events(BROKEN_DOWN, {"vocab": "plain", "theme": theme})
    shot(page, "closed", "Closed: the (i) beside a label", "#breakdown-band .cfg-section-head")
    page.click('[aria-controls="tip-bd-section"]')
    shot(page, "open", "Open: in flow, under what it explains", "#breakdown-band .cfg-section-head",
         "#tip-bd-section")
    _no_errors(page.errors)


@case("chart-subtitle")
def _chart_subtitle(g, theme, shot):
    def run(page):
        page.click("#run")
        page.wait_for_function("() => !runInFlight && document.getElementById('run').textContent === 'Run'")

    page = g.events(BROKEN_DOWN, {"vocab": "plain", "theme": theme})
    run(page)
    shot(page, "one-line", "One line: what the chart counted", "#chart-title", "#chart-subtitle")
    _no_errors(page.errors)
    g.new_page.close_all()
    page = g.events(FOLDING, {"vocab": "plain", "theme": theme})
    page.set_viewport_size({"width": 1300, "height": 1000})
    run(page)
    page.wait_for_timeout(200)
    shot(page, "folded", "Folded at two lines, the rest counted", "#chart-title", "#chart-subtitle")
    _no_errors(page.errors)


# --- the run ------------------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
def index_after_the_cases():
    OUT.mkdir(parents=True, exist_ok=True)
    yield
    gallery.write_index(OUT)


@pytest.mark.parametrize("name", [n for n in gallery._index_rows() if n in CASES])
def test_gallery(name, new_page, base_url, monkeypatch, events):  # noqa: F811 - the fixture
    g = type("G", (), {"new_page": new_page, "base_url": base_url, "monkeypatch": monkeypatch, "events": events})
    for old in OUT.glob(f"{name}-*.png"):
        old.unlink()
    states: list[dict] = []
    for theme in THEMES:
        # The last theme's page saves what was picked on it, which must not reach this one's files.
        new_page.close_all()
        CASES[name](g, theme, Shots(name, theme, states))
    assert states, f"{name}: no pictures"
    gallery.manifest_path(OUT, name).write_text(json.dumps({"states": states}, indent=1), encoding="utf-8")
