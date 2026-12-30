"""Save in a tab left behind writes the report that tab names, and nothing of the other tab's.

Two real tabs. Tab A shows "Mine"; tab B has "Elsewhere" open with unsaved work.

Mutations that must fail:
- Save writes the open report (``shown`` out of ``save_current``) -> test_save_writes_the_report_the_tab_names
- a left-behind Save takes the working copy (``shown != open_id`` out of its early return)
  -> test_save_writes_the_report_the_tab_names, test_two_tabs_never_saved_each_make_their_own
- the saved time is not compared, or a check brings the page the new one (``known`` out of ``check``) -> test_save_is_refused_when_the_report_was_saved_or_deleted_meanwhile
- a refused Save changes the deleted report (``page_id in gone[3]`` out of ``save_current``)
  -> test_undo_brings_back_what_was_saved_not_what_was_refused
- New saves the left-behind form over the open report (``_shown_by`` out of ``_replace``)
  -> test_new_never_saves_a_left_behind_form_over_the_open_report
- New asks nothing about this tab's own form (the second ``_question`` out of ``_replace``)
  -> test_new_asks_about_this_tabs_report_when_the_other_has_nothing_unsaved
- the answer does not say what it was asked about, or the server does not compare it, or what
  it was about is not saved, or the page does not show that it was -> test_an_answer_is_only_about_the_report_the_question_named
- Revert is not refused there, or the check after it says something else over its message
  (``quiet`` out of ``check``) -> test_revert_is_refused_and_touches_neither_report
"""

from __future__ import annotations

import json

import pytest

from factcat_app import config, reports
from factcat_app.config import load

from .combo import pick
from .conftest import another_tab
from .test_reload_keeps_edit import KEPT, PICK, SCREENS, _open, _ready, _reload, _shows, fake_warehouse  # noqa: F401
from .test_report_layout import MAPPING
from .test_reports import _said, _settle, _stored, _wait_state
from .test_run_keeps_edit import EDIT, FIRST, _until

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

LATER = "invoice_paid"


def _saved(screen):
    return {r["name"]: KEPT[screen](r["form"]) for r in _stored()}


def _working(screen):
    return {key: load()[key] for key in (*config.REPORT_KEYS[screen], config.OPEN_REPORT_KEYS[screen])}


def _menu(page, action):
    page.click("#report-menu-btn")
    page.click(f'#report-menu [data-action="{action}"]')


def _second_tab(s):
    tab = another_tab(s.page.context)
    tab.route("**/api/event_values", lambda r: r.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "values": MAPPING["event_names"]})))
    tab.goto(s.url)
    tab.wait_for_load_state("networkidle")
    _settle(tab)
    return tab


def _two_tabs(new_page, base_url, screen):
    s = _open(new_page, base_url, screen)
    a = s.page
    a.fill("#report-name", "Mine")
    a.click("#report-save")
    _wait_state(a, "Saved ")
    b = _second_tab(s)
    pick(b, PICK[screen], LATER)
    _wait_state(b, "Unsaved changes")
    _menu(b, "save-as")
    _until(b, lambda: len(_stored()) == 2, "the second report was never made")
    _wait_state(b, "Saved ")
    b.fill("#report-name", "Elsewhere")
    b.press("#report-name", "Enter")
    _until(b, lambda: "Elsewhere" in _saved(screen), "never renamed")
    b.locator("#include_current").click()
    _wait_state(b, "Unsaved changes")
    assert _saved(screen) == {"Mine": FIRST, "Elsewhere": LATER}
    return s, a, b


@pytest.mark.parametrize("screen", SCREENS)
def test_save_writes_the_report_the_tab_names(new_page, base_url, screen):
    s, a, b = _two_tabs(new_page, base_url, screen)
    before, include = _working(screen), b.is_checked("#include_current")
    pick(a, PICK[screen], EDIT)
    _said(a, reports.MOVED_ON)
    _wait_state(a, "Unsaved changes")
    a.locator("#include_current").click()  # an edit and back changes nothing about it
    _settle(a)
    a.locator("#include_current").click()
    _settle(a)
    a.click("#report-save")
    _said(a, "Saved")
    assert _saved(screen) == {"Mine": EDIT, "Elsewhere": LATER}
    assert _working(screen) == before
    assert a.input_value("#report-name") == "Mine"
    _wait_state(a, "Saved ")
    # Both tabs, reloaded, show the report that is open, unsaved work and all.
    for tab in (a, b):
        _reload(tab)
        _shows(tab, PICK[screen], LATER)
        _ready(tab)
        assert tab.input_value("#report-name") == "Elsewhere"
        assert tab.is_checked("#include_current") is include
        _wait_state(tab, "Unsaved changes")
    assert _working(screen) == before and s.errors == []


@pytest.mark.parametrize("how", ["saved", "deleted"])
@pytest.mark.parametrize("screen", SCREENS)
def test_save_is_refused_when_the_report_was_saved_or_deleted_meanwhile(new_page, base_url, screen, how):
    s, a, b = _two_tabs(new_page, base_url, screen)
    mine = next(r for r in _stored() if r["name"] == "Mine")
    pick(a, PICK[screen], EDIT)
    _said(a, reports.MOVED_ON)
    _wait_state(a, "Unsaved changes")
    b.goto(f"{base_url}/reports")
    if how == "deleted":
        row = b.locator("#reports-list tbody tr[data-name=\"Mine\"]")
        row.locator("button[aria-haspopup]").click()
        b.locator('[role="option"][data-action="delete"]:visible').click()
        _until(b, lambda: list(_saved(screen)) == ["Elsewhere"], "never deleted")
    else:
        b.click("#reports-list tbody tr[data-name=\"Mine\"] .report-open")
        b.get_by_role("button", name="Open without saving").click()
        b.wait_for_url(f"**/{screen}")
        _ready(b)
        _settle(b)
        pick(b, PICK[screen], LATER)
        _wait_state(b, "Unsaved changes")
        b.click("#report-save")
        _until(b, lambda: _saved(screen)["Mine"] == LATER, "never saved again")
        reports.open_report(next(r["id"] for r in _stored() if r["name"] == "Elsewhere"), force=True)
    stored, before = _stored(), _working(screen)
    a.click("#report-save")
    _said(a, reports.CHANGED_ELSEWHERE)
    assert _stored() == stored and _working(screen) == before
    assert a.input_value("#report-name") == "Mine"
    # Nor does another edit, or a second Save, get past the refusal.
    a.locator("#include_current").click()
    _settle(a)
    if a.is_enabled("#report-save"):
        a.click("#report-save")
    _settle(a)
    _said(a, reports.CHANGED_ELSEWHERE)
    assert _stored() == stored and _working(screen) == before
    # What is on the page can still be kept, as another report.
    _menu(a, "save-as")
    _said(a, "Saved")
    assert len(_stored()) == len(stored) + 1 and _stored()[: len(stored)] == stored
    made = _stored()[-1]
    assert KEPT[screen](made["form"]) == EDIT and made["id"] != mine["id"]
    assert _working(screen) == before and s.errors == []


@pytest.mark.parametrize("newer", [True, False], ids=["saved-again-first", "only-deleted"])
@pytest.mark.parametrize("screen", SCREENS)
def test_undo_brings_back_what_was_saved_not_what_was_refused(new_page, base_url, screen, newer):
    s = _open(new_page, base_url, screen)
    a = s.page
    a.fill("#report-name", "Mine")
    a.click("#report-save")
    _wait_state(a, "Saved ")
    b = _second_tab(s)
    pick(a, PICK[screen], EDIT)
    _wait_state(a, "Unsaved changes")
    if newer:
        pick(b, PICK[screen], LATER)
        _wait_state(b, "Unsaved changes")
        b.click("#report-save")
        _wait_state(b, "Saved ")
    _menu(b, "delete")
    _until(b, lambda: not _stored(), "never deleted")
    a.click("#report-save")
    _said(a, reports.CHANGED_ELSEWHERE)
    b.get_by_role("button", name="Undo").click()
    _until(b, lambda: _stored(), "never undone")
    assert _saved(screen) == {"Mine": LATER if newer else FIRST} and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_two_tabs_never_saved_each_make_their_own(new_page, base_url, screen):
    s = _open(new_page, base_url, screen)
    a, b = s.page, _second_tab(s)
    pick(b, PICK[screen], LATER)
    _until(b, lambda: KEPT[screen](load()) == LATER, "never kept")
    b.fill("#report-name", "Theirs")
    b.click("#report-save")
    _wait_state(b, "Saved ")
    before = _working(screen)
    a.fill("#report-name", "Mine")
    a.click("#report-save")
    _said(a, "Saved")
    assert _saved(screen) == {"Theirs": LATER, "Mine": FIRST}
    assert a.input_value("#report-name") == "Mine" and _working(screen) == before
    _reload(a)
    _shows(a, PICK[screen], LATER)
    assert a.input_value("#report-name") == "Theirs" and s.errors == []


def test_two_tabs_on_one_report_save_over_each_other(new_page, base_url):
    s = _open(new_page, base_url, "funnel")
    a = s.page
    a.fill("#report-name", "Mine")
    a.click("#report-save")
    _wait_state(a, "Saved ")
    b = _second_tab(s)
    for tab, name in ((b, LATER), (a, EDIT)):
        pick(tab, PICK["funnel"], name)
        _wait_state(tab, "Unsaved changes")
        tab.click("#report-save")
        _until(tab, lambda n=name: _saved("funnel") == {"Mine": n}, "never saved")
    assert KEPT["funnel"](load()) == EDIT and s.errors == []


def test_new_never_saves_a_left_behind_form_over_the_open_report(new_page, base_url):
    s, a, b = _two_tabs(new_page, base_url, "funnel")
    pick(a, PICK["funnel"], EDIT)
    _said(a, reports.MOVED_ON)
    _menu(a, "new")
    with a.expect_navigation():
        a.get_by_role("button", name="Save, then start new").click()
    assert _saved("funnel") == {"Mine": FIRST, "Elsewhere": LATER} and s.errors == []


@pytest.mark.parametrize("answer", ["Save, then start new", "Start new without saving", "Cancel"])
@pytest.mark.parametrize("screen", SCREENS)
def test_new_asks_about_this_tabs_report_when_the_other_has_nothing_unsaved(new_page, base_url, screen, answer):
    s, a, b = _two_tabs(new_page, base_url, screen)
    b.click("#report-save")
    _wait_state(b, "Saved ")
    pick(a, PICK[screen], EDIT)
    _said(a, reports.MOVED_ON)
    before = _working(screen)
    _menu(a, "new")
    button = a.get_by_role("button", name=answer)
    button.wait_for()
    assert '"Mine" has unsaved changes.' in a.inner_text("#report-ask")
    if answer == "Cancel":
        button.click()
        _settle(a)
        assert _working(screen) == before and a.locator(PICK[screen]).first.input_value() == EDIT
    else:
        with a.expect_navigation():
            button.click()
        assert load()[config.OPEN_REPORT_KEYS[screen]] == ""
    assert _saved(screen) == {"Mine": EDIT if answer.startswith("Save") else FIRST, "Elsewhere": LATER}
    assert s.errors == []


@pytest.mark.parametrize("other", ["edits", "opens-and-edits"])
@pytest.mark.parametrize("answer", ["Save, then start new", "Start new without saving"])
@pytest.mark.parametrize("screen", SCREENS)
def test_an_answer_is_only_about_the_report_the_question_named(new_page, base_url, screen, answer, other):
    """The second tab puts its own work there while the first tab's question shows."""
    s, a, b = _two_tabs(new_page, base_url, screen)
    b.click("#report-save")
    _wait_state(b, "Saved ")
    if other == "opens-and-edits":
        reports.open_report(next(r["id"] for r in _stored() if r["name"] == "Mine"), force=True)
        _reload(a)
        _ready(a)
    pick(a, PICK[screen], EDIT)
    _wait_state(a, "Unsaved changes")
    _settle(a)
    _menu(a, "new")
    button = a.get_by_role("button", name=answer)
    button.wait_for()
    assert '"Mine" has unsaved changes.' in a.inner_text("#report-ask")
    if other == "opens-and-edits":
        reports.open_report(next(r["id"] for r in _stored() if r["name"] == "Elsewhere"), force=True)
        _reload(b)
        _ready(b)
    pick(b, PICK[screen], FIRST)
    _wait_state(b, "Unsaved changes")
    _settle(b)
    before = _working(screen)
    button.click()
    _said(a, reports.MOVED_ON)
    _settle(a)
    _said(a, reports.MOVED_ON)
    assert a.is_hidden("#report-ask .callout") and a.input_value(PICK[screen]) == EDIT
    mine = EDIT if answer.startswith("Save") else FIRST
    assert _saved(screen) == {"Mine": mine, "Elsewhere": LATER} and _working(screen) == before
    if answer.startswith("Save"):
        _wait_state(a, "Saved ")
        # This tab is still about its own report, and still saves it.
        pick(a, PICK[screen], LATER)
        _said(a, reports.MOVED_ON)
        a.click("#report-save")
        _until(a, lambda: _saved(screen)["Mine"] == LATER, "the next Save wrote nothing")
        assert _working(screen) == before
    else:
        _wait_state(a, "Unsaved changes")
    # New asks afresh, about what is there now, and goes ahead on the answer.
    stored = _stored()
    _menu(a, "new")
    a.get_by_text('"Elsewhere" has unsaved changes.').wait_for()
    with a.expect_navigation():
        a.get_by_role("button", name="Start new without saving").click()
    assert _stored() == stored and load()[config.OPEN_REPORT_KEYS[screen]] == ""
    assert s.errors == []


def test_a_never_saved_report_saved_by_such_an_answer_is_named(new_page, base_url):
    """Mutation: the page does not take the report the answer made -> it still says it is not saved."""
    s = _open(new_page, base_url, "funnel")
    page = s.page
    other = reports.save_current("funnel", load(), "Elsewhere", as_new=True)["id"]
    page.fill("#report-name", "Brand new")
    pick(page, PICK["funnel"], EDIT)
    _settle(page)
    _menu(page, "new")
    button = page.get_by_role("button", name="Save, then start new")
    button.wait_for()
    reports.open_report(other, force=True)
    config.save({"funnel_steps": [{"event": LATER}, {"event": FIRST}]})
    button.click()
    _said(page, reports.MOVED_ON)
    _wait_state(page, "Saved ")
    assert page.input_value("#report-name") == "Brand new" and _saved("funnel")["Brand new"] == EDIT
    assert KEPT["funnel"](load()) == LATER and load()[config.OPEN_REPORT_KEYS["funnel"]] == other
    assert s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_revert_is_refused_and_touches_neither_report(new_page, base_url, screen):
    s, a, b = _two_tabs(new_page, base_url, screen)
    before, stored = _working(screen), _stored()
    pick(a, PICK[screen], EDIT)
    _said(a, reports.MOVED_ON)
    _wait_state(a, "Unsaved changes")
    _menu(a, "revert")
    _said(a, reports.NOT_REVERTED)
    _settle(a)
    _said(a, reports.NOT_REVERTED)
    assert a.input_value(PICK[screen]) == EDIT and a.input_value("#report-name") == "Mine"
    _wait_state(a, "Unsaved changes")
    assert _working(screen) == before and _stored() == stored
    # The tab that has the open report still reverts it.
    with b.expect_navigation():
        _menu(b, "revert")
    _ready(b)
    assert b.input_value("#report-name") == "Elsewhere"
    _wait_state(b, "Saved ")
    assert _stored() == stored
    # And this tab's edit can still be saved.
    a.click("#report-save")
    _said(a, "Saved")
    assert _saved(screen) == {"Mine": EDIT, "Elsewhere": LATER} and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_rename_duplicate_and_delete_act_on_the_report_the_tab_names(new_page, base_url, screen):
    s, a, b = _two_tabs(new_page, base_url, screen)
    before = _working(screen)
    a.fill("#report-name", "Renamed")
    a.press("#report-name", "Enter")
    _until(a, lambda: _saved(screen) == {"Renamed": FIRST, "Elsewhere": LATER}, "never renamed")
    _menu(a, "duplicate")
    _until(a, lambda: _saved(screen) == {"Renamed": FIRST, "Elsewhere": LATER, "Renamed (copy)": FIRST}, "no copy")
    _menu(a, "delete")
    _until(a, lambda: _saved(screen) == {"Elsewhere": LATER, "Renamed (copy)": FIRST}, "never deleted")
    _wait_state(a, "Not saved")
    assert _working(screen) == before and s.errors == []
