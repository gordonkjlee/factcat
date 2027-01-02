"""A report opened again while a save of it is still on its way: no change that had reached the server is lost.

The first change picks an event and reloads at once, the second is "Include today". Saves are held inside
the app until the test lets them go, never for a time. What an edit made after leaving a waiting page does
when the server had not read the form is in test_reload_wait_message.py.

Mutations that must fail:
- no mark on the page (``late`` in ``_page``) -> test_no_change_is_lost_when_the_report_is_opened_again
- the Reports list does not wait (``fcAwaitLate`` in reports.html) -> the same, "undo" and "reopen"
- a waiting page can be used (``fcBlock`` out of ``catchUp``) -> the same
- the wait ends the other page's saves (``finish_page``) -> test_a_tab_still_edited_keeps_its_change
- a page whose handed-over form was refused does not wait for another tab's save (``fcLate`` out of
  ``catchUp``) -> test_a_refused_change_does_not_let_the_page_miss_another_tabs_save
- such a page is read again although another tab replaced what it shows (``same`` in ``catchUp``)
  -> test_a_page_whose_report_was_replaced_keeps_showing_it
- a refused form stays handed over (``putBack``), or its refusal is said only by a page left waiting
  -> test_a_refused_change_is_said_at_once_and_never_sent_again
- a refused save counts as written -> test_a_save_that_was_not_written_does_not_read_the_page_again
- the list says what was done on a page that is read again (``fcToast``) -> test_the_reports_list_still_says_what_was_done_before_it_waited
- no limit on how often a page reads itself again (``fcReadLate``) -> test_a_tab_that_never_stops_saving
"""

from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest

import factcat_app.main as app_main
from factcat_app import reports, saves
from factcat_app.config import load

from .conftest import another_tab
from .test_legend import _answer, _rows
from .test_reload_keeps_edit import KEPT, PICK, _ready
from .test_reload_wait_message import (  # noqa: F401 (fixtures)
    NO_ANSWER,
    REPORTS,
    SAVING,
    _delete_and_undo,
    _named,
    _open_the_copy_and_come_back,
    _until,
    button,
    changed,
    orders,
)
from .combo import pick
from .test_reports import _said, _wait_state

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

ALL_SCREENS = pytest.mark.parametrize("screen", REPORTS)


def _change_and_reload(o, held="both"):
    """The first change. ``handed``: the save of the page that waits is held; ``both``: also the edit's own."""
    o.hold = lambda path, handed: handed or (held == "both" and path == f"/api/{o.screen}/save")
    o.edit_and_reload()
    o.until(lambda: o.handed == 1)
    if held == "handed":
        o.until(lambda: KEPT[o.screen](load()) == "workspace_created")
    assert o.c.blocked() is True


def _tab(o, url):
    """The report in one more tab, which is the one the test goes on with."""
    o.c.page = another_tab(o.c.page.context)
    o.c.page.goto(url)


@pytest.mark.parametrize("held, way", [
    *(("both", way) for way in ("back", "undo", "reopen", "tab", "tab while it waits", "address", "browser back")),
    *(("handed", way) for way in ("back", "tab while it waits", "address")),
])
@ALL_SCREENS
def test_no_change_is_lost_when_the_report_is_opened_again(orders, screen, held, way):
    o = orders(screen)
    page, url = o.c.page, o.c.page.url
    _named(o)
    _change_and_reload(o, held)
    if way in ("tab while it waits", "address"):
        o.hold = lambda path, handed: False
        page.goto(url) if way == "address" else _tab(o, url)
    else:
        o.leave("reports")
        assert o.c.blocked() is True
        if way == "back":
            o.go_home()
        elif way == "browser back":
            page.go_back()
        elif way == "tab":
            _tab(o, url)
    # Opened without the change, so it must not be usable yet.
    assert o.c.blocked() is True
    o.lands()
    if way == "undo":
        _delete_and_undo(o)
    elif way == "reopen":
        _open_the_copy_and_come_back(o)
    o.both_kept()


@ALL_SCREENS
def test_save_after_coming_back_saves_the_change(orders, screen):
    o = orders(screen)
    _named(o)
    _change_and_reload(o)
    o.leave()
    o.come_back()
    o.lands()
    _wait_state(o.c.page, "Unsaved changes")
    o.c.page.click("#report-save")
    _wait_state(o.c.page, "Saved ")
    saved = reports._find(reports._read(), load()[f"open_report_{screen}"])
    assert KEPT[screen](saved["form"]) == "workspace_created" and o.c.s.errors == []


@ALL_SCREENS
def test_run_after_coming_back_runs_the_change(orders, screen):
    o = orders(screen)
    _change_and_reload(o)
    o.leave()
    o.come_back()
    o.lands()
    with o.c.page.expect_request("**/run") as run:
        o.c.page.click("#run")
    assert KEPT[screen](run.value.post_data_json) == "workspace_created"


@ALL_SCREENS
def test_a_change_run_and_left_at_once_is_kept(orders, monkeypatch, shut, screen):
    """The run is held as well: it writes no form, so nothing waits for it and nothing is undone by it."""
    o = orders(screen)
    page, runs, real = o.c.page, [], app_main.Request.json

    async def json_(self):
        body = await real(self)
        if self.url.path.endswith("/run"):
            runs.append(body)
            await shut()
        return body

    monkeypatch.setattr(app_main.Request, "json", json_)
    o.hold = lambda path, handed: path == f"/api/{screen}/save"
    o.c.edit()
    page.click("#run")
    o.until(lambda: runs and o.out)
    assert runs[0][reports.PAGE_KEY]
    page.goto(o.c.page.url)
    o.hold = lambda path, handed: False
    assert o.c.blocked() is True
    o.lands()
    o.both_kept()


@ALL_SCREENS
def test_reloaded_and_left_again_while_it_waits(orders, screen):
    o = orders(screen)
    _change_and_reload(o)
    o.leave()
    o.come_back()
    o.c.page.reload()
    assert o.c.blocked() is True
    o.click_away("preferences")
    o.come_back()
    o.lands()
    o.both_kept()


@ALL_SCREENS
def test_the_second_change_can_be_left_in_the_same_way(orders, button, screen):
    """Nothing of the first round is in the way of the next."""
    o = orders(screen)
    _change_and_reload(o)
    o.leave()
    o.come_back()
    o.lands()
    o.hold = lambda path, handed: path == f"/api/{screen}/save" and button
    to = not o.c.page.is_checked("#include_current")
    o.c.page.click("#include_current")
    o.c.reload()
    o.until(lambda: o.handed == 2)
    o.leave()
    o.come_back()
    with o.looked_over():
        o.let_go(button)
    _ready(o.c.page)
    assert o.on_screen() == o.in_file() == ("workspace_created", to) and o.c.s.errors == []


@ALL_SCREENS
def test_a_tab_still_edited_keeps_its_change(orders, screen):
    """The first tab is not left: the second one waits for its save, and ends none of its later ones."""
    o = orders(screen)
    first = o.c.page
    o.hold = lambda path, handed: path == f"/api/{screen}/save"
    o.c.edit()
    o.until(lambda: o.out)
    _tab(o, first.url)
    assert o.c.blocked() is True
    o.hold = lambda path, handed: False
    o.lands()
    o.both_kept()
    second, o.c.page = o.c.page, first
    first.fill("#report-name", "From the first tab")
    to = not first.is_checked("#include_current")
    with first.expect_response(f"**/api/{screen}/save") as answer:
        first.click("#include_current")
    # Two open tabs: the last save wins, as ever.
    assert answer.value.json()["ok"] is True and o.in_file() == ("workspace_created", to)
    assert second.evaluate("document.querySelector('.app').inert") is False


@pytest.mark.parametrize("way", ("tab", "address"))
@ALL_SCREENS
def test_a_server_that_stands_still_keeps_both(orders, monkeypatch, screen, way):
    """Nothing is held in the app: its one thread is busy while the browser sends the save and asks for the page,
    so the two arrive in the order the browser gave them."""
    o = orders(screen)
    first, loop, real = o.c.page, [], app_main._reports_call

    async def see(request, action):
        loop[:] = [asyncio.get_running_loop()]
        return await real(request, action)

    monkeypatch.setattr(app_main, "_reports_call", see)
    o.edit_again()
    first.evaluate("() => { window.before = true; }")
    then = another_tab(first.context) if way == "tab" else first
    go_on = threading.Event()
    loop[0].call_soon_threadsafe(go_on.wait, 25)
    try:
        with first.expect_request(f"**/api/{screen}/save"):
            o.c.edit()
        first.wait_for_timeout(500)  # sent, says the browser; now it has to be on the socket
        with then.expect_request(lambda request: request.is_navigation_request()):
            then.evaluate("url => { location.href = url }", first.url)
        then.wait_for_timeout(200)
    finally:
        go_on.set()
    o.c.page = then
    then.wait_for_url(first.url)
    then.wait_for_function("() => !window.before")
    then.wait_for_selector("#include_current")
    _ready(then)
    then.wait_for_timeout(600)
    _ready(then)
    assert o.on_screen()[0] == "workspace_created"
    o.both_kept()


def test_the_reports_list_says_what_it_waits_for(orders):
    o = orders("funnel")
    _named(o)
    _change_and_reload(o)
    o.leave("reports")
    o.c.says(SAVING, "saving")
    tree = o.c.tree()
    assert ("StaticText", SAVING) in tree and ("link", "Funnel") in tree and "table" not in {role for role, _ in tree}
    o.lands()
    page = o.c.page
    assert page.locator('#reports-list tr[data-name="Mine"] .report-chip.changed').is_visible()
    page.wait_for_function("() => getComputedStyle(document.getElementById('status')).visibility === 'hidden'")
    assert o.c.s.errors == []


def test_the_reports_list_still_says_what_was_done_before_it_waited(orders):
    """The message of an Undo is for the list that can be used, not for the one that is read again."""
    o = orders("funnel")
    _named(o)
    _change_and_reload(o)
    o.c.page.evaluate("sessionStorage.setItem('fcToast', 'Restored \"Mine\"')")
    o.leave("reports")
    o.lands()
    _said(o.c.page, 'Restored "Mine"')


def test_the_reports_list_does_not_keep_a_message_for_a_later_visit(orders, monkeypatch):
    o = orders("funnel")
    _named(o)
    _change_and_reload(o)
    o.c.page.evaluate("sessionStorage.setItem('fcToast', 'Restored \"Mine\"')")
    o.leave("reports")

    def full(data):
        raise reports.refused(reports.config_path(), OSError(28, "No space left on device"))

    monkeypatch.setattr(reports, "save", full)
    o.shut.open()
    o.c.page.locator("#status.fail.show").wait_for()
    _until(o.c.page, lambda: o.c.page.evaluate("sessionStorage.getItem('fcToast')") is None, "still kept")
    assert "No space left" in o.c.page.locator("#status").inner_text()


@ALL_SCREENS
def test_a_save_that_cannot_be_written_gives_the_reason(orders, monkeypatch, screen):
    o = orders(screen)
    _change_and_reload(o)
    o.leave()
    o.come_back()
    real = reports.save

    def full(data):
        raise reports.refused(reports.config_path(), OSError(28, "No space left on device"))

    monkeypatch.setattr(reports, "save", full)
    with pytest.raises(OSError) as why:
        full({})
    o.shut.open()
    o.c.says(str(why.value), "fail")
    assert o.c.blocked() is False and o.on_screen()[0] == "signup_completed"
    monkeypatch.setattr(reports, "save", real)
    # Said once: the next page has nothing to wait for.
    o.click_away("preferences")
    with o.looked_over():
        o.go_home()
    _ready(o.c.page)
    o.c.page.wait_for_timeout(300)
    assert not o.c.page.locator("#status").is_visible()
    o.edit_again()
    assert o.on_screen() == o.in_file() and o.c.s.errors == []


def _count_loads(page):
    loads = []
    page.on("framenavigated", lambda frame: loads.append(time.monotonic()))
    return loads


@ALL_SCREENS
def test_a_save_that_was_not_written_does_not_read_the_page_again(orders, screen):
    """Another tab opens something else, so the held save is refused. The page says nothing: it shows the file."""
    o = orders(screen)
    o.hold = lambda path, handed: path == f"/api/{screen}/save"
    o.c.edit()
    o.until(lambda: o.out)
    reports.new_report(screen, force=True)
    _tab(o, o.c.page.url)
    assert o.c.blocked() is True
    loads = _count_loads(o.c.page)
    o.lands()
    assert loads == [] and not o.c.page.locator("#status").is_visible()
    to = o.edit_again()
    assert o.on_screen()[1] is o.in_file()[1] is to


def test_no_answer_from_the_server_is_said_and_the_page_can_be_used(orders):
    o = orders("funnel")
    _change_and_reload(o)
    o.leave()
    o.c.page.route("**/api/reports/landed", lambda route: route.abort())
    o.go_home()
    o.c.says(NO_ANSWER, "fail")
    assert o.c.blocked() is False


def test_a_server_started_again_is_asked_for_the_page_once(orders, monkeypatch):
    o = orders("funnel")
    _change_and_reload(o)
    o.leave()
    asked = []

    def started_again(route):
        asked.append(1)
        monkeypatch.setattr(saves, "BOOT", "another")
        for form in saves._forms.values():
            form.running.clear()
        route.fallback()

    o.c.page.route("**/api/reports/landed", started_again)
    loads = _count_loads(o.c.page)
    with o.looked_over():
        o.go_home()
    _ready(o.c.page)
    o.c.page.wait_for_timeout(500)
    assert len(loads) == 2 and asked == [1] and o.on_screen()[0] == "signup_completed"


@pytest.mark.parametrize("screen, how", [*((screen, "new") for screen in REPORTS), ("funnel", "undo")])
def test_a_refused_change_does_not_let_the_page_miss_another_tabs_save(orders, screen, how):
    """Another tab started a new report, or brought a deleted one back, and changed it. That save is out, and
    this tab, left behind, is reloaded with a change of its own: refused, but the page now shows that report
    without the save."""
    o = orders(screen)
    first = o.c.page
    if how == "new":
        reports.new_report(screen, force=True)
    else:
        _named(o)
        gone = load()[f"open_report_{screen}"]
        reports.delete(gone)
        with o.looked_over():
            first.reload()
        reports.undo_delete(gone)
    _tab(o, first.url)
    _ready(o.c.page)
    second = o.c.page
    o.hold = lambda path, handed: path == f"/api/{screen}/save" and o.c.page is second
    with second.expect_request(f"**/api/{screen}/save"):
        pick(second, PICK[screen], "invoice_paid")
    o.until(lambda: o.out)
    o.c.page = first
    o.c.edit()
    o.c.reload()
    first.wait_for_load_state("load")
    assert o.c.blocked() is True
    o.lands()
    assert o.on_screen()[0] == "invoice_paid"
    to = o.edit_again()
    assert o.on_screen() == o.in_file() == ("invoice_paid", to) and o.c.s.errors == []


@ALL_SCREENS
def test_a_refused_change_is_said_at_once_and_never_sent_again(orders, screen):
    """The report was deleted in another tab, whose save of something else is out, so this tab's change is refused
    and the page waits. Undo opens the report again and it is written there: the refused change must not undo that."""
    o = orders(screen)
    _named(o)
    first, gone = o.c.page, load()[f"open_report_{screen}"]
    reports.delete(gone)
    _tab(o, first.url)
    _ready(o.c.page)
    second = o.c.page
    o.hold = lambda path, handed: path == f"/api/{screen}/save" and o.c.page is second
    with second.expect_request(f"**/api/{screen}/save"):
        pick(second, PICK[screen], "invoice_paid")
    o.until(lambda: o.out)
    o.c.page = first
    o.edit_and_reload()
    first.wait_for_load_state("load")
    why = reports.NOT_KEPT[reports.CHANGED_ELSEWHERE]
    assert why in o.c.hears(why) and o.c.blocked() is True
    reports.undo_delete(gone)
    form = reports.form_of(screen, load())
    reports.keep_working_copy(screen, {**form, reports.TURN_KEY: reports.turn(screen)})
    o.lands()
    # The page was read again, and says it once more: the message went with the page before.
    o.c.says(why, "fail")
    assert o.on_screen()[0] == o.in_file()[0] == "signup_completed"
    to = o.edit_again()
    assert o.on_screen() == o.in_file() == ("signup_completed", to) and o.c.s.errors == []


@ALL_SCREENS
def test_a_page_whose_report_was_replaced_keeps_showing_it(orders, screen):
    """The page was drawn, then another tab started a new report and changed it: what this one shows is
    nowhere else, and Save can still keep it."""
    o = orders(screen)
    o.edit_again()
    was = o.on_screen()
    o.hold = lambda path, handed: path == f"/api/{screen}/save"
    o.c.edit()
    o.until(lambda: o.out)  # or the page may be drawn before the save is there, and not wait for it
    o.c.reload()
    o.until(lambda: o.handed == 1)
    assert o.c.page.evaluate("fcLate") != ""
    o.hold = lambda path, handed: False
    reports.new_report(screen, force=True)
    form = reports.form_of(screen, load())
    reports.keep_working_copy(screen, {**form, reports.TURN_KEY: reports.turn(screen)})
    loads = _count_loads(o.c.page)
    o.lands()
    o.c.says(reports.NOT_KEPT[reports.MOVED_ON], "fail")
    assert loads == [] and o.on_screen() == was
    o.c.page.click("#report-save")
    _until(o.c.page, lambda: reports._read(), "never saved")
    assert KEPT[screen](reports._read()[0]["form"]) == was[0]


def test_a_tab_that_never_stops_saving(orders):
    """Another tab's saves follow one another without a pause. The page waits, reads itself again at most
    about once a second, and can be used soon after they stop."""
    o = orders("funnel")
    url, stop, sent = o.c.page.url, threading.Event(), []
    form = reports.form_of("funnel", load())

    def without_a_pause():
        while not stop.is_set():
            with saves.arriving("/api/funnel/save"):
                time.sleep(0.03)
                reports.keep_working_copy("funnel", form)
                sent.append(1)

    writer = threading.Thread(target=without_a_pause)
    writer.start()
    try:
        o.c.page = another_tab(o.c.page.context)
        loads, start = _count_loads(o.c.page), time.monotonic()
        o.c.page.goto(url, wait_until="commit")
        o.c.page.wait_for_timeout(5000)
        took = time.monotonic() - start
    finally:
        stop.set()
        writer.join()
    # The page as it opened and its first new reading come at once, then one a second.
    assert len(sent) > 20 and 1 <= len(loads) <= took + 2, (len(sent), len(loads), took)
    _ready(o.c.page)
    o.edit_again()
    assert o.on_screen() == o.in_file()
