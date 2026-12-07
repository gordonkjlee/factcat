"""Saved reports in a real browser: the strip on Events and the Reports page.

The warehouse is never asked, and no test here runs a query: Save, Open and
Revert are the app's own file. The reports file is each test's own.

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
- the strip stops keeping the page's working copy (``saveUrl`` dropped):
  ``test_an_edit_is_kept_through_a_reload``;
- a link away does not wait for the form to be kept (``leaveBy``):
  ``test_an_edit_left_by_the_rail_is_kept_and_asked_about``;
- a reload while a field is still being typed in loses the edit (the ``pagehide`` flush):
  ``test_an_edit_reloaded_at_once_is_kept``;
- Revert or New lets the page it is leaving write its old form back
  (``leaving``): ``test_revert_puts_the_saved_form_back``.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from factcat_app import reports
from factcat_app.config import load, save

from .test_volume_pane import MAPPING, _open, _run_answer, _volume_answer

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

# Typed dates in the current year, so the list never has to name the year.
START, END = f"{date.today().year}-01-05", f"{date.today().year}-01-11"
TITLE = "Unique Users · signup_completed · Last 7 days"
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


def _settle(page) -> None:
    """Past the page's debounce, so the strip has asked about the form as it stands."""
    page.wait_for_timeout(900)


def _stored() -> list[dict]:
    path = reports.reports_path()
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
    """The write races the reload's own request, so the file is what is promised."""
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
    toolbar = page.evaluate("document.querySelector('.results-toolbar').getBoundingClientRect().top")

    page.focus("#report-menu-btn")
    page.keyboard.press("ArrowDown")
    opened = _strip(page)
    assert opened["open"] is True and opened["focus"] == "report-menu" and opened["active"] == "save-as"
    # Over the page, not in it: the toolbar has not moved.
    assert page.evaluate("document.querySelector('.results-toolbar').getBoundingClientRect().top") == toolbar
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
    page.keyboard.press("Enter")
    page.wait_for_selector(".report-rename")
    page.fill(".report-rename", "Trial to paid, 14 days")
    page.keyboard.press("Enter")
    page.wait_for_selector(_row(page, "Trial to paid, 14 days") + " .report-open")
    assert next(r["name"] for r in _stored() if r["id"] == ids["funnel"]) == "Trial to paid, 14 days"

    page.click(_row(page, "Trial to paid, 14 days") + " .report-menu-btn")
    page.keyboard.press("Enter")
    page.fill(".report-rename", "never kept")
    page.keyboard.press("Escape")
    assert _names(page)[1] == "Trial to paid, 14 days" and len(_stored()) == 3

    page.click(_row(page, "Weekly signups by plan") + " .report-menu-btn")
    with page.expect_navigation():
        page.click(_row(page, "Weekly signups by plan") + ' [data-action="duplicate"]')
    page.wait_for_load_state("load")
    assert "Weekly signups by plan (copy)" in _names(page)
    # The copy is its own report, and the screen still shows the original.
    chips = page.evaluate("""() => [...document.querySelectorAll(".report-chip")].map(
      (c) => c.closest("tr").dataset.name)""")
    assert chips == ["Weekly signups by plan", "Trial to paid, 14 days"]
    assert page.fc_errors == [] and page.fc_dialogs == []


def test_nothing_saved_yet_is_two_lines_and_no_picture(new_page, base_url):
    save(MAPPING)
    page = _list(new_page, base_url)
    assert page.inner_text("#reports-empty").split("\n")[0] == "No saved reports yet."
    assert page.locator("main img").count() == 0 and page.locator("#reports-list").count() == 0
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
    assert page.is_hidden("#reports-list") and page.is_visible("#status button")
    assert page.fc_errors == []
