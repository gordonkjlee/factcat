"""Funnel and Retention on Events' layout, driven in a browser.

The warehouse is a fake in this process: estimate, SQL and Run go through the
real endpoints; only the cost-gate case answers the estimate from the page's
route, because a dry run over the cap needs a warehouse that refuses.

Mutations that must fail:
- persist a pane toggle under Events' key on Funnel (``saveLayout({["pane_" ...``)
  -> test_a_pane_collapses_reopens_and_keeps_its_state_across_a_reload
- drop the ``moved`` guard's save in query-panel.js's drag end -> test_the_query_panel_collapses_and_resizes
- plot nothing on a cohort click (``pickedValues`` returns []) -> test_a_cohort_row_click_plots_its_line
- let forced colours repaint the legend's keys -> test_forced_colours_keep_the_legends_keys
- show Remove at the two-step minimum (``items.length <= 2`` -> ``< 2``) -> test_funnel_steps_add_move_and_remove
- readRange writing every key for every mode -> test_a_saved_range_reopens_unchanged
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from factcat_app.config import MAPPING_LOCK

from .combo import pick

pytestmark = pytest.mark.ui

SCREENS = ("funnel", "retention")
COLUMNS = [{"name": n, "type": t} for n, t in [
    ("account_id", "STRING"), ("occurred_at", "TIMESTAMP"), ("event_name", "STRING"), ("plan", "STRING")]]
MAPPING = {
    "kind": "bigquery", "project": "proj-a", "location": "EU", "table": "proj-a.analytics.events",
    "entity": "account_id", "event_time": "occurred_at", "event_column": "event_name",
    "event_time_tz": "instant", "columns": COLUMNS, "managed_mode": "off",
    "event_names": ["signup_completed", "workspace_created", "invoice_paid"],
    "funnel_steps": [
        {"mode": "event", "event": "signup_completed", "filters": [], "sql": "", "label": ""},
        {"mode": "event", "event": "invoice_paid", "filters": [], "sql": "", "label": ""},
    ],
    "retention_start": {"mode": "event", "event": "signup_completed", "filters": [], "sql": "", "entry_time": ""},
    "retention_return": {"mode": "any", "event": "", "filters": [], "sql": ""},
    "retention_period_days": 7, "retention_n_periods": 4, "retention_cohort_bucket": "week",
}
OTHER_SOURCE = {
    "mode": "table", "dataset": "billing", "table_name": "payments", "table": "billing.payments",
    "location": "EU", "entity": "subscription_id", "event_time": "paid_at", "entry_time": "",
    "event_time_tz": "instant", "event_time_epoch": "", "entity_label_plural": "Subscriptions",
    "columns": [{"name": "subscription_id", "type": "STRING"}, {"name": "paid_at", "type": "TIMESTAMP"},
                {"name": "status", "type": "STRING"}],
    "lists": {"dataset": ["analytics", "billing"], "table_name": ["payments"]},
}


def _funnel_rows():
    return [{"step_index": i, "step_label": name, "entities": n, "pct_of_first": round(100.0 * n / 1000, 2)}
            for i, (name, n) in enumerate([("signup_completed", 1000), ("invoice_paid", 400)])]


def _retention_rows():
    now = datetime.now(timezone.utc)
    monday = now.date() - timedelta(days=now.weekday())
    out = []
    for c in range(3):
        start = monday - timedelta(weeks=4 - c)
        first = datetime(start.year, start.month, start.day, 1, tzinfo=timezone.utc)
        for n in range(4):
            if first + timedelta(days=7 * n) > now:
                continue
            kept = 100 if n == 0 else 40 - 5 * n + c
            out.append({"cohort": start, "period_index": n, "cohort_size": 100, "retained_entities": kept,
                        "retention_pct": float(kept), "cohort_first_at": first,
                        "cohort_last_at": first + timedelta(days=6)})
    return out


class _Fake:
    def __init__(self, kind):
        self.dialect = kind

    def run(self, sql, dry_run=False, **kw):
        if dry_run:
            return SimpleNamespace(rows=[], bytes_processed=1_200_000_000, bytes_billed=0, job_id=None)
        rows = _retention_rows() if "cohort" in sql.lower() else _funnel_rows()
        return SimpleNamespace(rows=rows, bytes_processed=1, bytes_billed=1, job_id=None)


@pytest.fixture(autouse=True)
def fake_warehouse(monkeypatch):
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _Fake(kind))


def _mapping() -> dict:
    # The app saves from this process: under its lock, no read meets a file being swapped.
    with MAPPING_LOCK:
        return json.loads(Path(os.environ["FACTCAT_CONFIG"]).read_text(encoding="utf-8"))


class Screen:
    def __init__(self, new_page, base_url, screen, width=1440, **extra):
        Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps({**MAPPING, **extra}), encoding="utf-8")
        Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"vocab": "plain"}), encoding="utf-8")
        self.screen = screen
        self.url = f"{base_url}/{screen}"
        self.errors: list[str] = []
        self.saves: list[dict] = []
        self.page = new_page(viewport={"width": width, "height": 1000}, accept_downloads=True)
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.add_init_script("""
            window.__copied = [];
            navigator.clipboard.writeText = async (t) => { window.__copied.push(t); };
            navigator.clipboard.write = async (items) => { window.__copied.push(items[0].types.join(",")); };
        """)
        self.page.on("response", self._answered)
        self.page.route("**/api/event_values", lambda r: r.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"ok": True, "values": MAPPING["event_names"]})))
        self.open()

    def _answered(self, response):
        # Counted once answered: a reload can overtake a save that has only been sent.
        if response.url.endswith(f"/api/{self.screen}/save"):
            self.saves.append(json.loads(response.request.post_data or "{}"))

    def open(self):
        self.page.goto(self.url)
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_timeout(300)

    def run(self):
        with self.page.expect_response(f"**/api/{self.screen}/run"):
            self.page.click("#run")
        self.page.wait_for_function("() => chart && !document.getElementById('run').disabled")
        self.page.wait_for_timeout(200)

    def saved(self, key, check, tries=40):
        for _ in range(tries):
            if any(key in s and check(s[key]) for s in self.saves):
                return True
            self.page.wait_for_timeout(100)
        return False


@pytest.mark.parametrize("screen", SCREENS)
def test_a_pane_collapses_reopens_and_keeps_its_state_across_a_reload(new_page, base_url, screen):
    s = Screen(new_page, base_url, screen)
    page = s.page
    panes = ["chart", "table", "sql"] + (["cohorts"] if screen == "retention" else [])
    assert page.locator(".pane-sql").get_attribute("class").endswith("closed")
    for pane in panes:
        was_closed = "closed" in page.locator(f".pane-{pane}").get_attribute("class")
        if pane == "table":
            page.click(f".pane-{pane} .pane-head h2")  # a click on the head toggles too
        else:
            page.click(f'.pane-toggle[data-pane="{pane}"]')
        assert ("closed" in page.locator(f".pane-{pane}").get_attribute("class")) != was_closed, pane
        assert s.saved(f"{screen}_pane_{pane}_open", lambda v, w=was_closed: v is w), pane
    assert page.locator("#row-divider").is_hidden()
    s.open()
    for pane in panes:
        closed = "closed" in page.locator(f".pane-{pane}").get_attribute("class")
        assert closed == (pane != "sql"), pane
    page.click('.pane-toggle[data-pane="chart"]')
    page.click('.pane-toggle[data-pane="table"]')
    assert page.locator("#row-divider").is_visible()
    stored = _mapping()
    assert stored["pane_chart_open"] is True and stored["pane_sql_open"] is False
    assert not s.errors


@pytest.mark.parametrize("screen", SCREENS)
def test_the_query_panel_collapses_and_resizes(new_page, base_url, screen):
    s = Screen(new_page, base_url, screen)
    page = s.page
    panel = page.locator(".filters")
    width = panel.bounding_box()["width"]
    divider = page.locator("#col-divider").bounding_box()
    x, y = divider["x"] + divider["width"] / 2, divider["y"] + 40
    page.mouse.move(x, y)
    page.mouse.down()
    for step in range(1, 11):
        page.mouse.move(x + 12 * step, y)
    page.mouse.up()
    assert panel.bounding_box()["width"] == pytest.approx(width + 120, abs=3)
    assert s.saved(f"{screen}_layout_config_px", lambda v: abs(v - (width + 120)) <= 3)
    s.open()
    assert panel.bounding_box()["width"] == pytest.approx(width + 120, abs=3)
    page.click("#config-toggle")
    assert panel.is_hidden()
    assert s.saved(f"{screen}_layout_config_collapsed", lambda v: v is True)
    s.open()
    assert panel.is_hidden()
    assert page.get_attribute("#config-toggle", "aria-expanded") == "false"
    page.click("#config-toggle")
    assert panel.is_visible()
    assert panel.bounding_box()["width"] == pytest.approx(width + 120, abs=3)
    assert _mapping()["layout_config_px"] == 0
    assert not s.errors


@pytest.mark.parametrize("screen", SCREENS)
def test_copy_and_download_on_the_chart_table_and_sql(new_page, base_url, screen):
    s = Screen(new_page, base_url, screen, **{f"{screen}_pane_sql_open": True})
    page = s.page
    for btn in ("#copy-chart", "#copy-table"):
        assert page.locator(btn).is_disabled()
    s.run()
    page.click("#copy-chart")
    page.click("#copy-table")
    page.click("#copy-sql")
    copied = page.evaluate("window.__copied")
    assert copied[0] == "image/png"
    assert copied[1].splitlines()[0].startswith("Step" if screen == "funnel" else "Cohort")
    assert len(copied[1].splitlines()) > 2
    assert copied[2].lstrip().upper().startswith(("SELECT", "WITH"))
    names = []
    for pop, item in [("#chart-export", "[data-chart-export=png]"), ("#table-export", "[data-table-export=csv]"),
                      ("#table-export", "[data-table-export=md]"), ("#sql-export", "[data-sql-export=sql]")]:
        page.click(f"{pop} > summary")
        with page.expect_download() as d:
            page.click(f"{pop} {item}")
        names.append(d.value.suggested_filename)
    assert [n.rsplit(".", 1)[1] for n in names] == ["png", "csv", "md", "sql"]
    assert all(n.startswith(screen) for n in names), names
    if screen == "retention":
        page.click("#copy-cohorts")
        assert page.evaluate("window.__copied")[-1].splitlines()[1].startswith("Average")
        page.click("#cohorts-export > summary")
        with page.expect_download() as d:
            page.click("#cohorts-export [data-cohorts-export=tsv]")
        assert d.value.suggested_filename.endswith(".tsv")
    assert not s.errors


def test_funnel_steps_add_move_and_remove(new_page, base_url):
    s = Screen(new_page, base_url, "funnel")
    page = s.page
    steps = page.locator("#steps > .step")
    assert steps.count() == 2
    assert page.locator(".step-remove:visible").count() == 0
    page.click("#add-step")
    assert steps.count() == 3
    assert page.locator(".step-remove:visible").count() == 3
    pick(page, "#steps > .step:nth-child(3) .step-event", "workspace_created")
    steps.nth(2).locator(".step-up").click()
    assert [steps.nth(i).locator(".step-event").input_value() for i in range(3)] == [
        "signup_completed", "workspace_created", "invoice_paid"]
    assert steps.nth(1).locator(".step-n").inner_text() == "2"
    assert s.saved("funnel_steps", lambda v: [x["event"] for x in v] == [
        "signup_completed", "workspace_created", "invoice_paid"])
    steps.nth(1).locator(".step-mode").click()
    steps.nth(1).locator(".step-sql").fill("event_name = 'workspace_created'")
    assert s.saved("funnel_steps", lambda v: v[1]["mode"] == "sql")
    steps.nth(0).locator(".step-filters .add-card-filter").click()
    assert steps.nth(0).locator(".filter-line").count() == 1
    steps.nth(1).locator(".step-remove").click()
    assert steps.count() == 2
    assert page.locator(".step-remove:visible").count() == 0
    assert s.saved("funnel_steps", lambda v: len(v) == 2)
    assert not s.errors


def test_retention_cards_switch_mode_and_filter(new_page, base_url):
    s = Screen(new_page, base_url, "retention")
    page = s.page
    card = page.locator("#card-return")
    card.locator(".card-mode").click()
    card.locator(".card-sql").fill("event_name = 'invoice_paid'")
    assert s.saved("retention_return", lambda v: v["mode"] == "sql" and "invoice_paid" in v["sql"])
    assert card.locator(".add-card-filter").is_hidden()
    card.locator(".card-mode").click()
    card.locator(".add-card-filter").click()
    assert card.locator(".filter-line").count() == 1
    assert not s.errors


def test_retention_on_another_table_shows_its_source_section_first(new_page, base_url):
    s = Screen(new_page, base_url, "retention")
    page = s.page
    assert page.locator("#source-box").is_hidden()
    assert page.locator("#refresh-events").is_visible()
    page.click("#source-other")
    assert page.locator("#source-box").is_visible()
    assert page.locator("#source-setup-line").is_hidden()
    assert page.locator("#refresh-events").is_hidden()
    order = page.evaluate("[...document.querySelectorAll('.filters > .cfg-section')].map((e) => e.id)")
    assert order == ["source-box", "start-band", "return-band"]
    assert s.saved("retention_source", lambda v: v["mode"] == "table")
    new_page.close_all()

    s2 = Screen(new_page, base_url, "retention", retention_source=OTHER_SOURCE,
                retention_start={"mode": "any", "event": "", "filters": [], "sql": "", "entry_time": ""},
                retention_return={"mode": "sql", "event": "", "filters": [], "sql": "status = 'collected'"})
    p2 = s2.page
    assert p2.locator("#source-box").is_visible()
    assert p2.locator("#src-entity").input_value() == "subscription_id"
    assert p2.locator("#card-start .card-pick").input_value() == "__any__"
    s2.run()
    assert "Subscriptions" in p2.locator("#heatmap thead").inner_text()
    assert not s.errors and not s2.errors


def test_a_cohort_row_click_plots_its_line(new_page, base_url):
    s = Screen(new_page, base_url, "retention")
    page = s.page
    s.run()
    assert page.locator("#cohorts-count").inner_text() == "3 cohorts"
    assert page.evaluate("chart.data.datasets[1].data.length") == 0
    row = page.locator("#heatmap tbody tr:not(.avg)").nth(1)
    row.click()
    assert "on" in row.get_attribute("class")
    plotted = page.evaluate("chart.data.datasets[1].data")
    assert [v for v in plotted if v is not None], plotted
    assert page.locator("#legend-row").is_visible()
    assert page.locator("#legend-row-text").inner_text().startswith("Week of")
    row.click()
    assert "on" not in (row.get_attribute("class") or "")
    assert page.evaluate("chart.data.datasets[1].data.length") == 0
    assert page.locator("#legend-row").is_hidden()
    assert not s.errors


@pytest.mark.parametrize("system", ["light", "dark"])
def test_forced_colours_keep_the_legends_keys(new_page, base_url, system):
    """Windows High Contrast, as Chromium emulates it: the bar beside a name is all that says which line it is."""
    s = Screen(new_page, base_url, "retention")
    page = s.page
    page.emulate_media(forced_colors="active", color_scheme=system)
    s.run()
    page.locator("#heatmap tbody tr:not(.avg)").nth(1).click()
    keys = page.eval_on_selector_all(".curve-legend i", "(els) => els.map((el) => getComputedStyle(el).backgroundColor)")
    lines = page.evaluate("""() => chart.data.datasets.map((d) => {
      const el = document.createElement("i");
      el.style.color = d.borderColor;
      return el.style.color;
    })""")
    assert keys == lines and len(set(keys)) == 2, (keys, lines)
    assert not s.errors


@pytest.mark.parametrize("screen", SCREENS)
def test_run_and_the_estimate(new_page, base_url, screen):
    s = Screen(new_page, base_url, screen)
    page = s.page
    page.wait_for_function("() => /GB/.test(document.getElementById('run-estimate').textContent)")
    assert page.locator("#run-estimate-wrap").is_visible()
    s.run()
    assert page.locator("#chart-empty").is_hidden()
    count = "#table-count"
    assert page.locator(count).inner_text().endswith("rows")
    assert "Run" == page.locator("#run").inner_text()
    assert not s.errors


@pytest.mark.parametrize("screen", SCREENS)
def test_the_cost_gate_bars_run_until_overridden(new_page, base_url, screen):
    s = Screen(new_page, base_url, screen)
    page = s.page
    page.route(f"**/api/{screen}/estimate", lambda r: r.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "bytes": 50_000_000_000, "cap": 10_000_000_000, "over_cap": True})))
    page.fill("#n_periods" if screen == "retention" else "#window_days", "3")
    page.wait_for_function("() => document.getElementById('run').disabled")
    assert page.locator("#cap-override").is_visible()
    page.check("#override_cap")
    assert page.locator("#run").is_enabled()
    page.uncheck("#override_cap")
    assert page.locator("#run").is_disabled()
    assert not s.errors


RANGES = [
    {"range_mode": "last", "range_n": 30, "range_unit": "day", "include_current": True},
    {"range_mode": "last", "range_n": 45, "range_unit": "day", "include_current": True},
    {"range_mode": "last", "range_n": 7, "range_unit": "day", "include_current": False},
    {"range_mode": "this", "range_unit": "week"},
    {"range_mode": "previous", "range_unit": "month"},
    {"range_mode": "custom", "range_unit": "day", "custom_kind": "absolute",
     "start_date": "2026-01-05", "end_date": "2026-02-01"},
]


@pytest.mark.parametrize("screen", SCREENS)
def test_a_saved_range_reopens_unchanged(new_page, base_url, screen):
    """Every range the old picker could save reads back the same from Events' control."""
    for rng in RANGES:
        s = Screen(new_page, base_url, screen, **{f"{screen}_range": rng})
        assert s.page.evaluate("readRange()") == rng
        new_page.close_all()


@pytest.mark.parametrize("screen", SCREENS)
def test_the_range_control_is_events_and_saves_as_the_screens_object(new_page, base_url, screen):
    s = Screen(new_page, base_url, screen)
    page = s.page
    page.select_option("#range_choice", "last:n")
    page.fill("#range_n", "12")
    assert s.saved(f"{screen}_range", lambda v: v.get("range_n") == 12 and v["range_mode"] == "last")
    page.select_option("#range_choice", "custom")
    page.select_option("#custom_kind", "relative")
    assert s.saved(f"{screen}_range", lambda v: v.get("custom_kind") == "relative" and "rel_start_n" in v)
    assert "range_mode" not in _mapping() or _mapping().get("range_mode") == "last"
    assert not s.errors


@pytest.mark.parametrize("screen", SCREENS)
def test_the_toolbar_wraps_on_a_narrow_screen(new_page, base_url, screen):
    s = Screen(new_page, base_url, screen, width=1100)
    page = s.page
    run = page.locator("#run").bounding_box()
    bar = page.locator(".results-toolbar").bounding_box()
    assert run["x"] + run["width"] <= bar["x"] + bar["width"] + 1
    rows = page.evaluate("""() => new Set([...document.querySelectorAll('.results-toolbar > .toolbar-field')]
        .filter((e) => e.offsetParent).map((e) => Math.round(e.getBoundingClientRect().top))).size""")
    assert rows >= (2 if screen == "retention" else 1)
    assert page.evaluate("document.querySelector('.results').scrollWidth <= document.querySelector('.results').clientWidth")
    assert not s.errors


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_a_click_on_the_handle_collapses_the_panel_before_and_after_a_drag(new_page, base_url, screen):
    """A press on the handle was captured at once, so its click went to the divider
    and never collapsed anything. Mutation: capture on pointerdown again -> red."""
    s = Screen(new_page, base_url, screen)
    page = s.page
    panel = page.locator(".filters")
    page.click("#config-toggle")
    assert panel.is_hidden()
    page.click("#config-toggle")
    assert panel.is_visible()
    box = page.locator("#config-toggle").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    width = panel.bounding_box()["width"]
    page.mouse.move(x, y)
    page.mouse.down()
    for step in range(1, 6):
        page.mouse.move(x + 10 * step, y)
    page.mouse.up()
    assert panel.is_visible(), "the drag's own click must not collapse the panel"
    assert panel.bounding_box()["width"] == pytest.approx(width + 50, abs=3)
    page.click("#config-toggle")
    assert panel.is_hidden()
    assert not s.errors


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_a_missing_login_on_an_event_name_refresh_shows_its_command_as_code(new_page, base_url, screen):
    """The server marks the command with backticks; the form's error line renders
    it as code. Mutation: write #error with textContent again on any screen -> red."""
    from factcat_app.main import NO_LOGIN

    s = Screen(new_page, base_url, screen)
    page = s.page
    page.route("**/api/event_values", lambda r: r.fulfill(
        status=400, content_type="application/json", body=json.dumps({"ok": False, "error": NO_LOGIN})))
    page.click("#refresh-events")
    page.locator("#error code.fc-sql").wait_for()
    assert page.inner_text("#error code.fc-sql") == "gcloud auth application-default login"
    text = page.inner_text("#error")
    assert "`" not in text and text.startswith("Factcat cannot find your Google login.")
    assert s.errors == []
