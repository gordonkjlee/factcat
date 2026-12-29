"""Saved reports on Funnel and Retention, in a real browser.

The warehouse is a fake in this process and no test here runs a query: Save,
Open and Revert are the app's own files. Every value is clicked or typed.

Mutations that must fail:

- the strip stops asking the server after a change (``reportStrip.check()``
  dropped from Funnel's ``scheduleEstimate``):
  ``test_the_strip_says_not_saved_then_saved_then_unsaved_changes[funnel]``;
- the strip stops judging Funnel and Retention (``check`` returns early for
  them): ``test_every_control_marks_the_report_changed``. Each screen reaches
  the check twice, through its own ``formChanged`` and through the listeners
  under every control, so either one dropped alone leaves the walk green;
- the strip keeps a half-typed field as typed (``keepable`` ignored in
  ``fcReportStrip``), or holds the whole form back again:
  ``test_a_half_typed_field_keeps_its_last_whole_value_and_other_edits_keep[funnel]``
  and ``[retention]``;
- the strip judges a half-typed form as typed while keeping it whole (the ``state``
  post sends ``form``): ``test_a_saved_report_reads_the_same_with_a_field_half_typed_however_it_got_there``;
- a stored range with no include reads back as including the current week
  (``savedRangeKeys`` ignores the unit):
  ``test_a_stored_range_reads_back_as_the_server_reads_it``;
- the title stays the automatic one once typed (the ``input`` listener in
  chart-title.js): ``test_the_title_round_trip[retention]``;
- the menu runs wider than the results column again (the ``100cqw`` cap off
  ``.report-menu``): ``test_the_menu_stays_in_the_results_column_when_it_is_narrow[funnel]``;
- the folded query panel's strip takes the clicks again (``pointer-events: none``
  off the collapsed ``.col-divider``):
  ``test_the_name_lines_up_with_the_toolbar_with_the_panel_folded[events]``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from factcat_app import reports
from factcat_app.config import TITLE_KEYS, load

from .combo import pick
from .test_report_layout import MAPPING as SCREEN_MAPPING
from .test_report_layout import OTHER_SOURCE, Screen, _Fake
from .test_reports import _list, _row, _settle, _stored, _strip, _wait_state

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

SCREENS = ("funnel", "retention")
MAPPING = {
    **SCREEN_MAPPING,
    "columns": SCREEN_MAPPING["columns"] + [{"name": "signed_up_at", "type": "TIMESTAMP"}],
}
TITLES = {"funnel": "Funnel signup_completed to invoice_paid", "retention": "Retention signup_completed"}
# One edit per screen that the strip must notice.
EDIT = {
    "funnel": lambda p: (p.fill("#window_days", "14"), p.press("#window_days", "Tab")),
    "retention": lambda p: p.select_option("#cohort_bucket", "month"),
}


@pytest.fixture(autouse=True)
def fake_warehouse(monkeypatch):
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _Fake(kind))


def _open(new_page, base_url, screen, width=1440, **extra) -> Screen:
    s = Screen(new_page, base_url, screen, width=width, **{**MAPPING, **extra})
    s.page.on("request", lambda r: s.runs.append(r.url) if r.url.endswith("/run") else None)
    s.runs = []
    _settle(s.page)
    return s


def _title(page) -> list:
    return page.evaluate("[document.getElementById('chart-title').value, titleLocked()]")


# --- the strip on each screen ---------------------------------------------------


@pytest.mark.parametrize("screen", SCREENS)
def test_the_strip_says_not_saved_then_saved_then_unsaved_changes(new_page, base_url, screen):
    s = _open(new_page, base_url, screen)
    page = s.page
    first = _strip(page)
    assert (first["state"], first["save"], first["name"], first["placeholder"]) == ("Not saved", True, "", TITLES[screen])
    assert first["off"] == ["save-as", "revert", "rename", "duplicate", "delete"]

    page.click("#report-save")
    _wait_state(page, "Saved ")
    saved = _strip(page)
    assert saved["save"] is False and saved["name"] == TITLES[screen] and saved["off"] == ["revert"]
    stored = _stored()
    assert [(r["kind"], r["name"]) for r in stored] == [(screen, TITLES[screen])]
    assert load()[f"open_report_{screen}"] == stored[0]["id"]

    EDIT[screen](page)
    _wait_state(page, "Unsaved changes")
    changed = _strip(page)
    assert changed["save"] is True and changed["changed"] is True and changed["off"] == []
    # The working copy has the edit; the saved report does not.
    assert _stored() == stored

    page.reload()
    page.wait_for_load_state("load")
    assert page.inner_text("#report-state") == "Unsaved changes"
    _settle(page)
    assert _strip(page)["state"] == "Unsaved changes" and _stored() == stored
    assert s.runs == [] and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_revert_puts_the_saved_form_back(new_page, base_url, screen):
    s = _open(new_page, base_url, screen)
    page = s.page
    page.click("#report-save")
    _wait_state(page, "Saved ")
    kept = json.dumps(_stored()[0]["form"], sort_keys=True)
    EDIT[screen](page)
    _wait_state(page, "Unsaved changes")
    page.click("#report-menu-btn")
    assert page.inner_text("#report-revert-when") != ""
    with page.expect_navigation():
        page.click('#report-menu [data-action="revert"]')
    page.wait_for_load_state("load")
    _settle(page)
    assert _strip(page)["state"].startswith("Saved ")
    if screen == "funnel":
        assert page.input_value("#window_days") == "7"
    else:
        assert page.input_value("#cohort_bucket") == "week"
    assert json.dumps(_stored()[0]["form"], sort_keys=True) == kept
    assert s.runs == [] and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_the_menu_by_mouse_and_keyboard(new_page, base_url, screen):
    s = _open(new_page, base_url, screen)
    page = s.page
    page.click("#report-menu-btn")
    assert _strip(page)["open"] is True
    page.click('#report-menu [data-action="delete"]', force=True)
    assert _strip(page)["open"] is True and _stored() == []
    page.mouse.click(700, 600)
    assert _strip(page)["open"] is False

    page.click("#report-save")
    _wait_state(page, "Saved ")
    page.focus("#report-menu-btn")
    page.keyboard.press("ArrowDown")
    opened = _strip(page)
    assert opened["open"] is True and opened["focus"] == "report-menu" and opened["active"] == "save-as"
    page.keyboard.press("ArrowDown")
    assert _strip(page)["active"] == "rename"
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    page.wait_for_function("document.getElementById('status').textContent.includes('Duplicated')")
    assert [r["name"] for r in _stored()] == [TITLES[screen], TITLES[screen] + " (copy)"]
    page.focus("#report-menu-btn")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Escape")
    assert _strip(page)["open"] is False and _strip(page)["focus"] == "report-menu-btn"
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    for _ in range(30):
        if len(_stored()) == 3 and _strip(page)["id"] == _stored()[2]["id"]:
            break
        page.wait_for_timeout(100)
    assert len(_stored()) == 3 and _strip(page)["id"] == _stored()[2]["id"]
    assert _strip(page)["focus"] == "report-name"
    assert s.runs == [] and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_delete_acts_at_once_and_undo_brings_it_back(new_page, base_url, screen):
    s = _open(new_page, base_url, screen)
    page = s.page
    page.fill("#report-name", "Kept for undo")
    page.click("#report-save")
    _wait_state(page, "Saved ")
    saved_id = _strip(page)["id"]
    EDIT[screen](page)
    _wait_state(page, "Unsaved changes")
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="delete"]')
    _wait_state(page, "Not saved")
    page.locator("#status").wait_for()  # it fades in: no text until then
    assert _stored() == [] and page.inner_text("#status").startswith('Deleted "Kept for undo".')
    gone = _strip(page)
    assert gone["id"] == "" and gone["save"] is True and gone["placeholder"] == TITLES[screen]
    page.click("#status button")
    _wait_state(page, "Unsaved changes")
    assert _strip(page)["id"] == saved_id and [r["id"] for r in _stored()] == [saved_id]
    assert page.inner_text("#status") == 'Restored "Kept for undo"'
    assert s.runs == [] and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_new_report_asks_before_it_replaces_changes(new_page, base_url, screen):
    s = _open(new_page, base_url, screen)
    page = s.page
    page.click("#report-save")
    _wait_state(page, "Saved ")
    EDIT[screen](page)
    _wait_state(page, "Unsaved changes")
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="new"]')
    page.wait_for_selector("#report-ask .callout:not([hidden])")
    assert "A new report replaces them." in page.inner_text("#report-ask .callout")
    with page.expect_navigation():
        page.click("#report-ask button.secondary")
    page.wait_for_load_state("load")
    _settle(page)
    blank = _strip(page)
    assert blank["state"] == "Not saved" and blank["id"] == ""
    assert load()[f"{screen}_steps" if screen == "funnel" else "retention_start"] in ([], {
        "mode": "any", "event": "", "filters": [], "sql": "", "entry_time": ""})
    assert s.runs == [] and s.errors == []


# --- the title ------------------------------------------------------------------


@pytest.mark.parametrize("screen", SCREENS)
def test_the_title_round_trip(new_page, base_url, screen):
    """Automatic, typed and kept, saved, exported under its name, reset."""
    s = _open(new_page, base_url, screen)
    page = s.page
    assert _title(page) == [TITLES[screen], False]
    page.click("#chart-title", click_count=3)
    page.keyboard.type("Trial to paid")
    page.press("#chart-title", "Tab")
    _settle(page)
    assert _title(page) == ["Trial to paid", True]
    assert _strip(page)["placeholder"] == "Trial to paid"
    page.click("#report-save")
    _wait_state(page, "Saved ")
    stored = _stored()[0]
    assert stored["name"] == "Trial to paid"
    assert (stored["form"][f"{screen}_chart_title"], stored["form"][f"{screen}_chart_title_locked"]) == ("Trial to paid", True)
    # A query edit leaves a typed title alone.
    EDIT[screen](page)
    _wait_state(page, "Unsaved changes")
    assert _title(page) == ["Trial to paid", True]
    page.click("#report-save")
    _wait_state(page, "Saved ")

    page.reload()
    page.wait_for_load_state("load")
    _settle(page)
    assert _title(page) == ["Trial to paid", True] and _strip(page)["state"].startswith("Saved ")
    s.run()
    page.click("#chart-export > summary")
    with page.expect_download() as got:
        page.click('[data-chart-export="png"]')
    assert got.value.suggested_filename == "trial-to-paid.png"

    page.click("#reset-title")
    _wait_state(page, "Unsaved changes")
    assert _title(page) == [TITLES[screen], False]
    page.click("#report-save")
    _wait_state(page, "Saved ")
    assert _stored()[0]["form"][f"{screen}_chart_title_locked"] is False
    assert s.errors == []


# --- every control reaches the strip ---------------------------------------------

FUNNEL_CONTROLS = [
    ("date range", lambda p: p.select_option("#range_choice", "last:14:day")),
    ("last N", lambda p: (p.select_option("#range_choice", "last:n"), p.fill("#range_n", "45"), p.press("#range_n", "Tab"))),
    ("include today", lambda p: p.click("#include_current")),
    ("custom dates", lambda p: (p.select_option("#range_choice", "custom"), p.fill("#start_date", "2026-01-05"), p.fill("#end_date", "2026-01-11"))),
    ("custom, relative", lambda p: (p.select_option("#custom_kind", "relative"), p.fill("#rel_start_n", "9"), p.press("#rel_start_n", "Tab"))),
    ("complete within", lambda p: (p.fill("#window_days", "14"), p.press("#window_days", "Tab"))),
    ("no limit", lambda p: p.click("#no-limit")),
    ("chart title", lambda p: (p.fill("#chart-title", "Typed"), p.press("#chart-title", "Tab"))),
    ("reset title", lambda p: p.click("#reset-title")),
    ("step event", lambda p: pick(p, ".step:first-child .step-event", "workspace_created")),
    ("add step", lambda p: (p.click("#add-step"), pick(p, ".step:last-child .step-event", "signup_completed"))),
    ("move step", lambda p: p.click(".step:first-child .step-down")),
    ("remove step", lambda p: p.click(".step:last-child .step-remove")),
    ("add filter", lambda p: (p.click(".step:first-child .add-card-filter"), pick(p, ".step:first-child .filter-line .filter-column", "plan"), p.fill(".step:first-child .filter-line .filter-value", "pro"), p.press(".step:first-child .filter-line .filter-value", "Tab"))),
    ("filter value", lambda p: (p.fill(".step:first-child .filter-line .filter-value", "team"), p.press(".step:first-child .filter-line .filter-value", "Tab"))),
    ("filter operator", lambda p: p.select_option(".step:first-child .filter-line .filter-op", index=1)),
    ("step as SQL", lambda p: p.click(".step:last-child .step-mode")),
    ("step SQL", lambda p: (p.fill(".step:last-child .step-sql", "plan = 'pro'"), p.press(".step:last-child .step-sql", "Tab"))),
]
RETENTION_CONTROLS = [
    ("date range", lambda p: p.select_option("#range_choice", "last:14:day")),
    ("include today", lambda p: (p.select_option("#range_choice", "last:n"), p.fill("#range_n", "45"), p.press("#range_n", "Tab"), p.click("#include_current"))),
    ("period", lambda p: p.select_option("#period_choice", "14")),
    ("custom period", lambda p: (p.select_option("#period_choice", "custom"), p.fill("#period_days", "40"), p.press("#period_days", "Tab"))),
    ("show periods", lambda p: (p.fill("#n_periods", "9"), p.press("#n_periods", "Tab"))),
    ("on or after", lambda p: p.click("#mode-after")),
    ("group cohorts by", lambda p: p.select_option("#cohort_bucket", "month")),
    ("chart title", lambda p: (p.fill("#chart-title", "Typed"), p.press("#chart-title", "Tab"))),
    ("reset title", lambda p: p.click("#reset-title")),
    ("start event", lambda p: pick(p, "#card-start .card-pick", "workspace_created")),
    ("entry time", lambda p: (p.click("#entry-time-open"), pick(p, "#entry-time", "signed_up_at"))),
    ("start filter", lambda p: (p.click("#card-start .add-card-filter"), pick(p, "#card-start .filter-line .filter-column", "plan"), p.fill("#card-start .filter-line .filter-value", "pro"), p.press("#card-start .filter-line .filter-value", "Tab"))),
    ("retained event", lambda p: pick(p, "#card-return .card-pick", "invoice_paid")),
    ("retained as SQL", lambda p: (p.click("#card-return .card-mode"), p.fill("#card-return .card-sql", "offset_days > 0"), p.press("#card-return .card-sql", "Tab"))),
    ("another table", lambda p: p.click("#source-other")),
    ("entity label", lambda p: (p.fill("#src-label", "Subscriptions"), p.press("#src-label", "Tab"))),
    ("back to Setup's table", lambda p: p.click("#source-mode-setup")),
]
CONTROLS = {"funnel": FUNNEL_CONTROLS, "retention": RETENTION_CONTROLS}


@pytest.mark.parametrize("screen", SCREENS)
def test_every_control_marks_the_report_changed(new_page, base_url, screen):
    """Walk each control once from "Saved": each must read "Unsaved changes"."""
    s = _open(new_page, base_url, screen)
    page = s.page
    page.click("#report-save")
    _wait_state(page, "Saved ")
    page.set_default_timeout(5000)
    missed, broken = [], []
    for name, act in CONTROLS[screen]:
        try:
            act(page)
        except Exception as exc:  # noqa: BLE001 - a control the walk could not reach is reported, not skipped
            broken.append((name, str(exc).splitlines()[0]))
            continue
        try:
            page.wait_for_function(
                "document.getElementById('report-state').textContent === 'Unsaved changes'", timeout=3000)
        except Exception:  # noqa: BLE001
            missed.append(name)
            continue
        page.click("#report-save")
        _wait_state(page, "Saved ")
    assert broken == [] and missed == [], (broken, missed)
    assert s.runs == [] and s.errors == []


# Screen, the field typed in, the key it is kept under, and what puts the field on screen first.
HALF_TYPED = {
    "funnel": ("funnel", "#window_days", "funnel_window_days", None),
    "retention": ("retention", "#n_periods", "retention_n_periods", None),
    "retention-period": ("retention", "#period_days", "retention_period_days",
                         lambda p: (p.select_option("#period_choice", "custom"), p.fill("#period_days", "35"),
                                    p.press("#period_days", "Tab"))),
}


@pytest.mark.parametrize("case", list(HALF_TYPED))
def test_a_half_typed_field_keeps_its_last_whole_value_and_other_edits_keep(new_page, base_url, case):
    screen, field, key, setup = HALF_TYPED[case]
    s = _open(new_page, base_url, screen)
    page = s.page
    if setup:
        setup(page)
        _settle(page)
    whole = page.input_value(field)
    page.fill(field, "")
    page.fill("#chart-title", "Typed while the field was empty")
    _settle(page)
    stored = load()
    assert str(stored[key]) == str(whole)
    assert stored[TITLE_KEYS[screen]] == "Typed while the field was empty"
    # Leaving straight after another edit, with the field still empty, keeps that edit too.
    page.fill("#chart-title", "Typed just before leaving")
    page.goto(base_url + "/reports")
    page.wait_for_load_state("load")
    stored = load()
    assert str(stored[key]) == str(whole)
    assert stored[TITLE_KEYS[screen]] == "Typed just before leaving"
    assert s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_a_saved_report_reads_the_same_with_a_field_half_typed_however_it_got_there(new_page, base_url, screen):
    """Mutation: the strip judges the typed form when there is nothing new to keep -> red."""
    field = HALF_TYPED[screen][1]
    s = _open(new_page, base_url, screen)
    page = s.page
    page.click("#report-save")
    _wait_state(page, "Saved ")
    choice = page.input_value("#range_choice")
    other = page.evaluate("[...document.querySelectorAll('#range_choice option')].map((o) => o.value)"
                          ".find((v) => v && v !== document.getElementById('range_choice').value && v !== 'custom')")
    page.fill(field, "")
    _settle(page)
    first = _strip(page)["state"]
    # Away and back: the second post has something new to keep, the first did not.
    page.select_option("#range_choice", other)
    _settle(page)
    page.select_option("#range_choice", choice)
    _settle(page)
    assert _strip(page)["state"] == first and first.startswith("Saved ")
    page.reload()
    page.wait_for_load_state("load")
    _settle(page)
    assert _strip(page)["state"].startswith("Saved ")
    assert s.errors == []


def test_a_whole_value_typed_after_a_half_typed_one_is_kept(new_page, base_url):
    s = _open(new_page, base_url, "funnel")
    page = s.page
    page.fill("#window_days", "")
    _settle(page)
    assert load()["funnel_window_days"] == 7
    page.fill("#window_days", "21")
    _settle(page)
    assert str(load()["funnel_window_days"]) == "21" and s.errors == []


def test_a_stored_range_reads_back_as_the_server_reads_it(new_page, base_url):
    s = _open(new_page, base_url, "funnel")
    wrong = []
    for unit in ("day", "hour", "week", "month", "", "fortnight"):
        for include, exclude in ((None, None), (True, None), (False, None), ("false", None),
                                 (None, True), (None, False), (None, "true"), (None, "null")):
            obj = {"range_mode": "last", "range_n": 4, "range_unit": unit}
            if include is not None:
                obj["include_current"] = include
            if exclude is not None:
                obj["exclude_current"] = None if exclude == "null" else exclude
            read = s.page.evaluate("(r) => savedRangeKeys(r)", obj)
            if read["include_current"] is not reports._range_object(obj)["include"] or (
                    read["exclude_current"] is read["include_current"]):
                wrong.append((unit, include, exclude, read["include_current"]))
    assert wrong == []


# --- opening from the Reports page ---------------------------------------------


def test_the_reports_page_lists_and_opens_all_three_kinds(new_page, base_url):
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(MAPPING), encoding="utf-8")
    events = reports.save_current("events", {"grain": "week", "chart_title": "Weekly", "chart_title_locked": True}, "Weekly signups")
    funnel = reports.save_current("funnel", {"funnel_window_days": 14, "funnel_chart_title": "Trial to paid",
                                             "funnel_chart_title_locked": True}, "Trial to paid")
    retention = reports.save_current("retention", {"retention_source": OTHER_SOURCE, "retention_n_periods": 5},
                                     "Payments kept")
    reports.new_report("funnel", force=True)
    reports.new_report("retention", force=True)
    before = {k: v for k, v in load().items() if not k.startswith(("funnel_", "retention_", "open_report_"))}
    page = _list(new_page, base_url)
    rows = page.evaluate("""() => [...document.querySelectorAll("#reports-list tbody tr")].map(
      (tr) => [tr.dataset.name, tr.dataset.kindKey, (tr.querySelector('.report-chip') || {}).textContent || ''])""")
    assert sorted(rows) == [["Payments kept", "retention", ""], ["Trial to paid", "funnel", ""],
                            ["Weekly signups", "events", "open"]]
    page.select_option("#reports-kind", "retention")
    assert page.evaluate("[...document.querySelectorAll('#reports-list tbody tr')].filter((t) => !t.hidden).length") == 1
    page.select_option("#reports-kind", "")

    for report, screen in ((funnel, "funnel"), (retention, "retention")):
        page.goto(base_url + "/reports")
        with page.expect_navigation():
            page.click(_row(page, report["name"]) + " .report-open")
        page.wait_for_load_state("load")
        _settle(page)
        assert page.url == f"{base_url}/{screen}"
        shown = _strip(page)
        assert shown["id"] == report["id"] and shown["state"].startswith("Saved ") and shown["name"] == report["name"]
        assert page.fc_runs == [] and page.is_visible("#chart-empty")
    # Retention came back on its own table, and nothing of Setup's or Events' moved.
    assert load()["retention_source"]["table"] == OTHER_SOURCE["table"]
    assert page.is_visible("#source-box")
    after = {k: v for k, v in load().items() if not k.startswith(("funnel_", "retention_", "open_report_"))}
    assert after == before
    page.goto(base_url + "/reports")
    chips = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll(".report-chip")].map(
      (c) => [c.closest("tr").dataset.name, c.textContent]))""")
    assert chips == {"Weekly signups": "open", "Trial to paid": "open", "Payments kept": "open"}
    assert load()["open_report_events"] == events["id"]
    assert page.fc_errors == [] and page.fc_dialogs == []


# --- the strip in a narrow column, and with the query panel folded ----------------

MENU = """() => { const m = document.getElementById("report-menu").getBoundingClientRect();
  const r = document.querySelector(".results").getBoundingClientRect();
  const items = [...document.querySelectorAll('#report-menu [role="option"]')].map((li) => {
    const b = li.getBoundingClientRect(); return document.elementFromPoint(b.left + 4, b.top + b.height / 2) === li
      || li.contains(document.elementFromPoint(b.left + 4, b.top + b.height / 2)); });
  return {left: m.left, right: m.right, results: [r.left, r.right], reachable: items}; }"""


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_the_menu_stays_in_the_results_column_when_it_is_narrow(new_page, base_url, screen):
    s = _open(new_page, base_url, screen, width=600)
    page = s.page
    page.click("#report-menu-btn")
    seen = page.evaluate(MENU)
    assert seen["left"] >= seen["results"][0] and seen["right"] <= seen["results"][1], seen
    assert all(seen["reachable"]), seen
    page.click('#report-menu [data-action="new"]')
    assert _strip(page)["open"] is False and s.errors == []


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_the_name_lines_up_with_the_toolbar_with_the_panel_folded(new_page, base_url, screen):
    s = _open(new_page, base_url, screen, **{f"{'' if screen == 'events' else screen + '_'}layout_config_collapsed": True})
    page = s.page
    seen = page.evaluate("""() => { const n = document.getElementById("report-name").getBoundingClientRect();
      const field = document.querySelector(".results-toolbar .toolbar-field").getBoundingClientRect();
      return {name: n.left, toolbar: field.left,
        hits: [1, n.width / 2, n.width - 1].map((x) => document.elementFromPoint(n.left + x, n.top + n.height / 2)
          === document.getElementById("report-name"))}; }""")
    assert abs(seen["name"] - seen["toolbar"]) <= 1, seen
    assert seen["hits"] == [True, True, True], seen
    # The folded tab still opens the panel.
    page.click("#config-toggle")
    assert page.locator(".filters").is_visible() and s.errors == []


# --- the folded query panel's handle ------------------------------------------------


def _folded(new_page, base_url, screen):
    prefix = "" if screen == "events" else screen + "_"
    s = _open(new_page, base_url, screen, **{prefix + "layout_config_collapsed": True})
    assert s.page.locator(".filters").is_hidden()
    return s, prefix


def _saved_layout(page, prefix, check):
    # Waits in the page: a sleep here would also stop the route that lets the save through.
    for _ in range(30):
        cfg = load()
        if check(cfg, prefix):
            return cfg
        page.wait_for_timeout(100)
    return load()


def _layout_posts(page, prefix) -> list[dict]:
    """The layout saves the page sends from here on, in the order it sends them."""
    sent = []

    def keep(request):
        body = request.post_data_json if request.method == "POST" and request.url.endswith("/save") else None
        if body and prefix + "layout_config_collapsed" in body:
            sent.append(body)

    page.on("request", keep)
    return sent


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_the_folded_tab_drags_the_panel_open_and_the_width_is_saved(new_page, base_url, screen):
    """Mutation: drop ``.col-toggle { pointer-events: auto }`` from the folded rule -> red."""
    s, prefix = _folded(new_page, base_url, screen)
    page = s.page
    box = page.locator("#config-toggle").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    for step in range(1, 7):
        page.mouse.move(x + 10 * step, y)
    page.mouse.up()
    assert page.locator(".filters").is_visible()
    width = page.locator(".filters").bounding_box()["width"]
    assert width >= 256
    cfg = _saved_layout(page, prefix, lambda c, p: c.get(p + "layout_config_px", 0) >= 256)
    assert cfg[prefix + "layout_config_px"] >= 256 and cfg[prefix + "layout_config_collapsed"] is False
    assert s.errors == []


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_the_pointer_reaches_the_flyout_from_the_folded_tab(new_page, base_url, screen):
    """Mutation: drop the folded ``.col-toggle::after`` bridge -> red."""
    s, prefix = _folded(new_page, base_url, screen)
    page = s.page
    tab = page.locator("#config-toggle").bounding_box()
    page.mouse.move(tab["x"] + tab["width"] / 2, tab["y"] + tab["height"] / 2)
    page.wait_for_function("getComputedStyle(document.querySelector('.col-flyout')).opacity === '1'")
    wide = page.locator("#config-wide").bounding_box()
    page.mouse.move(wide["x"] + wide["width"] / 2, wide["y"] + wide["height"] / 2, steps=12)
    page.mouse.down()
    page.mouse.up()
    assert page.locator(".filters").is_visible()
    assert page.locator(".filters").bounding_box()["width"] > 400
    cfg = _saved_layout(page, prefix, lambda c, p: c.get(p + "layout_config_px", 0) > 400)
    assert cfg[prefix + "layout_config_collapsed"] is False and s.errors == []


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_a_double_click_on_the_folded_tab_opens_the_panel(new_page, base_url, screen):
    """The first click opens it at its saved width and the tab moves away, so
    the second does not fold it again. Mutation: drop ``.col-toggle
    { pointer-events: auto }`` from the folded rule -> red."""
    s, prefix = _folded(new_page, base_url, screen)
    page = s.page
    page.dblclick("#config-toggle")
    page.wait_for_timeout(200)
    assert page.locator(".filters").is_visible()
    cfg = _saved_layout(page, prefix, lambda c, p: c.get(p + "layout_config_collapsed") is False)
    assert cfg[prefix + "layout_config_collapsed"] is False and s.errors == []


# --- the query panel on the right --------------------------------------------------

PANEL_BOXES = """() => { const box = (q) => document.querySelector(q).getBoundingClientRect();
  const f = box(".filters"), r = box(".results"), d = box("#col-divider");
  return {filters: [f.left, f.right], results: [r.left, r.right], divider: (d.left + d.right) / 2,
          width: window.innerWidth}; }"""


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_the_panel_docked_right_sits_right_of_the_results_with_its_edge_between(new_page, base_url, screen):
    """Mutation: drop the ``form.dock-right .filters { grid-column: 3 }`` rule -> red."""
    s = _open(new_page, base_url, screen, layout_config_side="right")
    seen = s.page.evaluate(PANEL_BOXES)
    assert seen["results"][0] < seen["filters"][0], seen
    assert abs(seen["filters"][1] - seen["width"]) <= 1, seen
    assert abs(seen["divider"] - seen["filters"][0]) <= 6, seen
    assert s.errors == []


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_dragging_the_right_docked_edge_leftward_widens_the_panel(new_page, base_url, screen):
    """Mutation: measure the drag from the form's left edge whatever the side -> red."""
    prefix = "" if screen == "events" else screen + "_"
    s = _open(new_page, base_url, screen, layout_config_side="right")
    page = s.page
    before = page.locator(".filters").bounding_box()["width"]
    d = page.locator("#col-divider").bounding_box()
    x, y = d["x"] + d["width"] / 2, d["y"] + 40
    page.mouse.move(x, y)
    page.mouse.down()
    for step in range(1, 9):
        page.mouse.move(x - 10 * step, y)
    page.mouse.up()
    after = page.locator(".filters").bounding_box()["width"]
    # The edge follows the pointer: 80px left is 80px wider, not a jump to the widest.
    assert abs(after - (before + 80)) <= 12, (before, after)
    cfg = _saved_layout(page, prefix, lambda c, p: c.get(p + "layout_config_px", 0) > before + 60)
    assert cfg[prefix + "layout_config_px"] > before + 60 and s.errors == []


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_folded_on_the_right_the_tab_and_its_buttons_stay_on_screen(new_page, base_url, screen):
    """Mutation: drop the right-docked folded divider offset -> red."""
    prefix = "" if screen == "events" else screen + "_"
    s = _open(new_page, base_url, screen, layout_config_side="right", **{prefix + "layout_config_collapsed": True})
    page = s.page
    width = page.evaluate("window.innerWidth")
    tab = page.locator("#config-toggle").bounding_box()
    assert tab["x"] + tab["width"] <= width + 0.5 and tab["x"] + tab["width"] >= width - 4, (tab, width)
    page.mouse.move(tab["x"] + tab["width"] / 2, tab["y"] + tab["height"] / 2)
    page.wait_for_function("getComputedStyle(document.querySelector('.col-flyout')).opacity === '1'")
    fly = page.locator(".col-flyout").bounding_box()
    assert fly["x"] >= 0 and fly["x"] + fly["width"] <= tab["x"], (fly, tab)
    wide = page.locator("#config-wide").bounding_box()
    page.mouse.move(wide["x"] + wide["width"] / 2, wide["y"] + wide["height"] / 2, steps=12)
    page.mouse.down()
    page.mouse.up()
    seen = page.evaluate(PANEL_BOXES)
    assert seen["filters"][1] - seen["filters"][0] > 400 and seen["results"][1] <= seen["filters"][0] + 1, seen
    assert s.errors == []


def test_moving_the_panel_on_events_moves_it_on_funnel_and_retention(new_page, base_url):
    s = _open(new_page, base_url, "events")
    page = s.page
    page.hover("#col-divider", position={"x": 4, "y": 40})
    page.wait_for_function("getComputedStyle(document.querySelector('.col-flyout')).opacity === '1'")
    page.click("#config-side")
    assert "dock-right" in page.get_attribute("#f", "class")
    assert page.get_attribute("#config-side", "title") == "Move panel to the left"
    cfg = _saved_layout(page, "", lambda c, p: c.get("layout_config_side") == "right")
    assert cfg["layout_config_side"] == "right" and s.errors == []
    for screen in SCREENS:
        page.goto(f"{base_url}/{screen}")
        assert "dock-right" in page.get_attribute("#f", "class"), screen
    page.hover("#col-divider", position={"x": 4, "y": 40})
    page.wait_for_function("getComputedStyle(document.querySelector('.col-flyout')).opacity === '1'")
    page.click("#config-side")
    cfg = _saved_layout(page, "", lambda c, p: c.get("layout_config_side") == "left")
    assert cfg["layout_config_side"] == "left"
    assert "dock-right" not in page.get_attribute("#f", "class")


@pytest.mark.parametrize("side", ("left", "right"))
@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_the_panel_edge_resizes_and_folds_from_the_keyboard(new_page, base_url, screen, side):
    """Mutation: drop the side from the arrow's direction -> red on the right."""
    prefix = "" if screen == "events" else screen + "_"
    s = _open(new_page, base_url, screen, layout_config_side=side, **{prefix + "layout_config_px": 320})
    page = s.page
    page.focus("#col-divider")
    # Focus on the edge shows the width buttons, as hover does.
    page.wait_for_function("getComputedStyle(document.querySelector('.col-flyout')).opacity === '1'", timeout=2000)
    widen = "ArrowLeft" if side == "right" else "ArrowRight"
    narrow = "ArrowRight" if side == "right" else "ArrowLeft"
    width = lambda: round(page.locator(".filters").bounding_box()["width"])
    assert width() == 320
    page.keyboard.press(widen)
    assert width() == 336
    page.keyboard.press("Shift+" + narrow)
    assert width() == 272
    assert page.get_attribute("#col-divider", "aria-valuenow") == str(round(272 / page.evaluate("window.innerWidth") * 100))
    cfg = _saved_layout(page, prefix, lambda c, p: c.get(p + "layout_config_px") == 272)
    assert cfg[prefix + "layout_config_px"] == 272
    page.keyboard.press("Enter")
    assert page.locator(".filters").is_hidden()
    # Folded, the hairline is gone, so the tab must show where the focus is.
    assert page.evaluate("getComputedStyle(document.getElementById('config-toggle')).outlineStyle") == "solid"
    assert page.get_attribute("#col-divider", "aria-valuenow") == "0"
    assert page.get_attribute("#col-divider", "aria-valuetext") == "Folded"
    cfg = _saved_layout(page, prefix, lambda c, p: c.get(p + "layout_config_collapsed") is True)
    assert cfg[prefix + "layout_config_collapsed"] is True
    page.keyboard.press("Home")
    assert page.locator(".filters").is_visible()
    assert s.errors == []


EDGE_TAB_ORDER = ["col-divider", "config-toggle", "config-collapse", "config-default", "config-wide", "config-side"]
SEPARATOR = """() => { const sep = document.getElementById("col-divider");
  const panel = document.getElementById(sep.getAttribute("aria-controls"));
  return {children: sep.childElementCount,
    focusable: sep.querySelectorAll("button, a, input, select, textarea, [tabindex]").length,
    insideSeparator: [...document.querySelectorAll(".col-handle button")].filter((b) => b.closest('[role="separator"]')).length,
    controlsPanel: !!panel && panel.classList.contains("filters"),
    min: sep.getAttribute("aria-valuemin"), max: sep.getAttribute("aria-valuemax"), now: sep.getAttribute("aria-valuenow"),
    text: sep.getAttribute("aria-valuetext"), cap: String(Math.round(configColMax() / window.innerWidth * 100)),
    width: Math.round(document.querySelector(".filters").getBoundingClientRect().width),
    share: String(Math.round(document.querySelector(".filters").getBoundingClientRect().width / window.innerWidth * 100))}; }"""


@pytest.mark.parametrize("side", ("left", "right"))
@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_the_panel_edge_is_a_bare_separator_with_its_buttons_beside_it(new_page, base_url, screen, side):
    """The separator holds no buttons, its value is the panel's share of the window, and Tab
    goes separator, fold, then the width buttons. Mutations: put the handle back
    inside ``#col-divider``; drop its ``aria-controls``; stop setting
    ``aria-valuenow`` when folded; drop ``syncDividerValue()`` from
    ``setConfigWidth``; take the fold button out of the Tab order -> red."""
    prefix = "" if screen == "events" else screen + "_"
    s = _open(new_page, base_url, screen, layout_config_side=side, **{prefix + "layout_config_px": 320})
    page = s.page
    seen = page.evaluate(SEPARATOR)
    assert seen["children"] == 0 and seen["focusable"] == 0 and seen["insideSeparator"] == 0, seen
    assert seen["controlsPanel"], seen
    assert (seen["min"], seen["max"], seen["now"]) == ("0", seen["cap"], seen["share"]), seen
    assert seen["text"] == seen["share"] + "% of the window", seen
    assert seen["width"] == 320 and seen["now"] == "22", seen
    # Every way the width changes moves the value with it: arrow, drag, a width button, fold.
    page.focus("#col-divider")
    page.keyboard.press("ArrowLeft" if side == "right" else "ArrowRight")
    seen = page.evaluate(SEPARATOR)
    assert seen["width"] == 336 and seen["now"] == seen["share"] == "23", seen
    d = page.locator("#col-divider").bounding_box()
    x, y = d["x"] + d["width"] / 2, d["y"] + 40
    page.mouse.move(x, y)
    page.mouse.down()
    for step in range(1, 5):
        page.mouse.move(x + (10 * step if side == "left" else -10 * step), y)
    page.mouse.up()
    seen = page.evaluate(SEPARATOR)
    assert seen["now"] == seen["share"] and seen["width"] > 336, seen
    page.evaluate("document.getElementById('config-wide').click()")
    seen = page.evaluate(SEPARATOR)
    assert seen["now"] == seen["share"] and seen["width"] > 400, seen
    page.evaluate("document.getElementById('config-collapse').click()")
    seen = page.evaluate(SEPARATOR)
    assert (seen["now"], seen["text"]) == ("0", "Folded"), seen
    page.evaluate("document.getElementById('config-default').click()")
    seen = page.evaluate(SEPARATOR)
    assert seen["now"] == seen["share"] and seen["text"] == seen["share"] + "% of the window", seen
    # The Tab key, pressed for real, walks the edge in order.
    page.focus("#col-divider")
    order = [page.evaluate("document.activeElement.id")]
    for _ in EDGE_TAB_ORDER[1:]:
        page.keyboard.press("Tab")
        order.append(page.evaluate("document.activeElement.id"))
    assert order == EDGE_TAB_ORDER, order
    assert s.errors == []


CAPTURED_CURSOR = """() => { const t = window.__captured; return t ? getComputedStyle(t).cursor : "no capture"; }"""


@pytest.mark.parametrize("handle", ("#col-divider", "#config-toggle"))
@pytest.mark.parametrize("side", ("left", "right"))
def test_a_drag_shows_the_resize_cursor_from_the_strip_and_the_fold_button(new_page, base_url, side, handle):
    """A captured pointer wears the capturing element's cursor, so whatever
    takes the capture must say col-resize. Mutation: drop
    ``.col-edge.dragging { cursor: col-resize }`` -> red."""
    s = _open(new_page, base_url, "events", layout_config_side=side, layout_config_px=320)
    page = s.page
    page.evaluate("document.addEventListener('gotpointercapture', (e) => { window.__captured = e.target; }, true)")
    b = page.locator(handle).bounding_box()
    x, y = b["x"] + b["width"] / 2, b["y"] + (40 if handle == "#col-divider" else b["height"] / 2)
    page.mouse.move(x, y)
    page.mouse.down()
    sign = 1 if side == "left" else -1
    for step in range(1, 5):
        page.mouse.move(x + sign * 10 * step, y)
    # Past the floor, the pointer leaves the edge and only the capture decides the cursor.
    page.mouse.move(x - sign * 300, y)
    assert page.evaluate(CAPTURED_CURSOR) == "col-resize"
    page.mouse.up()
    assert s.errors == []


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_an_arrow_on_a_folded_panel_opens_it_from_its_saved_width(new_page, base_url, screen):
    """Mutation: take the step from the minimum width when folded -> red."""
    prefix = "" if screen == "events" else screen + "_"
    s = _open(new_page, base_url, screen, **{prefix + "layout_config_px": 480, prefix + "layout_config_collapsed": True})
    page = s.page
    page.focus("#col-divider")
    page.keyboard.press("ArrowRight")
    assert round(page.locator(".filters").bounding_box()["width"]) == 496
    cfg = _saved_layout(page, prefix, lambda c, p: c.get(p + "layout_config_px") == 496)
    assert cfg[prefix + "layout_config_px"] == 496 and cfg[prefix + "layout_config_collapsed"] is False
    assert s.errors == []


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_a_fold_straight_after_an_arrow_key_is_what_is_kept(new_page, base_url, screen):
    """Mutation: let the arrow's delayed save survive a later fold -> red."""
    prefix = "" if screen == "events" else screen + "_"
    s = _open(new_page, base_url, screen, **{prefix + "layout_config_px": 320})
    page = s.page
    sent = _layout_posts(page, prefix)
    page.focus("#col-divider")
    page.keyboard.press("ArrowRight")
    page.keyboard.press("Enter")
    # On the page's own clock, where the arrow's delay was set first and so ends first.
    page.evaluate("new Promise((done) => setTimeout(done, 800))")
    assert sent and sent[-1][prefix + "layout_config_collapsed"] is True, sent
    cfg = _saved_layout(page, prefix, lambda c, p: c.get(p + "layout_config_collapsed") is True)
    assert cfg[prefix + "layout_config_collapsed"] is True and s.errors == []


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_the_width_buttons_show_when_reached_by_the_tab_key(new_page, base_url, screen):
    """Mutation: drop the focus-visible rule that shows the flyout -> red."""
    s = _open(new_page, base_url, screen)
    page = s.page
    page.focus("#col-divider")
    for _ in range(6):
        if page.evaluate("document.activeElement.id") == "config-side":
            break
        page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.id") == "config-side"
    page.wait_for_function("getComputedStyle(document.querySelector('.col-flyout')).opacity === '1'", timeout=2000)
    page.keyboard.press("Enter")
    assert "dock-right" in page.get_attribute("#f", "class") and s.errors == []


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_a_side_switch_straight_after_an_arrow_key_keeps_the_new_width(new_page, base_url, screen):
    """Mutation: drop the pending width from a later layout save -> red."""
    prefix = "" if screen == "events" else screen + "_"
    s = _open(new_page, base_url, screen, **{prefix + "layout_config_px": 320})
    page = s.page
    page.focus("#col-divider")
    page.keyboard.press("ArrowRight")
    page.evaluate("document.getElementById('config-side').click()")
    cfg = _saved_layout(page, prefix, lambda c, p: c.get(p + "layout_config_px") == 336
                        and c.get("layout_config_side") == "right")
    assert cfg[prefix + "layout_config_px"] == 336 and cfg["layout_config_side"] == "right"
    assert s.errors == []


@pytest.mark.parametrize("screen", ("events",) + SCREENS)
def test_leaving_the_page_straight_after_an_arrow_key_keeps_the_new_width(new_page, base_url, screen):
    """Mutation: drop the pagehide flush -> red."""
    prefix = "" if screen == "events" else screen + "_"
    s = _open(new_page, base_url, screen, **{prefix + "layout_config_px": 320})
    page = s.page
    page.focus("#col-divider")
    page.keyboard.press("ArrowRight")
    page.goto(f"{base_url}/reports")
    cfg = _saved_layout(page, prefix, lambda c, p: c.get(p + "layout_config_px") == 336)
    assert cfg[prefix + "layout_config_px"] == 336
