"""Saved reports in a real browser: the strip on Events and the Reports page.

The warehouse is never asked: Save, Open and Revert are the app's own file,
and the one Run (the walk's last step, because a line's colour can only be
picked once a chart is drawn) is answered by hand. The reports file is each
test's own.

Mutations that must fail:

- the strip stops asking the server after a change (``reportStrip.check()``
  dropped from ``scheduleEstimate``):
  ``test_the_strip_says_not_saved_then_saved_then_unsaved_changes``;
- Enter in the name field is left to the form (its ``keydown`` branch dropped):
  ``test_the_name_is_typed_before_the_first_save_and_renames_at_once_after``;
- a disabled action can be picked (``fcMenu`` ``pick``):
  ``test_the_menu_by_mouse_disables_what_cannot_apply``;
- Tab leaves the list open, or the list takes room in the page:
  ``test_the_menu_by_keyboard``;
- the question is answered for the user (``fcAskThenPost`` posts ``force``
  straight away): ``test_opening_over_unsaved_changes_asks_in_the_page``;
- the toast's Undo is not a control (``has-action`` dropped):
  ``test_delete_from_the_list_acts_at_once_and_undo_brings_it_back``;
- a control changes the form without the strip hearing of it (the listeners
  under every control dropped from ``fcReportStrip``, with the ``exact`` call):
  ``test_every_kind_of_control_on_events_marks_the_report_changed``;
- the strip or the question stays pinned in a narrow window, or the name runs
  off its side: ``test_the_strip_is_two_fixed_rows_when_narrow``;
- the strip stops keeping the page's working copy (``saveUrl`` dropped):
  ``test_an_edit_is_kept_through_a_reload``;
- a link away does not wait for the form to be kept (``leaveBy``):
  ``test_an_edit_left_by_the_rail_is_kept_and_asked_about``;
- a reload while a field is still being typed in loses the edit (the ``pagehide`` flush):
  ``test_an_edit_reloaded_at_once_is_kept``;
- the ring on a failed toast is squeezed when the toast wraps:
  ``test_the_mark_on_a_failed_toast_stays_round_when_the_toast_wraps``;
- the page stops sending the report it shows with its autosave (``keep`` in
  ``fcReportStrip``):
  ``test_a_tab_left_behind_is_told_and_does_not_write_over_the_open_report``.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from factcat_app import prefs as prefs_mod
from factcat_app import reports
from factcat_app.config import load, save

from .combo import pick
from .test_volume_pane import MAPPING, _open, _run_answer, _volume_answer

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

# Typed dates in the current year, so the list never has to name the year.
START, END = f"{date.today().year}-01-05", f"{date.today().year}-01-11"
TITLE = "Unique account_id · signup_completed · Last 7 days"
STRIP = """() => ({
  name: document.getElementById("report-name").value,
  placeholder: document.getElementById("report-name").placeholder,
  state: document.getElementById("report-state").textContent,
  changed: document.getElementById("report-state").classList.contains("changed"),
  save: !document.getElementById("report-save").disabled,
  id: document.getElementById("report-strip").dataset.id,
  off: [...document.querySelectorAll('#report-menu [role="option"]')]
    .filter((o) => o.getAttribute("aria-disabled") === "true").map((o) => o.dataset.action),
  open: !document.getElementById("report-menu").hidden,
  focus: document.activeElement.id,
  active: (document.querySelector("#report-menu li.active") || {dataset: {}}).dataset.action || "",
})"""


def _strip(page) -> dict:
    return page.evaluate(STRIP)


def _wait_state(page, text: str) -> None:
    page.wait_for_function(
        "(t) => document.getElementById('report-state').textContent.startsWith(t)", arg=text
    )


def _said(page, text: str) -> None:
    """The message was shown. "Saved"-style ones leave the screen after a moment, but keep their text."""
    page.wait_for_function("""(text) => { const el = document.getElementById("status");
      return !el.hidden && el.textContent === text; }""", arg=text)


def _settle(page) -> None:
    """Past the page's debounce, so the strip has asked about the form as it stands."""
    page.wait_for_timeout(900)


def _stored() -> list[dict]:
    path = reports.reports_path()
    # The app saves from this process: under its lock, no read meets a file being swapped.
    with reports._lock:
        return json.loads(path.read_text(encoding="utf-8"))["reports"] if path.exists() else []


def _events(new_page, base_url, mapping=None):
    ev = _open(new_page, base_url, mapping)
    ev.dialogs = []
    ev.page.on("dialog", lambda d: (ev.dialogs.append(d.message), d.dismiss()))
    _settle(ev.page)
    return ev


def _seed() -> dict[str, str]:
    """Three saved reports, and Events left showing the second with a change."""
    save(MAPPING)
    ids = {}
    ids["black"] = reports.save_current(
        "events",
        {**MAPPING, "range_mode": "custom", "custom_kind": "absolute", "start_date": START,
         "end_date": END, "chart_title": "Black Friday", "chart_title_locked": True},
        "Black Friday week",
    )["id"]
    ids["funnel"] = reports.save_current("funnel", {"funnel_window_days": 14}, "Trial to paid")["id"]
    ids["weekly"] = reports.save_current(
        "events",
        {**MAPPING, "grain": "week", "range_n": 12, "range_unit": "week", "chart_title": "Weekly",
         "chart_title_locked": True},
        "Weekly signups by plan",
        as_new=True,
    )["id"]
    # An hour apart, oldest first, so "newest save first" has an order to show.
    path = reports.reports_path()
    data = json.loads(path.read_text(encoding="utf-8"))
    for i, report in enumerate(data["reports"]):
        report["saved_at"] = (datetime.now(timezone.utc) - timedelta(hours=3 - i)).isoformat(timespec="seconds")
    path.write_text(json.dumps(data), encoding="utf-8")
    return ids


def _list(new_page, base_url):
    page = new_page(viewport={"width": 1440, "height": 900})
    page.fc_errors, page.fc_dialogs, page.fc_runs = [], [], []
    page.on("pageerror", lambda e: page.fc_errors.append(str(e)))
    page.on("dialog", lambda d: (page.fc_dialogs.append(d.message), d.dismiss()))
    page.on("request", lambda r: page.fc_runs.append(r.url) if r.url.endswith("/run") else None)
    page.route("**/api/event_values", lambda r: r.fulfill(
        status=200, content_type="application/json", body=json.dumps({"ok": True, "values": []})))
    page.route("**/api/columns", lambda r: r.fulfill(
        status=200, content_type="application/json", body=json.dumps({"ok": True, "columns": []})))
    page.route("**/api/estimate", lambda r: r.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "bytes": None, "cap": None, "over_cap": False, "supported": False})))
    page.route("**/api/sql", lambda r: r.fulfill(
        status=200, content_type="application/json", body=json.dumps({"ok": True, "sql": "SELECT 1"})))
    page.goto(base_url + "/reports")
    page.wait_for_load_state("load")
    return page


def _run_writes_the_form(page) -> None:
    """Answer Run by hand, and keep the form as the server's Run does."""
    def run(route):
        save(json.loads(route.request.post_data))
        route.fulfill(status=200, content_type="application/json", body=json.dumps(_run_answer()))

    page.route("**/api/run", run)
    page.route("**/api/volume", lambda r: r.fulfill(
        status=200, content_type="application/json", body=json.dumps(_volume_answer())))


def _run(page) -> None:
    page.click("#run")
    page.wait_for_function("document.getElementById('run').textContent === 'Run'")
    page.wait_for_selector("#chart:not([hidden])")


def _chips(page) -> dict[str, str]:
    return page.evaluate("""() => Object.fromEntries([...document.querySelectorAll(".report-chip")].map(
      (c) => [c.closest("tr").dataset.name, c.textContent]))""")


def _names(page) -> list[str]:
    return page.evaluate("""() => [...document.querySelectorAll("#reports-list tbody tr")]
      .filter((tr) => !tr.hidden).map((tr) => tr.querySelector(".report-open, .report-rename").textContent.trim())""")


def _row(page, name: str) -> str:
    return f'#reports-list tbody tr[data-name="{name}"]'


# --- the strip on Events ------------------------------------------------------


def test_the_strip_says_not_saved_then_saved_then_unsaved_changes(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    first = _strip(page)
    assert (first["state"], first["save"], first["name"], first["placeholder"]) == ("Not saved", True, "", TITLE)
    assert first["off"] == ["save-as", "revert", "rename", "duplicate", "delete"]

    page.select_option("#chart_type", "bar")
    page.click("#report-save")
    _wait_state(page, "Saved ")
    saved = _strip(page)
    assert saved["save"] is False and saved["name"] == TITLE and saved["off"] == ["revert"]
    # Save took the form on the page, with no Run: the file has what the page showed.
    assert ev.run_calls == []
    stored = _stored()
    assert [(r["name"], r["form"]["chart_type"], r["form"]["range_n"]) for r in stored] == [(TITLE, "bar", "7")]
    assert load()["chart_type"] == "bar" and load()["open_report_events"] == stored[0]["id"]

    page.select_option("#chart_type", "line")
    _wait_state(page, "Unsaved changes")
    changed = _strip(page)
    assert changed["save"] is True and changed["changed"] is True and changed["off"] == []
    # The page's working copy has the edit; the saved report does not.
    assert load()["chart_type"] == "line" and _stored()[0]["form"]["chart_type"] == "bar"

    page.select_option("#chart_type", "bar")
    _wait_state(page, "Saved ")
    assert _strip(page)["save"] is False

    # A reload renders the same state on the server, and the page agrees once it has asked.
    page.reload()
    page.wait_for_load_state("load")
    assert page.inner_text("#report-state").startswith("Saved ")
    _settle(page)
    again = _strip(page)
    assert again["state"].startswith("Saved ") and again["save"] is False and again["name"] == TITLE
    assert ev.errors == [] and ev.dialogs == []


def test_an_edit_is_kept_through_a_reload(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    mapping = {k: v for k, v in load().items() if k in ("table", "project", "entity", "event_names", "columns")}
    page.click("#report-save")
    _wait_state(page, "Saved ")
    page.select_option("#grain", "week")
    _wait_state(page, "Unsaved changes")
    page.reload()
    page.wait_for_load_state("load")
    assert page.inner_text("#report-state") == "Unsaved changes" and page.input_value("#grain") == "week"
    _settle(page)
    assert _strip(page)["state"] == "Unsaved changes" and _stored()[0]["form"]["grain"] == "day"
    # The page posts its hidden mapping inputs with every form; none of them is kept.
    assert {k: v for k, v in load().items() if k in mapping} == mapping
    assert ev.run_calls == [] and ev.errors == []


def test_an_edit_reloaded_at_once_is_kept(new_page, base_url):
    """The file, whatever the page shows; test_reload_keeps_edit.py holds what it shows."""
    ev = _events(new_page, base_url)
    page = ev.page
    # Typed and not yet left: no change event, so only the page's going sends it.
    page.type("#chart-title", "Typed and reloaded", delay=0)
    page.reload()
    page.wait_for_load_state("load")
    for _ in range(30):
        if load()["chart_title"].endswith("Typed and reloaded"):
            break
        page.wait_for_timeout(100)
    assert load()["chart_title"].endswith("Typed and reloaded") and load()["chart_title_locked"] is True
    assert load()["table"] == MAPPING["table"]
    # A page that loaded before the write landed does not write its older form back.
    _settle(page)
    assert load()["chart_title"].endswith("Typed and reloaded")
    page.reload()
    page.wait_for_load_state("load")
    assert page.input_value("#chart-title").endswith("Typed and reloaded") and ev.errors == []


def test_a_tab_left_behind_is_told_and_does_not_write_over_the_open_report(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    page.click("#report-save")
    _wait_state(page, "Saved ")
    shown = _strip(page)["id"]
    # Another tab saves a second report, which is now the one open on Events.
    other = reports.save_current("events", {**MAPPING, "grain": "month"}, "Elsewhere", as_new=True)
    page.select_option("#grain", "week")
    page.wait_for_function("() => document.getElementById('status').classList.contains('fail')")
    page.locator("#status").wait_for()  # it fades in: no text until then
    assert page.inner_text("#status") == reports.MOVED_ON
    assert load()["grain"] == "month" and load()["open_report_events"] == other["id"] != shown
    # Reloaded, the tab shows what is open and keeps its edits again.
    page.reload()
    page.wait_for_load_state("load")
    _settle(page)
    assert _strip(page)["id"] == other["id"] and page.input_value("#grain") == "month"
    page.select_option("#grain", "week")
    # The autosave is debounced; on a busy machine it can land after any fixed wait.
    for _ in range(50):
        if load()["grain"] == "week":
            break
        page.wait_for_timeout(100)
    assert load()["grain"] == "week" and load()["open_report_events"] == other["id"]
    assert not page.evaluate("() => document.getElementById('status').classList.contains('fail')")
    assert ev.errors == []


def test_saved_stays_saved_through_run_and_reload(new_page, base_url):
    """Run writes the page's own spelling of the form; that is not a change."""
    ev = _events(new_page, base_url)
    page = ev.page
    _run_writes_the_form(page)
    page.click("#report-save")
    _wait_state(page, "Saved ")
    for _ in range(2):
        page.reload()
        page.wait_for_load_state("load")
        assert page.inner_text("#report-state").startswith("Saved ")
        _settle(page)
        assert _strip(page)["state"].startswith("Saved ") and _strip(page)["save"] is False
        _run(page)
        _settle(page)
        assert _strip(page)["state"].startswith("Saved ")
    page.goto(base_url + "/reports")
    assert _chips(page) == {TITLE: "open"}
    assert ev.errors == [] and ev.dialogs == []


def test_the_name_is_typed_before_the_first_save_and_renames_at_once_after(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    page.fill("#report-name", "Weekly signups by plan")
    page.press("#report-name", "Enter")
    page.wait_for_timeout(300)
    # Naming is not saving, and Enter in the name is not Run.
    assert _stored() == [] and ev.run_calls == [] and _strip(page)["state"] == "Not saved"
    page.click("#report-save")
    _wait_state(page, "Saved ")
    assert [r["name"] for r in _stored()] == ["Weekly signups by plan"]
    when = _stored()[0]["saved_at"]

    page.fill("#report-name", "Signups, weekly")
    page.press("#report-name", "Enter")
    page.wait_for_function("document.getElementById('report-strip').dataset.name === 'Signups, weekly'")
    _settle(page)
    renamed = _strip(page)
    assert renamed["state"].startswith("Saved ") and renamed["save"] is False
    assert [(r["name"], r["saved_at"]) for r in _stored()] == [("Signups, weekly", when)]

    page.fill("#report-name", "   ")
    page.press("#report-name", "Tab")
    page.wait_for_function("document.getElementById('report-name').value !== '   '")
    assert _strip(page)["name"] == TITLE and _stored()[0]["name"] == TITLE
    assert ev.run_calls == [] and ev.errors == [] and ev.dialogs == []


def test_the_menu_by_mouse_disables_what_cannot_apply(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    page.click("#report-menu-btn")
    assert _strip(page)["open"] is True
    page.click('#report-menu [data-action="delete"]', force=True)
    page.click('#report-menu [data-action="duplicate"]', force=True)
    assert _strip(page)["open"] is True and _stored() == []
    page.mouse.click(700, 500)
    assert _strip(page)["open"] is False

    page.click("#report-save")
    _wait_state(page, "Saved ")
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="duplicate"]')
    page.wait_for_function("document.getElementById('status').textContent.includes('Duplicated')")
    assert [r["name"] for r in _stored()] == [TITLE, TITLE + " (copy)"]
    assert _strip(page)["name"] == TITLE and _strip(page)["open"] is False

    saved_id = _strip(page)["id"]
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="delete"]')
    _wait_state(page, "Not saved")
    assert [r["name"] for r in _stored()] == [TITLE + " (copy)"]
    # The form stays on the page, as a report that is not saved.
    gone = _strip(page)
    assert gone["save"] is True and gone["id"] == "" and gone["name"] == "" and gone["placeholder"] == TITLE
    assert page.evaluate("payload().series[0].event") == "signup_completed"
    page.locator("#status").wait_for()  # it fades in: no text until then
    assert page.inner_text("#status").startswith('Deleted "' + TITLE + '".')
    page.click("#status button")
    _wait_state(page, "Saved ")
    assert _strip(page)["id"] == saved_id and [r["id"] for r in _stored()][0] == saved_id
    assert ev.errors == [] and ev.dialogs == []


def test_the_menu_by_keyboard(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    page.click("#report-save")
    _wait_state(page, "Saved ")
    places = """() => ["#report-save", "#report-menu-btn", ".results-toolbar"].map((s) => {
      const b = document.querySelector(s).getBoundingClientRect(); return [b.left, b.top, b.bottom]; })"""
    before = page.evaluate(places)

    page.focus("#report-menu-btn")
    page.keyboard.press("ArrowDown")
    opened = _strip(page)
    assert opened["open"] is True and opened["focus"] == "report-menu" and opened["active"] == "save-as"
    # Over the page, not in it: under its button, and nothing beside or below it has moved.
    assert page.evaluate(places) == before
    assert page.evaluate("document.getElementById('report-menu').getBoundingClientRect().top") >= before[1][2]
    page.keyboard.press("ArrowDown")
    # Revert cannot apply to an unchanged report, so the arrows pass over it.
    assert _strip(page)["active"] == "rename"
    page.keyboard.press("End")
    assert _strip(page)["active"] == "new"
    page.keyboard.press("Home")
    assert _strip(page)["active"] == "save-as"
    page.keyboard.press("Escape")
    closed = _strip(page)
    assert closed["open"] is False and closed["focus"] == "report-menu-btn"

    page.keyboard.press("Enter")
    assert _strip(page)["open"] is True
    page.keyboard.press("Tab")
    assert _strip(page)["open"] is False

    first = _strip(page)["id"]
    page.focus("#report-menu-btn")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    page.wait_for_function("(id) => document.getElementById('report-strip').dataset.id !== id", arg=first)
    assert len(_stored()) == 2 and _strip(page)["id"] == _stored()[1]["id"]
    assert _strip(page)["focus"] == "report-name"
    assert ev.run_calls == [] and ev.errors == [] and ev.dialogs == []


def test_revert_puts_the_saved_form_back(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    page.click("#report-save")
    _wait_state(page, "Saved ")
    page.select_option("#grain", "week")
    _wait_state(page, "Unsaved changes")
    page.click("#report-menu-btn")
    assert page.inner_text("#report-revert-when") != ""
    with page.expect_navigation():
        page.click('#report-menu [data-action="revert"]')
    page.wait_for_load_state("load")
    _settle(page)
    assert page.input_value("#grain") == "day" and _strip(page)["state"].startswith("Saved ")
    assert ev.run_calls == [] and ev.dialogs == []


def test_new_report_asks_in_the_page_before_it_replaces_changes(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    page.fill("#report-name", "Daily signups")
    page.click("#report-save")
    _wait_state(page, "Saved ")
    page.select_option("#grain", "week")
    _wait_state(page, "Unsaved changes")

    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="new"]')
    page.wait_for_selector("#report-ask .callout:not([hidden])")
    asked = page.inner_text("#report-ask .callout")
    assert '"Daily signups" has unsaved changes. A new report replaces them.' in " ".join(asked.split())
    assert page.evaluate("[...document.querySelectorAll('#report-ask button')].map((b) => b.textContent)") == [
        "Save, then start new", "Start new without saving", "Cancel"]
    assert page.evaluate("document.activeElement.textContent") == "Save, then start new"
    page.click("#report-ask button.linkish")
    assert page.is_hidden("#report-ask .callout") and page.input_value("#grain") == "week"
    assert load()["open_report_events"] == _stored()[0]["id"]

    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="new"]')
    with page.expect_navigation():
        page.click("#report-ask button.secondary")
    page.wait_for_load_state("load")
    _settle(page)
    blank = _strip(page)
    assert blank["state"] == "Not saved" and blank["name"] == "" and blank["id"] == ""
    assert page.input_value("#grain") == "day" and load()["series"] == []
    assert _stored()[0]["form"]["grain"] == "day"

    # A blank page has nothing to lose: no question.
    page.click("#report-menu-btn")
    with page.expect_navigation():
        page.click('#report-menu [data-action="new"]')
    page.wait_for_load_state("load")
    assert ev.run_calls == [] and ev.errors == [] and ev.dialogs == []


def test_the_strip_fits_a_narrow_window(new_page, base_url):
    ev = _open(new_page, base_url)
    page = ev.page
    page.set_viewport_size({"width": 390, "height": 800})
    page.fill("#report-name", "A report with a name that is long enough to need the whole width of a phone")
    page.click("#report-menu-btn")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    box = page.evaluate("(() => { const r = document.getElementById('report-menu').getBoundingClientRect(); return [r.left, r.right]; })()")
    assert box[0] >= 0 and box[1] <= 390


# --- the Reports page -----------------------------------------------------------


def test_the_list_sorts_searches_and_filters(new_page, base_url):
    _seed()
    page = _list(new_page, base_url)
    assert _names(page) == ["Weekly signups by plan", "Trial to paid", "Black Friday week"]
    cells = page.evaluate("""() => [...document.querySelectorAll("#reports-list tbody tr")].map(
      (tr) => [...tr.cells].slice(0, 3).map((td) => td.textContent.replace(/\\s+/g, " ").trim()))""")
    assert cells == [
        ["Weekly signups by plan open", "Events", "Last 12 weeks"],
        ["Trial to paid open", "Funnel", "Last 30 days"],
        ["Black Friday week", "Events", "5 Jan to 11 Jan · fixed dates"],
    ]
    page.click('th[data-sort="name"] button')
    assert _names(page) == ["Black Friday week", "Trial to paid", "Weekly signups by plan"]
    assert page.get_attribute('th[data-sort="name"]', "aria-sort") == "ascending"
    assert page.get_attribute('th[data-sort="saved"]', "aria-sort") == "none"
    page.click('th[data-sort="name"] button')
    assert _names(page) == ["Weekly signups by plan", "Trial to paid", "Black Friday week"]
    page.click('th[data-sort="kind"] button')
    assert _names(page)[-1] == "Trial to paid"
    page.click('th[data-sort="saved"] button')
    assert _names(page) == ["Weekly signups by plan", "Trial to paid", "Black Friday week"]

    page.fill("#reports-search", "FRIDAY")
    assert _names(page) == ["Black Friday week"]
    page.fill("#reports-search", "nothing like it")
    assert _names(page) == [] and page.is_visible("#reports-none")
    page.fill("#reports-search", "")
    page.select_option("#reports-kind", "funnel")
    assert _names(page) == ["Trial to paid"]
    page.select_option("#reports-kind", "")
    assert len(_names(page)) == 3 and page.is_hidden("#reports-none")
    assert page.fc_errors == []


def test_opening_a_report_puts_it_on_its_page_and_runs_nothing(new_page, base_url):
    ids = _seed()
    page = _list(new_page, base_url)
    with page.expect_navigation():
        page.click(_row(page, "Black Friday week") + " .report-open")
    page.wait_for_load_state("load")
    _settle(page)
    assert page.url == base_url + "/events"
    assert page.input_value("#start_date") == START and page.input_value("#chart-title") == "Black Friday"
    shown = _strip(page)
    assert shown["name"] == "Black Friday week" and shown["state"].startswith("Saved ") and shown["id"] == ids["black"]
    assert page.fc_runs == [] and page.is_visible("#chart-empty")
    assert load()["table"] == MAPPING["table"]
    assert page.fc_errors == [] and page.fc_dialogs == []


def test_a_hand_made_report_opens_as_saved_and_stays_so_after_run(new_page, base_url):
    """A stored form spelt another way than the page spells it is still that report."""
    _seed()
    reports.save_current(
        "events",
        {"event_value": "signup_completed", "measure": "total", "breakdown_column": "plan", "grain": "week",
         "range_mode": "last", "range_n": 12, "range_unit": "week",
         "filters": [{"column": "plan", "value": "pro"}]},
        "Hand made", as_new=True,
    )
    reports.new_report("events", force=True)
    page = _list(new_page, base_url)
    _run_writes_the_form(page)
    with page.expect_navigation():
        page.click(_row(page, "Hand made") + " .report-open")
    page.wait_for_load_state("load")
    _settle(page)
    assert _strip(page)["state"].startswith("Saved ")
    _run(page)
    _settle(page)
    assert _strip(page)["state"].startswith("Saved ") and load()["series"][0]["event"] == "signup_completed"
    page.reload()
    page.wait_for_load_state("load")
    assert page.inner_text("#report-state").startswith("Saved ")
    _settle(page)
    assert _strip(page)["state"].startswith("Saved ")
    page.goto(base_url + "/reports")
    assert _chips(page)["Hand made"] == "open"
    # Nothing was changed, so nothing is asked.
    with page.expect_navigation():
        page.click(_row(page, "Black Friday week") + " .report-open")
    assert page.url == base_url + "/events" and page.fc_errors == [] and page.fc_dialogs == []


def test_an_edit_left_by_the_rail_is_kept_and_asked_about(new_page, base_url):
    """Change the range, leave at once by the rail, open another report: asked first."""
    ids = _seed()
    page = _list(new_page, base_url)
    page.goto(base_url + "/events")
    page.wait_for_load_state("load")
    _settle(page)
    assert _strip(page)["state"].startswith("Saved ")
    # Typed, then the link at once: inside the page's debounce, and no change event before the click.
    page.fill("#chart-title", "Typed, then left")
    with page.expect_navigation():
        page.click('.rail a[href="/reports"]')
    page.wait_for_load_state("load")
    assert load()["chart_title"] == "Typed, then left" and load()["open_report_events"] == ids["weekly"]
    assert _chips(page)["Weekly signups by plan"] == "open · unsaved changes"
    page.click(_row(page, "Black Friday week") + " .report-open")
    page.wait_for_selector("#report-ask .callout:not([hidden])")
    assert '"Weekly signups by plan" has unsaved changes.' in page.inner_text("#report-ask .callout")
    assert page.url == base_url + "/reports" and load()["chart_title"] == "Typed, then left"
    assert next(r for r in _stored() if r["id"] == ids["weekly"])["form"]["chart_title"] == "Weekly"
    assert page.fc_runs == [] and page.fc_errors == [] and page.fc_dialogs == []


def test_opening_over_unsaved_changes_asks_in_the_page(new_page, base_url):
    ids = _seed()
    save({"chart_type": "bar"})
    page = _list(new_page, base_url)
    assert page.inner_text(_row(page, "Weekly signups by plan") + " .report-chip") == "open · unsaved changes"
    page.click(_row(page, "Black Friday week") + " .report-open")
    page.wait_for_selector("#report-ask .callout:not([hidden])")
    asked = " ".join(page.inner_text("#report-ask .callout").split())
    assert '"Weekly signups by plan" has unsaved changes. Opening "Black Friday week" replaces them.' in asked
    assert page.evaluate("[...document.querySelectorAll('#report-ask button')].map((b) => b.textContent)") == [
        "Save, then open", "Open without saving", "Cancel"]
    assert "asked" in page.get_attribute(_row(page, "Black Friday week"), "class")
    assert page.url == base_url + "/reports" and load()["open_report_events"] == ids["weekly"]

    page.click("#report-ask button.linkish")
    assert page.is_hidden("#report-ask .callout") and load()["open_report_events"] == ids["weekly"]
    assert not page.get_attribute(_row(page, "Black Friday week"), "class")

    page.click(_row(page, "Black Friday week") + " .report-open")
    with page.expect_navigation():
        page.click("#report-ask button:not(.secondary):not(.linkish)")
    page.wait_for_load_state("load")
    assert page.url == base_url + "/events" and load()["open_report_events"] == ids["black"]
    weekly = next(r for r in _stored() if r["id"] == ids["weekly"])
    assert weekly["form"]["chart_type"] == "bar"
    assert page.fc_runs == [] and page.fc_dialogs == []


def test_delete_from_the_list_acts_at_once_and_undo_brings_it_back(new_page, base_url):
    ids = _seed()
    page = _list(new_page, base_url)
    row = _row(page, "Black Friday week")
    page.click(row + " .report-menu-btn")
    assert page.evaluate("""(sel) => [...document.querySelector(sel).querySelectorAll('[role="option"]')]
      .map((o) => o.textContent.trim())""", row) == ["Rename", "Duplicate", "Delete"]
    page.click(row + ' [data-action="delete"]')
    page.wait_for_selector(row, state="detached")
    assert _names(page) == ["Weekly signups by plan", "Trial to paid"]
    assert ids["black"] not in [r["id"] for r in _stored()]
    page.wait_for_selector("#status button")
    assert page.inner_text("#status").startswith('Deleted "Black Friday week".')
    # The offer stays for as long as the page is open.
    page.wait_for_timeout(2500)
    assert page.is_visible("#status button")
    with page.expect_navigation():
        page.click("#status button")
    page.wait_for_load_state("load")
    assert _names(page) == ["Weekly signups by plan", "Trial to paid", "Black Friday week"]
    assert [r["id"] for r in _stored()][0] == ids["black"]
    assert page.fc_errors == [] and page.fc_dialogs == []


def test_rename_and_duplicate_from_the_row_menu(new_page, base_url):
    ids = _seed()
    page = _list(new_page, base_url)
    page.click(_row(page, "Trial to paid") + " .report-menu-btn")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    page.wait_for_selector(".report-rename")
    page.fill(".report-rename", "Trial to paid, 14 days")
    page.keyboard.press("Enter")
    page.wait_for_selector(_row(page, "Trial to paid, 14 days") + " .report-open")
    assert next(r["name"] for r in _stored() if r["id"] == ids["funnel"]) == "Trial to paid, 14 days"

    page.click(_row(page, "Trial to paid, 14 days") + " .report-menu-btn")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    page.fill(".report-rename", "never kept")
    page.keyboard.press("Escape")
    assert _names(page)[1] == "Trial to paid, 14 days" and len(_stored()) == 3

    page.click(_row(page, "Weekly signups by plan") + " .report-menu-btn")
    with page.expect_navigation():
        page.click(_row(page, "Weekly signups by plan") + ' [data-action="duplicate"]')
    page.wait_for_load_state("load")
    assert "Weekly signups by plan (copy)" in _names(page)
    # The same word for it as on Events.
    _said(page, 'Duplicated as "Weekly signups by plan (copy)"')

    # The copy is its own report, and the screen still shows the original.
    chips = page.evaluate("""() => [...document.querySelectorAll(".report-chip")].map(
      (c) => c.closest("tr").dataset.name)""")
    assert chips == ["Weekly signups by plan", "Trial to paid, 14 days"]
    assert page.fc_errors == [] and page.fc_dialogs == []


def test_nothing_saved_yet_is_two_lines_under_one_cat(new_page, base_url):
    save(MAPPING)
    page = _list(new_page, base_url)
    assert page.inner_text("#reports-empty").split("\n")[0] == "No saved reports yet."
    assert page.locator("main img").count() == 1 and page.locator("#reports-empty img.cat-disc").count() == 1
    assert page.locator("#reports-list").count() == 0
    assert page.locator("#reports-search").count() == 0
    assert page.get_attribute(".rail-reports a:first-child", "href") == "/reports"
    assert "active" in page.get_attribute(".rail-reports a:first-child", "class")
    assert page.fc_errors == []


def test_deleting_the_last_report_shows_the_empty_state(new_page, base_url):
    save(MAPPING)
    reports.save_current("events", MAPPING, "Only one")
    page = _list(new_page, base_url)
    page.click(_row(page, "Only one") + " .report-menu-btn")
    page.click(_row(page, "Only one") + ' [data-action="delete"]')
    page.wait_for_selector("#reports-empty:not([hidden])")
    # The toast fades in after the list has gone.
    page.wait_for_selector("#status button", state="visible")
    assert page.is_hidden("#reports-list")
    assert page.fc_errors == []


# --- layout, focus and contrast ---------------------------------------------------

LONG = "A report name that runs to one hundred and twenty characters so that it cannot fit and must be cut with an ellipsis x"[:120].ljust(120, "x")
BOXES = """() => { const r = (s) => { const b = document.querySelector(s).getBoundingClientRect();
    return {top: b.top, bottom: b.bottom, left: b.left, right: b.right, height: b.height}; };
  return {strip: r("#report-strip"), toolbar: r(".results-toolbar"), name: r("#report-name"),
    state: r("#report-state"), save: r("#report-save"), menu: r("#report-menu-btn"),
    chart: r(".pane-chart"), results: r(".results"),
    overflow: document.documentElement.scrollWidth > window.innerWidth,
    sideways: document.querySelector(".results").scrollWidth > document.querySelector(".results").clientWidth}; }"""


def _states(page):
    """The strip in each of its states, a long name among them, as boxes."""
    seen = {"not saved": page.evaluate(BOXES)}
    page.fill("#report-name", LONG)
    seen["long name, typing"] = page.evaluate(BOXES)
    page.click("#report-save")
    _wait_state(page, "Saved ")
    seen["saved"] = page.evaluate(BOXES)
    page.select_option("#chart_type", "bar")
    _wait_state(page, "Unsaved changes")
    seen["changed"] = page.evaluate(BOXES)
    return seen


@pytest.mark.parametrize("width", [1440, 900])
def test_the_strip_is_one_row_and_never_moves_the_toolbar(new_page, base_url, width):
    ev = _events(new_page, base_url)
    page = ev.page
    page.set_viewport_size({"width": width, "height": 900})
    _settle(page)
    seen = _states(page)
    first = seen["not saved"]
    for name, box in seen.items():
        assert box["toolbar"]["top"] == first["toolbar"]["top"], name
        assert box["chart"]["top"] == first["chart"]["top"], name
        assert box["strip"]["height"] == first["strip"]["height"], name
        # One row: the state sits beside the name, never under it.
        assert box["state"]["left"] >= box["name"]["right"] and box["state"]["top"] < box["name"]["bottom"], name
        assert box["save"]["left"] > box["state"]["right"] and not box["overflow"], name
    assert page.evaluate("(() => { const n = document.getElementById('report-name'); return [n.title, n.scrollWidth > n.clientWidth]; })()") == [LONG, True]
    assert ev.errors == []


def test_the_strip_is_two_fixed_rows_when_narrow(new_page, base_url):
    ev = _open(new_page, base_url, {**MAPPING, "layout_config_collapsed": True})
    page = ev.page
    page.set_viewport_size({"width": 390, "height": 800})
    _settle(page)
    seen = _states(page)
    first = seen["not saved"]
    for name, box in seen.items():
        assert box["toolbar"]["top"] == first["toolbar"]["top"] and box["strip"]["height"] == first["strip"]["height"], name
        assert box["state"]["top"] >= box["name"]["bottom"] - 1 and not box["overflow"], name
        assert not box["sideways"], name
        assert box["save"]["right"] <= 390 and box["menu"]["right"] <= 390, name
    # Scrolled, only the toolbar stays pinned, as it did before there was a strip.
    page.evaluate("""() => { const tall = document.createElement("div"); tall.style.height = "3000px";
      document.querySelector(".results").appendChild(tall); document.querySelector(".results").scrollTop = 1200; }""")
    pinned = page.evaluate(BOXES)
    assert pinned["strip"]["bottom"] <= pinned["results"]["top"]
    assert pinned["toolbar"]["top"] == pinned["results"]["top"]
    assert pinned["toolbar"]["height"] == first["toolbar"]["height"] <= 216
    assert ev.errors == []


def test_the_mark_on_a_failed_toast_stays_round_when_the_toast_wraps(new_page, base_url):
    """Mutation: let the ring shrink again (``flex: none`` off ``.save-toast.fail::before``)."""
    ev = _open(new_page, base_url, {**MAPPING, "layout_config_collapsed": True})
    page = ev.page
    page.set_viewport_size({"width": 390, "height": 800})
    page.evaluate("(text) => showToast(text, 'fail')", reports.MOVED_ON + " " + reports.MOVED_ON)
    page.wait_for_timeout(400)
    seen = page.evaluate("""() => { const el = document.getElementById("status");
      const ring = getComputedStyle(el, "::before"), text = getComputedStyle(el);
      return {width: parseFloat(ring.width), height: parseFloat(ring.height),
              lines: el.getBoundingClientRect().height / parseFloat(text.fontSize)}; }""")
    assert seen["lines"] > 3, "the toast did not wrap, so nothing was squeezed"
    assert seen["width"] == seen["height"] > 0, seen
    assert ev.errors == []


def test_nothing_runs_off_the_side_at_390_with_the_query_panel_open(new_page, base_url):
    ev = _open(new_page, base_url)
    page = ev.page
    page.set_viewport_size({"width": 390, "height": 800})
    _settle(page)
    assert not page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
    page.evaluate("""(name) => { const n = document.getElementById("report-name"); n.value = name;
      n.dispatchEvent(new Event("input", {bubbles: true})); document.getElementById("report-save").click(); }""", LONG)
    _wait_state(page, "Saved ")
    assert not page.evaluate("document.documentElement.scrollWidth > window.innerWidth") and ev.errors == []


@pytest.mark.parametrize(("width", "collapsed"), [(900, False), (390, True)])
def test_the_reason_a_report_cannot_be_saved_is_readable_without_hovering(new_page, base_url, width, collapsed):
    reports.reports_path().write_text(json.dumps({"version": 2, "reports": []}), encoding="utf-8")
    ev = _open(new_page, base_url, {**MAPPING, "layout_config_collapsed": collapsed})
    page = ev.page
    page.set_viewport_size({"width": width, "height": 800})
    _settle(page)
    seen = page.evaluate("""() => { const r = document.getElementById("report-reason"), b = r.getBoundingClientRect(),
        s = document.getElementById("report-strip").getBoundingClientRect();
      return {text: r.textContent, title: r.title, cut: r.scrollHeight > r.clientHeight + 1 || r.scrollWidth > r.clientWidth + 1,
        inside: b.top >= s.top && b.bottom <= s.bottom && b.right <= document.getElementById("report-save").getBoundingClientRect().left,
        name: document.getElementById("report-name").getBoundingClientRect().width,
        save: document.getElementById("report-save").disabled}; }""")
    assert seen["text"] == "The reports file was written by a newer Factcat."
    assert seen["title"].endswith(str(reports.reports_path())) and seen["save"] is True
    assert seen["cut"] is False and seen["inside"] is True and seen["name"] >= 90, seen
    assert not page.evaluate("document.documentElement.scrollWidth > window.innerWidth")


def test_the_strip_lines_up_with_the_toolbar_and_stays_in_sight(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    box = page.evaluate(BOXES)
    assert (box["strip"]["left"], box["strip"]["right"]) == (box["toolbar"]["left"], box["toolbar"]["right"])
    edges = page.evaluate("""() => { const pad = (s, side) => parseFloat(getComputedStyle(document.querySelector(s))["padding" + side]);
      return [pad("#report-strip", "Left"), pad(".results-toolbar", "Left"), pad("#report-strip", "Right"), pad(".results-toolbar", "Right")]; }""")
    assert edges[0] == edges[1] and edges[2] == edges[3]
    assert box["save"]["height"] == box["menu"]["height"]
    # Scrolled, the strip and the toolbar stay pinned together.
    page.evaluate("""() => { const tall = document.createElement("div"); tall.style.height = "3000px";
      document.querySelector(".results").appendChild(tall); document.querySelector(".results").scrollTop = 900; }""")
    after = page.evaluate(BOXES)
    assert after["strip"]["top"] == box["strip"]["top"] and after["toolbar"]["top"] == box["toolbar"]["top"]
    assert after["chart"]["top"] < 0

    # Disabled Save is an outline, not the dark button seen through a haze.
    page.click("#report-save")
    _wait_state(page, "Saved ")
    look = page.evaluate("""() => { const s = getComputedStyle(document.getElementById("report-save"));
      return [s.backgroundColor, s.opacity, s.borderTopWidth, document.getElementById("report-save").getBoundingClientRect().height]; }""")
    assert look[:3] == ["rgba(0, 0, 0, 0)", "1", "1px"] and look[3] == box["save"]["height"]

    # The question sits in the same pinned block, between the strip and the toolbar.
    page.select_option("#chart_type", "bar")
    _wait_state(page, "Unsaved changes")
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="new"]')
    page.wait_for_selector("#report-ask .callout:not([hidden])")
    ask = page.evaluate("""() => { const b = (e) => e.getBoundingClientRect();
      const box = b(document.querySelector("#report-ask .callout"));
      return {top: box.top, bottom: box.bottom, strip: b(document.getElementById("report-strip")).bottom,
        toolbar: b(document.querySelector(".results-toolbar")).top,
        inside: !!document.querySelector(".results-head #report-ask"),
        heights: [...document.querySelectorAll("#report-ask button")].map((x) => b(x).height)}; }""")
    assert ask["inside"] and ask["strip"] <= ask["top"] and ask["bottom"] <= ask["toolbar"]
    assert len(set(ask["heights"])) == 1 and ask["heights"][0] == box["save"]["height"]
    assert ev.errors == []


def test_focus_is_shown_and_comes_back_to_what_asked(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    ring = "(() => { const s = getComputedStyle(document.activeElement); return [document.activeElement.id, s.outlineStyle, s.outlineWidth]; })()"
    page.focus("#report-name")
    assert page.evaluate(ring) == ["report-name", "solid", "2px"]
    page.keyboard.press("Tab")
    assert page.evaluate(ring) == ["report-save", "solid", "2px"]

    # Opened by the pointer, no item wears the keyboard's mark; by the keyboard, the first does.
    page.click("#report-menu-btn")
    assert _strip(page)["open"] is True and _strip(page)["active"] == ""
    page.keyboard.press("ArrowDown")
    assert _strip(page)["active"] == "new"
    page.keyboard.press("Escape")
    page.keyboard.press("Enter")
    assert _strip(page)["active"] == "new"
    # A click on nothing in particular closes it and focus is not left on the page body.
    page.mouse.click(700, 600)
    page.wait_for_timeout(50)
    closed = _strip(page)
    assert closed["open"] is False and closed["focus"] == "report-menu-btn"

    page.select_option("#chart_type", "bar")
    _settle(page)
    for leave in ("Escape", "cancel"):
        page.click("#report-menu-btn")
        page.click('#report-menu [data-action="new"]')
        page.wait_for_selector("#report-ask .callout:not([hidden])")
        if leave == "Escape":
            page.keyboard.press("Escape")
        else:
            page.click("#report-ask button.linkish")
        assert page.is_hidden("#report-ask .callout"), leave
        assert page.evaluate("document.activeElement.id") == "report-menu-btn", leave
    assert load()["chart_type"] == "bar" and ev.errors == [] and ev.dialogs == []


def test_the_question_is_ringed_for_a_keyboard_and_not_for_a_pointer(new_page, base_url):
    """As the menu: a pointer has its own mark, a keyboard needs one."""
    ev = _events(new_page, base_url)
    page = ev.page
    page.select_option("#chart_type", "bar")
    _settle(page)
    ring = "(() => { const e = document.activeElement; return [e.textContent, getComputedStyle(e).outlineStyle]; })()"
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="new"]')
    page.wait_for_selector("#report-ask .callout:not([hidden])")
    assert page.evaluate(ring) == ["Save, then start new", "none"]
    page.keyboard.press("Escape")
    page.focus("#report-menu-btn")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("End")
    page.keyboard.press("Enter")
    page.wait_for_selector("#report-ask .callout:not([hidden])")
    assert page.evaluate(ring) == ["Save, then start new", "solid"]
    page.keyboard.press("Tab")
    assert page.evaluate(ring) == ["Start new without saving", "solid"]


CONTROLS = [
    ("date range", lambda p: p.select_option("#range_choice", "last:14:day")),
    ("last N", lambda p: (p.select_option("#range_choice", "last:n"), p.fill("#range_n", "45"))),
    ("custom dates", lambda p: (p.select_option("#range_choice", "custom"), p.fill("#start_date", START), p.fill("#end_date", END))),
    ("custom, relative", lambda p: (p.select_option("#custom_kind", "relative"), p.fill("#rel_start_n", "9"))),
    ("compare", lambda p: (p.click("#compare_choice"), p.click('#compare-list [data-value="previous"]'))),
    ("exact", lambda p: p.check("#exact")),
    ("chart type", lambda p: p.select_option("#chart_type", "area")),
    ("value format", lambda p: (p.click("#format-pop > summary"), p.select_option("#chart_value_format", "compact"))),
    ("axis format", lambda p: (p.click("#format-pop > summary"), p.select_option("#chart_axis_format", "sci"))),
    ("y scale", lambda p: (p.click("#format-pop > summary"), p.select_option("#chart_y_scale", "asinh"))),
    ("data labels", lambda p: (p.click("#format-pop > summary"), p.check("#chart_labels"))),
    ("grid", lambda p: (p.click("#format-pop > summary"), p.select_option("#chart_grid", "minor"))),
    ("legend position", lambda p: (p.click("#format-pop > summary"), p.select_option("#chart_legend_position", "right"))),
    ("legend order", lambda p: (p.click("#format-pop > summary"), p.select_option("#chart_legend_order", "az"))),
    ("legend", lambda p: (p.click("#format-pop > summary"), p.select_option("#chart_legend", "hide"))),
    ("chart title", lambda p: (p.fill("#chart-title", "Typed"), p.press("#chart-title", "Tab"))),
    ("reset title", lambda p: p.click("#reset-title")),
    ("measure", lambda p: p.select_option(".event-card .series-measure", "total")),
    ("event", lambda p: pick(p, ".event-card .event-card-name", "invoice_paid")),
    ("add filter", lambda p: (p.click(".event-card .add-card-filter"), pick(p, ".filter-line .filter-column", "plan"), p.fill(".filter-line .filter-value", "pro"), p.press(".filter-line .filter-value", "Tab"))),
    ("filter value", lambda p: (p.fill(".filter-line .filter-value", "team"), p.press(".filter-line .filter-value", "Tab"))),
    ("filter operator", lambda p: p.select_option(".filter-line .filter-op", index=1)),
    ("add series", lambda p: p.click("#add-event")),
    ("remove series", lambda p: p.click(".event-card:last-child .event-card-remove")),
    ("break down by", lambda p: pick(p, "#breakdown_column", "plan")),
    ("value at", lambda p: p.select_option('.breakdown-slot[data-slot="0"] .bd-value-at', "range_end")),
    ("top N", lambda p: (p.fill("#top_n", "5"), p.press("#top_n", "Tab"))),
    ("show other", lambda p: p.uncheck("#include_other")),
    ("break down each series", lambda p: p.check("#breakdown_by_series")),
    ("time grain", lambda p: p.select_option("#grain", "week")),
    # The list of lines exists only once a chart is drawn, so this step runs first.
    ("line colour", lambda p: (p.click("#run"), p.wait_for_selector("#line-colour-list li", state="attached"), p.click("#format-pop > summary"),
                               p.click("#line-colour-list li button.line-colour"), p.click('#line-colour-list .palette-swatch[data-c="5"]'))),
]


def test_every_kind_of_control_on_events_marks_the_report_changed(new_page, base_url):
    """Walk each control once from "Saved": each must read "Unsaved changes"."""
    mapping = {**MAPPING, "event_names": ["signup_completed", "invoice_paid"],
               "columns": [{"name": "plan", "type": "STRING"}, {"name": "amount", "type": "FLOAT64"}]}
    ev = _open(new_page, base_url, mapping)
    page = ev.page
    page.route("**/api/event_values", lambda r: r.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "values": mapping["event_names"]})))
    page.route("**/api/columns", lambda r: r.fulfill(
        status=200, content_type="application/json", body=json.dumps({"ok": True, "columns": mapping["columns"]})))
    page.route("**/api/compare_options", lambda r: r.fallback())
    page.reload()
    page.wait_for_load_state("load")
    _settle(page)
    page.click("#report-save")
    _wait_state(page, "Saved ")
    page.set_default_timeout(5000)
    missed, broken = [], []
    for name, act in CONTROLS:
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
    assert len(ev.run_calls) == 1 and ev.errors == []


def test_save_as_new_is_named_as_the_copy_and_ready_to_rename(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    page.fill("#report-name", "Weekly signups")
    page.click("#report-save")
    _wait_state(page, "Saved ")
    first = _strip(page)["id"]
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="save-as"]')
    page.wait_for_function("(id) => document.getElementById('report-strip').dataset.id !== id", arg=first)
    assert [r["name"] for r in _stored()] == ["Weekly signups", "Weekly signups (copy)"]
    picked = page.evaluate("""() => { const n = document.getElementById("report-name");
      return [document.activeElement.id, n.value, n.selectionStart, n.selectionEnd]; }""")
    assert picked == ["report-name", "Weekly signups (copy)", 0, len("Weekly signups (copy)")]


def test_undo_on_events_brings_back_a_report_with_its_unsaved_changes(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    page.fill("#report-name", "Weekly signups")
    page.click("#report-save")
    _wait_state(page, "Saved ")
    page.select_option("#chart_type", "bar")
    _wait_state(page, "Unsaved changes")
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="delete"]')
    _wait_state(page, "Not saved")
    page.click("#status button")
    _wait_state(page, "Unsaved changes")
    assert _strip(page)["name"] == "Weekly signups"
    _said(page, 'Restored "Weekly signups"')
    page.goto(base_url + "/reports")
    assert _chips(page) == {"Weekly signups": "open · unsaved changes"}


def test_the_name_is_clickable_with_the_query_panel_collapsed(new_page, base_url):
    ev = _open(new_page, base_url, {**MAPPING, "layout_config_collapsed": True})
    hit = ev.page.evaluate("""() => { const n = document.getElementById("report-name"), b = n.getBoundingClientRect();
      return [1, b.width / 2, b.width - 1].map((x) => document.elementFromPoint(b.left + x, b.top + b.height / 2) === n); }""")
    assert hit == [True, True, True]


def test_asking_about_a_second_report_moves_the_question_and_its_mark(new_page, base_url):
    _seed()
    reports.save_current("events", {**MAPPING, "grain": "month"}, "Monthly", as_new=True)
    reports.open_report(next(r["id"] for r in _stored() if r["name"] == "Weekly signups by plan"), force=True)
    save({"chart_type": "bar"})
    page = _list(new_page, base_url)
    washed = "[...document.querySelectorAll('#reports-list tr.asked')].map((tr) => tr.dataset.name)"
    page.click(_row(page, "Black Friday week") + " .report-open")
    page.wait_for_selector("#report-ask .callout:not([hidden])")
    assert page.evaluate(washed) == ["Black Friday week"]
    page.click(_row(page, "Monthly") + " .report-open")
    page.wait_for_function("document.querySelector('#report-ask .callout').textContent.includes('Opening \"Monthly\"')")
    assert page.evaluate(washed) == ["Monthly"]
    page.keyboard.press("Escape")
    assert page.is_hidden("#report-ask .callout") and page.evaluate(washed) == []
    assert page.evaluate("document.activeElement.textContent") == "Monthly"
    page.click(_row(page, "Black Friday week") + " .report-open")
    page.wait_for_selector("#report-ask .callout:not([hidden])")
    page.click("#report-ask button.linkish")
    assert page.evaluate(washed) == [] and page.evaluate("document.activeElement.textContent") == "Black Friday week"
    assert page.url == base_url + "/reports" and page.fc_errors == []


def test_one_undo_restores_every_report_deleted_since_it_was_offered(new_page, base_url):
    ids = _seed()
    page = _list(new_page, base_url)
    for name in ("Trial to paid", "Black Friday week"):
        page.click(_row(page, name) + " .report-menu-btn")
        page.click(_row(page, name) + ' [data-action="delete"]')
        page.wait_for_selector(_row(page, name), state="detached")
    # Focus went to a row that is still there, not to the page body.
    assert page.evaluate("document.activeElement.textContent") == "Weekly signups by plan"
    page.wait_for_function("document.getElementById('status').textContent.startsWith('Deleted 2 reports.')")
    assert [r["id"] for r in _stored()] == [ids["weekly"]]
    with page.expect_navigation():
        page.click("#status button")
    page.wait_for_load_state("load")
    assert _names(page) == ["Weekly signups by plan", "Trial to paid", "Black Friday week"]
    assert [r["id"] for r in _stored()] == [ids["black"], ids["funnel"], ids["weekly"]]
    _said(page, "Restored 2 reports")
    assert _chips(page)["Trial to paid"] == "open" and page.fc_errors == []


def test_undo_from_the_list_brings_back_the_unsaved_changes_chip(new_page, base_url):
    _seed()
    save({"chart_type": "bar"})
    page = _list(new_page, base_url)
    name = "Weekly signups by plan"
    assert _chips(page)[name] == "open · unsaved changes"
    page.click(_row(page, name) + " .report-menu-btn")
    page.click(_row(page, name) + ' [data-action="delete"]')
    page.wait_for_selector("#status button")
    with page.expect_navigation():
        page.click("#status button")
    page.wait_for_load_state("load")
    assert _chips(page)[name] == "open · unsaved changes"
    _said(page, 'Restored "' + name + '"')


def test_the_last_delete_leaves_the_page_as_a_fresh_empty_one(new_page, base_url):
    save(MAPPING)
    fresh = _list(new_page, base_url)
    shown = """() => [...document.querySelectorAll("main.reports-page *")].filter((e) => !e.closest("#status")
      && e.checkVisibility() && [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()) || e.matches("input, select"))
      .filter((e) => e.checkVisibility()).map((e) => e.tagName + ":" + (e.textContent || "").trim().slice(0, 40))"""
    want = fresh.evaluate(shown)
    reports.save_current("events", MAPPING, "Only one")
    page = _list(new_page, base_url)
    assert page.evaluate(shown) != want
    page.click(_row(page, "Only one") + " .report-menu-btn")
    page.click(_row(page, "Only one") + ' [data-action="delete"]')
    page.wait_for_selector("#reports-empty:not([hidden])")
    assert page.evaluate(shown) == want
    assert page.evaluate("document.activeElement.id") == "reports-title"


def test_dates_sort_by_what_the_range_is_not_by_its_words(new_page, base_url):
    save(MAPPING)
    year = date.today().year
    for name, form in (
        ("Twelve weeks", {**MAPPING, "grain": "week", "range_mode": "last", "range_n": 12, "range_unit": "week"}),
        ("Typed, later", {**MAPPING, "range_mode": "custom", "custom_kind": "absolute", "start_date": f"{year}-03-01", "end_date": f"{year}-03-07"}),
        ("Seven days", MAPPING),
        ("Typed, earlier", {**MAPPING, "range_mode": "custom", "custom_kind": "absolute", "start_date": f"{year}-01-05", "end_date": f"{year}-01-11"}),
        ("Ninety days", {**MAPPING, "range_n": 90}),
    ):
        reports.save_current("events", form, name, as_new=True)
    page = _list(new_page, base_url)
    page.click('th[data-sort="dates"] button')
    assert _names(page) == ["Seven days", "Twelve weeks", "Ninety days", "Typed, earlier", "Typed, later"]
    page.click('th[data-sort="dates"] button')
    assert _names(page)[0] == "Typed, later"


def test_the_list_fits_a_narrow_window(new_page, base_url):
    _seed()
    reports.save_current("events", MAPPING, LONG, as_new=True)
    page = _list(new_page, base_url)
    page.set_viewport_size({"width": 390, "height": 800})
    fits = """() => { const m = document.querySelector("main.reports-page");
      return [document.documentElement.scrollWidth <= window.innerWidth, m.scrollWidth <= m.clientWidth,
        [...document.querySelectorAll(".report-menu-btn")].every((b) => b.getBoundingClientRect().right <= 390 && b.getBoundingClientRect().left >= 72)]; }"""
    assert page.evaluate(fits) == [True, True, True]
    stacked = page.evaluate("""() => { const tr = document.querySelector('#reports-list tr[data-name="Trial to paid"]');
      return [...tr.cells].slice(0, 4).map((td) => Math.round(td.getBoundingClientRect().top)); }""")
    assert stacked == sorted(stacked) and len(set(stacked)) == 4
    page.click(_row(page, "Trial to paid") + " .report-menu-btn")
    assert page.evaluate(fits) == [True, True, True]
    page.click(_row(page, LONG) + " .report-menu-btn")
    page.click(_row(page, LONG) + ' [data-action="delete"]')
    page.wait_for_selector("#status button")
    # The offer, however long, sits clear of the rail and of the window's edge, and does not take the rail's clicks.
    toast = page.evaluate("(() => { const b = document.getElementById('status').getBoundingClientRect(); return [b.left, b.right]; })()")
    rail = page.evaluate("document.querySelector('.rail').getBoundingClientRect().right")
    assert toast[0] >= rail and toast[1] <= 390 - 20
    assert page.is_visible("#status button")
    with page.expect_navigation():
        page.click('.rail a[href="/setup"]')


CONTRAST = """(sel) => { const el = typeof sel === "string" ? document.querySelector(sel) : sel;
  const parse = (c) => { const m = c.match(/[\\d.]+/g).map(Number); return [m[0], m[1], m[2], m.length > 3 ? m[3] : 1]; };
  const over = (top, under) => top.slice(0, 3).map((v, i) => v * top[3] + under[i] * (1 - top[3])).concat([1]);
  let bg = [255, 255, 255, 0], haze = 1; const layers = [];
  for (let e = el; e; e = e.parentElement) { const s = getComputedStyle(e); layers.push(parse(s.backgroundColor)); haze *= parseFloat(s.opacity); }
  let back = [255, 255, 255, 1];
  for (const layer of layers.reverse()) back = over(layer, back);
  const ink = parse(getComputedStyle(el, sel.pseudo || null).color); ink[3] *= haze;
  const seen = over(ink, back);
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const a = lum(seen), b = lum(back);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); }"""


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_new_text_can_be_read(new_page, base_url, theme):
    """Text at 4.5:1; what is disabled, still 3:1."""
    prefs_mod.save({"theme": theme})
    reports.reports_path().write_text("{", encoding="utf-8")
    ev = _events(new_page, base_url)
    page = ev.page
    assert page.evaluate(CONTRAST, "#report-reason") >= 4.5
    assert page.evaluate(CONTRAST, "#report-save") >= 3
    reports.reports_path().unlink()
    page.reload()
    page.wait_for_load_state("load")
    _settle(page)
    page.click("#report-menu-btn")
    assert page.evaluate(CONTRAST, '#report-menu [data-action="delete"]') >= 3
    assert page.evaluate(CONTRAST, '#report-menu [data-action="revert"]') >= 3
    page.keyboard.press("Escape")
    page.click("#report-save")
    _wait_state(page, "Saved ")
    assert page.evaluate(CONTRAST, "#report-save") >= 3 and page.evaluate(CONTRAST, "#report-state") >= 4.5
    page.select_option("#chart_type", "bar")
    _wait_state(page, "Unsaved changes")
    assert page.evaluate(CONTRAST, "#report-state") >= 4.5
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="new"]')
    page.wait_for_selector("#report-ask .callout:not([hidden])")
    assert page.evaluate(CONTRAST, "#report-ask button.linkish") >= 4.5
    page.goto(base_url + "/reports")
    assert page.evaluate(CONTRAST, ".report-chip.changed") >= 4.5
    placeholder = page.evaluate("""() => { const s = getComputedStyle(document.getElementById("reports-search"), "::placeholder").color;
      const b = getComputedStyle(document.getElementById("reports-search")).backgroundColor; return [s, b]; }""")
    lum = lambda c: (lambda v: 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2])(
        [(x / 255 / 12.92) if x / 255 <= 0.03928 else ((x / 255 + 0.055) / 1.055) ** 2.4
         for x in [float(n) for n in c[c.index("(") + 1:c.index(")")].split(",")[:3]]])
    a, b = sorted([lum(placeholder[0]), lum(placeholder[1])], reverse=True)
    assert (a + 0.05) / (b + 0.05) >= 4.5


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_each_report_is_tagged_with_its_type(new_page, base_url, theme):
    """A word and a colour of its own per screen, readable in both themes."""
    prefs_mod.save({"theme": theme})
    _seed()
    reports.save_current("retention", {"retention_n_periods": 4}, "Weekly retention")
    page = _list(new_page, base_url)
    tags = page.evaluate("""() => [...document.querySelectorAll(".report-kind")].map(
      (t) => [t.closest("tr").dataset.kindKey, t.textContent, getComputedStyle(t).backgroundColor])""")
    assert {(key, word) for key, word, _ in tags} == {
        ("events", "Events"), ("funnel", "Funnel"), ("retention", "Retention")}
    colours = {key: colour for key, _, colour in tags}
    assert len(tags) == 4 and len(set(colours.values())) == 3 and "rgba(0, 0, 0, 0)" not in colours.values()
    for key in colours:
        assert page.evaluate(CONTRAST, f'.report-kind[data-kind-key="{key}"]') >= 4.5
