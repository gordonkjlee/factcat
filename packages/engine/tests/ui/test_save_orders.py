"""What can happen while one Save is slow: the Save writes the report it was pressed on,
and what comes after it waits or stays about its own report.

Requests are held until the test opens them, and every test sees the held Save land.

Mutations that must fail:
- Save writes the open report (``shown`` out of ``save_current``) -> test_a_save_lands_on_its_own_report
- the menu does not wait for Save (``await settled()`` out of ``afterSave``)
  -> test_the_next_action_waits_for_the_save
- it waits for ever (the time limit out of ``settled``) -> test_a_save_that_is_never_answered_is_said_to_have_failed
- the page posts no turn -> test_an_edit_after_the_answer_was_lost_is_kept
- Undo makes the page's old first Save count again (``_ever_deleted`` out of ``save_current``)
  -> test_a_report_deleted_and_undone_is_not_written_by_the_next_save
- the question's answer sends the form it was asked with (``body()`` once in ``fcAskThenPost``)
  -> test_an_edit_made_while_new_asks_is_what_is_saved
- the Reports list does not say which pages left during a Save (``fcSavingPages``)
  -> test_undo_on_the_reports_list_brings_back_a_save_that_landed_after_the_delete
- an edit during Save as new is sent at once (``copying`` out of ``check``) -> test_an_edit_during_save_as_new_goes_to_the_copy
"""

from __future__ import annotations

import pytest

from factcat_app import config, reports
from factcat_app.config import load

from .combo import pick
from .conftest import another_tab
from .test_reload_keeps_edit import KEPT, PICK, SCREENS, _open, _ready, _reload, _shows, fake_warehouse  # noqa: F401
from .test_reports import _said, _settle, _stored, _wait_state
from .test_run_keeps_edit import EDIT, FIRST, _until, hold  # noqa: F401
from .test_save_keeps_edit import LATER, _elsewhere, _kept, _opened_before, _save_as_mine, _saved

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")


def _menu(page, action):
    page.click("#report-menu-btn")
    page.click(f'#report-menu [data-action="{action}"]')


def _working(screen):
    return {key: load()[key] for key in (*config.REPORT_KEYS[screen], config.OPEN_REPORT_KEYS[screen])}


def _named(page, name):
    """The answer to the edit has reached the page, a moment after the file has the edit."""
    page.wait_for_function("(n) => document.getElementById('report-name').value === n", arg=name)


def _start_with_elsewhere(new_page, base_url, screen, first):
    """ "Elsewhere" is saved; the page shows "Mine", never saved or with a change."""
    s = _open(new_page, base_url, screen)
    page = s.page
    pick(page, PICK[screen], LATER)
    page.fill("#report-name", "Elsewhere")
    page.click("#report-save")
    _wait_state(page, "Saved ")
    with page.expect_navigation():
        _menu(page, "new")
    _ready(page)
    if first:
        pick(page, PICK[screen], EDIT)
        page.fill("#report-name", "Mine")
        _kept(page, screen, EDIT)
        return s, {"Elsewhere": LATER}
    pick(page, PICK[screen], FIRST)
    _save_as_mine(page)
    _wait_state(page, "Saved ")
    pick(page, PICK[screen], EDIT)
    _wait_state(page, "Unsaved changes")
    return s, {"Elsewhere": LATER, "Mine": FIRST}


@pytest.mark.parametrize("where", ["this-tab", "another-tab"])
@pytest.mark.parametrize("first", [True, False], ids=["first-save", "saved-before"])
@pytest.mark.parametrize("screen", SCREENS)
def test_a_save_lands_on_its_own_report(new_page, base_url, hold, shut, screen, first, where):  # noqa: F811
    """Another report is opened from the list while Save runs."""
    s, stored = _start_with_elsewhere(new_page, base_url, screen, first)
    page, arrived = s.page, hold("/api/reports/save")
    assert _saved(screen) == stored
    page.click("#report-save")
    _until(page, lambda: arrived, "Save never arrived")
    tab = page if where == "this-tab" else another_tab(page.context)
    tab.goto(base_url + "/reports")
    tab.click('#reports-list tr[data-name="Elsewhere"] .report-open')
    tab.get_by_role("button", name="Open without saving").click()
    tab.wait_for_selector(PICK[screen], state="attached")
    _ready(tab)
    _shows(tab, PICK[screen], LATER)
    before = _working(screen)
    assert _saved(screen) == stored
    shut.open()
    _until(page, lambda: _saved(screen) == {"Elsewhere": LATER, "Mine": EDIT}, "Save was never written")
    assert _working(screen) == before
    _reload(tab)
    _shows(tab, PICK[screen], LATER)
    _ready(tab)
    assert tab.input_value("#report-name") == "Elsewhere"
    _wait_state(tab, "Saved ")
    pick(tab, PICK[screen], FIRST)
    _kept(tab, screen, FIRST)
    assert _saved(screen) == {"Elsewhere": LATER, "Mine": EDIT} and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_a_save_that_lands_after_new_was_saved_too_keeps_both(new_page, base_url, hold, shut, screen):  # noqa: F811
    s = _open(new_page, base_url, screen)
    page, arrived = s.page, hold("/api/reports/save")
    _save_as_mine(page)
    _until(page, lambda: arrived, "Save never arrived")
    _reload(page)
    _ready(page)
    with page.expect_navigation():
        _menu(page, "new")
        page.get_by_role("button", name="Start new without saving").click()
    _ready(page)
    pick(page, PICK[screen], EDIT)
    _kept(page, screen, EDIT)
    # Its own Save, sent past the held endpoint.
    _until(page, lambda: s.saves and KEPT[screen](s.saves[-1]) == EDIT, "the edit was never answered")
    page_id = s.saves[-1][reports.PAGE_KEY]
    strip = page.evaluate("(({id, turn}) => ({id, turn}))(document.getElementById('report-strip').dataset)")
    assert strip["id"] == "" and strip["turn"] == reports.turn(screen)
    reports.save_current(screen, None, "After", page={
        reports.SHOWN_KEY: "", reports.TURN_KEY: strip["turn"], reports.PAGE_KEY: page_id})
    shut.open()
    _until(page, lambda: _saved(screen) == {"After": EDIT, "Mine": FIRST}, "Save was never written")
    pick(page, PICK[screen], LATER)
    _kept(page, screen, LATER)
    _named(page, "After")
    assert s.errors == []


ACTIONS = ["save", "save-as", "new", "revert", "delete"]


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("screen", SCREENS)
def test_the_next_action_waits_for_the_save(new_page, base_url, hold, shut, screen, action):  # noqa: F811
    """A saved report, Save running, an edit, then the action."""
    s, _ = _start_with_elsewhere(new_page, base_url, screen, first=False)
    page, arrived, sent = s.page, hold("/api/reports/save"), []
    page.click("#report-save")
    _until(page, lambda: arrived, "Save never arrived")
    page.on("request", lambda r: sent.append(r.url) if "/api/reports/" in r.url and "state" not in r.url else None)
    pick(page, PICK[screen], LATER)
    _kept(page, screen, LATER)
    page.click("#report-save") if action == "save" else _menu(page, action)
    page.wait_for_timeout(600)
    assert sent == [] and _saved(screen) == {"Elsewhere": LATER, "Mine": FIRST}
    if action == "new":
        shut.open()
        with page.expect_navigation():
            page.get_by_role("button", name="Save, then start new").click()
    elif action == "revert":
        with page.expect_navigation():
            shut.open()
    else:
        shut.open()
    after = {
        "save": {"Mine": LATER}, "save-as": {"Mine": EDIT, "Mine (copy)": LATER}, "new": {"Mine": LATER},
        "revert": {"Mine": EDIT}, "delete": {},
    }[action]
    _until(page, lambda: _saved(screen) == {"Elsewhere": LATER, **after}, f"{_saved(screen)}")
    _ready(page)
    _wait_state(page, {"new": "Not saved", "delete": "Not saved"}.get(action, "Saved "))
    if action == "delete":
        page.get_by_role("button", name="Undo").click()
        _until(page, lambda: _saved(screen) == {"Elsewhere": LATER, "Mine": EDIT}, "never undone")
        _wait_state(page, "Unsaved changes")
    # Whatever it shows now, the next edit is kept.
    pick(page, PICK[screen], EDIT if action not in ("revert", "delete") else FIRST)
    _kept(page, screen, EDIT if action not in ("revert", "delete") else FIRST)
    _settle(page)
    assert "fail" not in (page.get_attribute("#status", "class") or "") and s.errors == []


def test_a_save_that_is_never_answered_is_said_to_have_failed(new_page, base_url, hold, shut):  # noqa: F811
    s, stored = _start_with_elsewhere(new_page, base_url, "funnel", first=False)
    page, arrived = s.page, hold("/api/reports/save")
    page.click("#report-save")
    _until(page, lambda: arrived, "Save never arrived")
    for action in ("new", "delete"):
        _menu(page, action)
        page.wait_for_function("document.getElementById('status').classList.contains('fail')", timeout=15000)
        page.evaluate("document.getElementById('status').classList.remove('fail')")
        assert _saved("funnel") == stored
    # An edit is kept meanwhile, and once the answer comes everything works again.
    pick(page, PICK["funnel"], LATER)
    _kept(page, "funnel", LATER)
    shut.open()
    _until(page, lambda: _saved("funnel") == {"Elsewhere": LATER, "Mine": EDIT}, "Save was never written")
    _wait_state(page, "Unsaved changes")
    _menu(page, "delete")
    _until(page, lambda: _saved("funnel") == {"Elsewhere": LATER}, "never deleted")
    _wait_state(page, "Not saved")
    pick(page, PICK["funnel"], FIRST)
    _kept(page, "funnel", FIRST)
    assert s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_a_first_save_is_not_lost_when_a_reload_shows_another_report(new_page, base_url, hold, shut, screen):  # noqa: F811
    """The form handed over is refused, so the page it came from is not one this page follows.

    Mutation: ``putBack`` follows it all the same -> red."""
    s = _open(new_page, base_url, screen)
    page, arrived = s.page, hold("/api/reports/save")
    _save_as_mine(page)
    _until(page, lambda: arrived, "Save never arrived")
    other = _elsewhere(screen)[0]["id"]
    _reload(page)
    _ready(page)
    _said(page, reports.NOT_KEPT[reports.MOVED_ON])
    assert page.input_value("#report-name") == "Elsewhere"
    # Its own Save, sent past the held endpoint, saying what the page says.
    page.locator("#include_current").click()
    _wait_state(page, "Unsaved changes")
    _until(page, lambda: s.saves and s.saves[-1].get(reports.SHOWN_KEY) == other, "the edit was never answered")
    sent = {key: value for key, value in s.saves[-1].items() if key.startswith(("page_", "shown_"))}
    reports.save_current(screen, None, "Elsewhere", page={**sent, reports.PAGE_ORDER_KEY: 99})
    assert "Mine" not in _saved(screen)
    shut.open()
    _until(page, lambda: _saved(screen).get("Mine") == FIRST, "the held Save was dropped")
    assert len(_stored()) == 2 and s.errors == []


@pytest.mark.parametrize("restart", [False, True], ids=["same-run", "app-restarted"])
@pytest.mark.parametrize("screen", SCREENS)
def test_an_edit_after_the_answer_was_lost_is_kept(new_page, base_url, screen, restart):
    """The first Save landed and the page was told it failed: it still names no report."""
    s = _open(new_page, base_url, screen)
    page = s.page
    _opened_before(page, screen)
    page.route("**/api/reports/save", lambda r: (r.fetch(), r.abort()))
    _save_as_mine(page)
    _until(page, lambda: _saved(screen) == {"Mine": FIRST}, "Save was never written")
    page.wait_for_function("document.getElementById('status').classList.contains('fail')")
    page.unroute("**/api/reports/save")
    if restart:
        for memory in (reports._latest, reports._saves, reports._deleted, reports._ever_deleted):
            memory.clear()
    pick(page, PICK[screen], EDIT)
    _kept(page, screen, EDIT)
    _wait_state(page, "Unsaved changes")
    page.click("#report-save")
    _until(page, lambda: _saved(screen) == {"Mine": EDIT}, "the second Save made another report")
    assert len(_stored()) == 1


@pytest.mark.parametrize("screen", SCREENS)
def test_an_edit_during_save_as_new_goes_to_the_copy(new_page, base_url, hold, shut, screen):  # noqa: F811
    s = _open(new_page, base_url, screen)
    page = s.page
    _save_as_mine(page)
    _wait_state(page, "Saved ")
    arrived = hold("/api/reports/save")
    _menu(page, "save-as")
    _until(page, lambda: arrived, "Save never arrived")
    pick(page, PICK[screen], EDIT)
    page.wait_for_timeout(800)
    assert KEPT[screen](load()) == FIRST
    shut.open()
    _kept(page, screen, EDIT)
    _wait_state(page, "Unsaved changes")
    assert page.input_value("#report-name") == "Mine (copy)"
    assert _saved(screen) == {"Mine": FIRST, "Mine (copy)": FIRST}
    assert "fail" not in (page.get_attribute("#status", "class") or "") and s.errors == []


def test_two_first_saves_on_their_way_make_one_report(new_page, base_url, hold, shut):  # noqa: F811
    """Each from its own load of the page; the third load follows them both.

    Mutation: ``following`` answers with the one page alone -> red."""
    s = _open(new_page, base_url, "funnel")
    page = s.page
    _opened_before(page, "funnel")
    arrived = hold("/api/reports/save")
    for n in (1, 2):
        _save_as_mine(page)
        _until(page, lambda n=n: len(arrived) == n, "Save never arrived")
        _reload(page)
        _ready(page)
    before = load()[config.TURN_KEYS["funnel"]]
    shut.open()
    _until(page, lambda: _saved("funnel") == {"Mine": FIRST}, "Save was never written")
    _until(page, lambda: load()[config.TURN_KEYS["funnel"]] != before, "the report was never opened")
    page.wait_for_timeout(300)
    pick(page, PICK["funnel"], EDIT)
    _kept(page, "funnel", EDIT)
    _named(page, "Mine")
    assert len(_stored()) == 1
    assert "fail" not in (page.get_attribute("#status", "class") or "") and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_a_report_deleted_and_undone_is_not_written_by_the_next_save(new_page, base_url, screen):
    """Undo gave "Mine" back to the list, not to this page, which had been edited since."""
    s, _ = _start_with_elsewhere(new_page, base_url, screen, first=False)
    page = s.page
    _menu(page, "delete")
    _wait_state(page, "Not saved")
    pick(page, PICK[screen], LATER)
    _kept(page, screen, LATER)
    page.get_by_role("button", name="Undo").click()
    _until(page, lambda: "Mine" in _saved(screen), "never undone")
    _settle(page)
    assert page.inner_text("#report-state") == "Not saved"
    reports.open_report(next(r["id"] for r in _stored() if r["name"] == "Elsewhere"), force=True)
    other = _working(screen)
    page.fill("#report-name", "Brand new")
    page.click("#report-save")
    _until(page, lambda: len(_stored()) == 3, "no new report")
    assert _saved(screen) == {"Elsewhere": LATER, "Mine": FIRST, "Brand new": LATER}
    _wait_state(page, "Saved ")
    assert page.input_value("#report-name") == "Brand new" and _working(screen) == other and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_an_edit_made_while_new_asks_is_what_is_saved(new_page, base_url, screen):
    s, _ = _start_with_elsewhere(new_page, base_url, screen, first=False)
    page = s.page
    _menu(page, "new")
    answer = page.get_by_role("button", name="Save, then start new")
    answer.wait_for()
    pick(page, PICK[screen], LATER)
    _kept(page, screen, LATER)
    page.click("#report-save")
    _until(page, lambda: _saved(screen)["Mine"] == LATER, "never saved")
    pick(page, PICK[screen], FIRST)
    with page.expect_navigation():
        answer.click()
    assert _saved(screen) == {"Elsewhere": LATER, "Mine": FIRST} and s.errors == []


def test_undo_on_the_reports_list_brings_back_a_save_that_landed_after_the_delete(new_page, base_url, hold, shut):  # noqa: F811
    s, _ = _start_with_elsewhere(new_page, base_url, "funnel", first=False)
    page, arrived = s.page, hold("/api/reports/save")
    page.click("#report-save")
    _until(page, lambda: arrived, "Save never arrived")
    page.goto(f"{base_url}/reports")
    row = page.locator('#reports-list tr[data-name="Mine"]')
    row.locator("button[aria-haspopup]").click()
    page.locator('[role="option"][data-action="delete"]:visible').click()
    _until(page, lambda: "Mine" not in _saved("funnel"), "never deleted")
    gone = [*reports._deleted.values()][-1][1]  # earlier tests may have deleted some
    shut.open()
    _until(page, lambda: KEPT["funnel"](gone["form"]) == EDIT, "the held Save never landed")
    page.get_by_role("button", name="Undo").click()
    _until(page, lambda: "Mine" in _saved("funnel"), "never undone")
    assert _saved("funnel") == {"Elsewhere": LATER, "Mine": EDIT}


@pytest.mark.parametrize("does", ["saves", "deletes", "deletes-and-undoes"])
@pytest.mark.parametrize("screen", SCREENS)
def test_another_tab_works_on_the_same_report_while_save_runs(new_page, base_url, hold, shut, screen, does):  # noqa: F811
    """The Save that lands last stands, unless the report is gone: then the page is told."""
    s, stored = _start_with_elsewhere(new_page, base_url, screen, first=False)
    page, arrived = s.page, hold("/api/reports/save")
    page.click("#report-save")
    _until(page, lambda: arrived, "Save never arrived")
    mine = next(r["id"] for r in _stored() if r["name"] == "Mine")
    if does == "saves":
        theirs = {key: load()[key] for key in config.REPORT_KEYS[screen]}
        reports.save_current(screen, theirs, page={reports.SHOWN_KEY: mine, reports.PAGE_KEY: "tab-b", reports.PAGE_ORDER_KEY: 1})
    else:
        reports.delete(mine)
    if does == "deletes-and-undoes":
        reports.undo_delete(mine)
    shut.open()
    if does != "deletes":
        _wait_state(page, "Saved ")
        assert _saved(screen) == {**stored, "Mine": EDIT}
        return
    _said(page, reports.CHANGED_ELSEWHERE)
    assert _saved(screen) == {"Elsewhere": LATER}
    reports.undo_delete(mine)
    assert _saved(screen) == stored and s.errors == []
