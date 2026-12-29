"""An edit made while Save runs stays, and a tab left behind stays about its own report.

Requests are held until the test opens them, so the order is fixed, not raced.

Mutations that must fail:
- Save writes the working copy whatever is in it (``_behind`` out of ``save_current``)
  -> test_a_late_save_does_not_undo_an_edit
- the page does not know the report its own Save made (``_made`` never remembered)
  -> test_an_edit_before_the_first_save_is_answered_is_kept
- a reload during Save does not follow the page before it (``fcFollowMe`` out of ``flush``)
  -> test_a_late_save_does_not_undo_an_edit
- Save's answer is taken for the newest form (the ``page_order`` test out of ``save``)
  -> test_an_edit_and_back_before_save_is_answered_is_kept_too
- the form is not judged again after it -> test_a_late_save_does_not_undo_an_edit
- Save is not counted as a save on its way (``sending``)
  -> test_a_form_put_back_while_save_carries_another_survives_a_reload
- a check answers about the open report (``page`` out of ``_report_state``)
  -> test_a_change_and_back_does_not_move_a_tab_to_another_report
"""

from __future__ import annotations

import pytest

import factcat_app.main as app_main
from factcat_app import config, reports
from factcat_app.config import load

from .combo import pick
from .test_reload_keeps_edit import KEPT, PICK, SCREENS, _open, _ready, _reload, _shows, fake_warehouse  # noqa: F401
from .test_reports import _said, _stored, _wait_state
from .test_run_keeps_edit import EDIT, FIRST, _no_timers, _until, hold  # noqa: F401

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

LATER = "invoice_paid"


def _save_as_mine(page):
    page.fill("#report-name", "Mine")
    page.click("#report-save")


def _saved(screen):
    return {r["name"]: KEPT[screen](r["form"]) for r in _stored()}


def _kept(page, screen, name):
    _until(page, lambda: KEPT[screen](load()) == name, f"{name} was never kept")


def _still_here(s, screen, name):
    """What a reload shows, and that the next edit is kept too."""
    page = s.page
    _reload(page)
    _shows(page, PICK[screen], name)
    _ready(page)
    assert page.input_value("#report-name") == "Mine"
    _wait_state(page, "Unsaved changes")
    pick(page, PICK[screen], LATER)
    _kept(page, screen, LATER)
    assert _saved(screen) == {"Mine": FIRST} and s.errors == []


@pytest.mark.parametrize("reloads", [0, 1, 2])
@pytest.mark.parametrize("first", [True, False], ids=["first-save", "saved-before"])
@pytest.mark.parametrize("screen", SCREENS)
def test_a_late_save_does_not_undo_an_edit(new_page, base_url, hold, shut, screen, first, reloads):  # noqa: F811
    s = _open(new_page, base_url, screen)
    page = s.page
    if not first:
        _save_as_mine(page)
        _wait_state(page, "Saved ")
        page.locator("#include_current").click()
        _wait_state(page, "Unsaved changes")
    arrived = hold("/api/reports/save")
    if first:
        _save_as_mine(page)
    else:
        page.click("#report-save")
    _until(page, lambda: arrived, "Save never arrived")
    for _ in range(reloads):
        _reload(page)
        _ready(page)
    pick(page, PICK[screen], EDIT)
    _kept(page, screen, EDIT)
    before = [r.get("saved_at") for r in _stored()]
    shut.open()
    _until(page, lambda: [r.get("saved_at") for r in _stored()] != before, "Save was never written")
    if not reloads:
        _said(page, "Saved")
        _wait_state(page, "Unsaved changes")
    assert KEPT[screen](load()) == EDIT and _saved(screen) == {"Mine": FIRST}
    if first and reloads:
        # This page was drawn before the report existed: its next edit is about it all the same.
        pick(page, PICK[screen], LATER)
        _kept(page, screen, LATER)
        _wait_state(page, "Unsaved changes")
        pick(page, PICK[screen], EDIT)
        _kept(page, screen, EDIT)
    _still_here(s, screen, EDIT)


@pytest.mark.parametrize("reloaded", [False, True], ids=["same-page", "reloaded"])
@pytest.mark.parametrize("screen", SCREENS)
def test_an_edit_before_the_first_save_is_answered_is_kept(new_page, base_url, monkeypatch, shut, screen, reloaded):
    s = _open(new_page, base_url, screen)
    page, real, written = s.page, app_main._reports_call, []

    async def late(request, action):
        answer = await real(request, action)
        if request.url.path == "/api/reports/save":
            written.append(1)
            await shut()
        return answer

    monkeypatch.setattr(app_main, "_reports_call", late)
    _save_as_mine(page)
    _until(page, lambda: written, "Save was never written")
    pick(page, PICK[screen], EDIT)
    if not reloaded:
        _kept(page, screen, EDIT)
        _wait_state(page, "Unsaved changes")
        assert "fail" not in (page.get_attribute("#status", "class") or "")
        shut.open()
        _said(page, "Saved")
    _still_here(s, screen, EDIT)


def test_an_edit_and_back_before_save_is_answered_is_kept_too(new_page, base_url, hold, shut):  # noqa: F811
    """The page's last kept form is the edit, not the one Save carries."""
    s = _open(new_page, base_url, "funnel")
    page, arrived = s.page, hold("/api/reports/save")
    _save_as_mine(page)
    _until(page, lambda: arrived, "Save never arrived")
    pick(page, PICK["funnel"], EDIT)
    _kept(page, "funnel", EDIT)
    _until(page, lambda: any(KEPT["funnel"](x) == EDIT for x in s.saves), "the edit was never answered")
    _no_timers(page)
    pick(page, PICK["funnel"], FIRST)
    shut.open()
    _said(page, "Saved")
    _kept(page, "funnel", FIRST)
    assert _saved("funnel") == {"Mine": FIRST} and s.errors == []


def test_a_form_put_back_while_save_carries_another_survives_a_reload(new_page, base_url, hold, shut):  # noqa: F811
    s = _open(new_page, base_url, "funnel")
    page, arrived = s.page, hold("/api/reports/save")
    _no_timers(page)
    pick(page, PICK["funnel"], EDIT)
    _save_as_mine(page)
    _until(page, lambda: arrived, "Save never arrived")
    pick(page, PICK["funnel"], FIRST)
    _reload(page)
    _ready(page)
    shut.open()
    _until(page, lambda: _saved("funnel") == {"Mine": EDIT}, "Save was never written")
    assert page.input_value(PICK["funnel"]) == FIRST and KEPT["funnel"](load()) == FIRST
    _reload(page)
    _shows(page, PICK["funnel"], FIRST)
    assert s.errors == []


def _elsewhere(screen):
    """Another tab saves a second report, which is then the open one, and leaves work on it."""
    theirs = {**load(), "event_value": LATER, "series": [{"event": LATER}],
              "funnel_steps": [{"event": LATER}, {"event": FIRST}],
              "retention_start": {**(load().get("retention_start") or {}), "event": LATER}}
    other = reports.save_current(screen, theirs, "Elsewhere", as_new=True)
    config.save({"range_n": 3, "funnel_window_days": 3, "retention_n_periods": 3})
    return other, {key: load()[key] for key in config.REPORT_KEYS[screen]}


@pytest.mark.parametrize("told", [False, True], ids=["quick", "told-first"])
@pytest.mark.parametrize("screen", SCREENS)
def test_a_change_and_back_does_not_move_a_tab_to_another_report(new_page, base_url, screen, told):
    s = _open(new_page, base_url, screen)
    page = s.page
    _save_as_mine(page)
    _wait_state(page, "Saved ")
    other, before = _elsewhere(screen)
    page.locator("#include_current").click()
    if told:
        _said(page, reports.MOVED_ON)
    page.locator("#include_current").click()
    page.wait_for_timeout(1200)
    assert page.input_value("#report-name") == "Mine"
    assert page.text_content("#report-state").startswith("Saved ")
    pick(page, PICK[screen], EDIT)
    _said(page, reports.MOVED_ON)
    assert page.input_value("#report-name") == "Mine"
    assert {key: load()[key] for key in config.REPORT_KEYS[screen]} == before
    assert load()[config.OPEN_REPORT_KEYS[screen]] == other["id"]
    assert _saved(screen) == {"Mine": FIRST, "Elsewhere": LATER} and s.errors == []


def _hold_first_save(monkeypatch, shut):
    """The first Save waits; a later one goes straight through."""
    real, arrived, answered = app_main._reports_call, [], []

    async def late(request, action):
        if request.url.path == "/api/reports/save":
            # Read before the wait: a page that is gone by then takes an unread body with it.
            await request.json()
            arrived.append(1)
            if len(arrived) == 1:
                await shut()
            answer = await real(request, action)
            answered.append(1)
            return answer
        return await real(request, action)

    monkeypatch.setattr(app_main, "_reports_call", late)
    return arrived, answered


def _pick_action(page, action):
    page.click("#report-menu-btn")
    page.click(f'#report-menu [data-action="{action}"]')


@pytest.mark.parametrize("reloads", [1, 2])
@pytest.mark.parametrize("screen", SCREENS)
def test_an_earlier_save_landing_last_does_not_undo_a_later_one(new_page, base_url, monkeypatch, shut, screen, reloads):
    """A saved report. Mutation: ``flush`` follows only while the page has no report -> red."""
    s = _open(new_page, base_url, screen)
    page = s.page
    _save_as_mine(page)
    _wait_state(page, "Saved ")
    arrived, answered = _hold_first_save(monkeypatch, shut)
    pick(page, PICK[screen], EDIT)
    _wait_state(page, "Unsaved changes")
    page.click("#report-save")
    _until(page, lambda: arrived, "Save never arrived")
    for _ in range(reloads):
        _reload(page)
        _ready(page)
    pick(page, PICK[screen], LATER)
    _wait_state(page, "Unsaved changes")
    page.click("#report-save")
    _until(page, lambda: _saved(screen) == {"Mine": LATER}, "the second Save was never written")
    _until(page, lambda: len(answered) == 1, "the second Save was never answered")
    shut.open()
    _until(page, lambda: len(answered) == 2, "the first Save never landed")
    assert _saved(screen) == {"Mine": LATER} and KEPT[screen](load()) == LATER and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_new_after_a_reload_during_the_first_save_is_about_no_report(new_page, base_url, hold, shut, screen):  # noqa: F811
    """Mutation: New ends only the page it was pressed on -> red."""
    s = _open(new_page, base_url, screen)
    page, arrived = s.page, hold("/api/reports/save")
    _save_as_mine(page)
    _until(page, lambda: arrived, "Save never arrived")
    _reload(page)
    _ready(page)
    with page.expect_navigation():
        _pick_action(page, "new")
        page.click("#report-ask button.secondary")
    _ready(page)
    pick(page, PICK[screen], EDIT)
    _kept(page, screen, EDIT)
    shut.open()
    _until(page, lambda: _saved(screen) == {"Mine": FIRST}, "Save was never written")
    assert KEPT[screen](load()) == EDIT and not load()[config.OPEN_REPORT_KEYS[screen]]
    pick(page, PICK[screen], LATER)
    _kept(page, screen, LATER)
    _wait_state(page, "Not saved")
    assert page.input_value("#report-name") != "Mine"
    assert _saved(screen) == {"Mine": FIRST} and s.errors == []


def test_an_edit_after_a_reload_during_save_as_new_is_kept(new_page, base_url, hold, shut):  # noqa: F811
    """One tab is never told that another opened a report."""
    s = _open(new_page, base_url, "funnel")
    page = s.page
    _save_as_mine(page)
    _wait_state(page, "Saved ")
    arrived = hold("/api/reports/save")
    _pick_action(page, "save-as")
    _until(page, lambda: arrived, "Save never arrived")
    _reload(page)
    _ready(page)
    shut.open()
    _until(page, lambda: len(_stored()) == 2, "Save was never written")
    pick(page, PICK["funnel"], EDIT)
    _kept(page, "funnel", EDIT)
    assert page.input_value("#report-name") == "Mine (copy)"
    assert _saved("funnel") == {"Mine": FIRST, "Mine (copy)": FIRST} and s.errors == []


def test_a_cancelled_new_during_save_and_a_reload_keep_the_next_edit(new_page, base_url, hold, shut):  # noqa: F811
    """Cancelling New gives the page another id; the Save still carries the first.

    Mutation: ``following`` answers with the one page alone -> red."""
    s = _open(new_page, base_url, "funnel")
    page, arrived = s.page, hold("/api/reports/save")
    _save_as_mine(page)
    _until(page, lambda: arrived, "Save never arrived")
    _pick_action(page, "new")
    page.click("#report-ask button.linkish")
    _reload(page)
    _ready(page)
    shut.open()
    _until(page, lambda: _saved("funnel") == {"Mine": FIRST}, "Save was never written")
    pick(page, PICK["funnel"], EDIT)
    _kept(page, "funnel", EDIT)
    assert page.input_value("#report-name") == "Mine"
    assert _saved("funnel") == {"Mine": FIRST} and s.errors == []


@pytest.mark.parametrize("reloaded", [False, True], ids=["same-page", "reloaded"])
@pytest.mark.parametrize("screen", SCREENS)
def test_save_then_start_new_is_newer_than_a_save_on_its_way(new_page, base_url, monkeypatch, shut, screen, reloaded):
    s = _open(new_page, base_url, screen)
    page = s.page
    _save_as_mine(page)
    _wait_state(page, "Saved ")
    arrived, answered = _hold_first_save(monkeypatch, shut)
    pick(page, PICK[screen], EDIT)
    _wait_state(page, "Unsaved changes")
    page.click("#report-save")
    _until(page, lambda: arrived, "Save never arrived")
    if reloaded:
        _reload(page)
        _ready(page)
    pick(page, PICK[screen], LATER)
    _kept(page, screen, LATER)
    with page.expect_navigation():
        _pick_action(page, "new")
        page.get_by_role("button", name="Save, then start new").click()
    assert _saved(screen) == {"Mine": LATER} and not answered
    shut.open()
    _until(page, lambda: answered, "the first Save never landed")
    assert _saved(screen) == {"Mine": LATER} and not load()[config.OPEN_REPORT_KEYS[screen]]
    _wait_state(page, "Not saved")
    assert s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_an_edit_and_a_reload_at_once_after_a_first_save_say_nothing_untrue(new_page, base_url, hold, shut, screen):  # noqa: F811
    """The page was drawn before the Save landed. Mutation: ``putBack`` posts no ``page_before`` -> red."""
    s = _open(new_page, base_url, screen)
    page, arrived = s.page, hold("/api/reports/save")
    _save_as_mine(page)
    _until(page, lambda: arrived, "Save never arrived")
    _reload(page)
    _ready(page)
    shut.open()
    _until(page, lambda: _saved(screen) == {"Mine": FIRST}, "Save was never written")
    _no_timers(page)
    pick(page, PICK[screen], EDIT)
    _reload(page)
    _shows(page, PICK[screen], EDIT)
    _ready(page)
    assert "fail" not in (page.get_attribute("#status", "class") or "")
    _still_here(s, screen, EDIT)
